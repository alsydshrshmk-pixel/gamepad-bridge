import Darwin
import Foundation
import Network

struct DiscoveredServer: Identifiable, Hashable {
    let name: String
    let ip: String
    let port: UInt16
    var id: String { "\(ip):\(port)" }
    var isUSB: Bool { ip.hasPrefix("172.20.10.") }
}

/// Low-latency UDP transport backed by Apple Network.framework (`NWConnection`).
/// Used for both Wi-Fi UDP and USB Wired (iPhone USB Tethering) modes.
///
/// Only transitions to `.connected` after receiving an actual `PONG` reply from
/// the PC server, eliminating false-positive "Connected" states.
final class UDPTransport: GamepadTransport {
    let mode: TransportMode
    private let host: String
    private let port: UInt16
    private let allowBroadcast: Bool
    private let queue = DispatchQueue(label: "com.gamepadbridge.udp", qos: .userInteractive)

    private var connection: NWConnection?
    private var isStopped = false
    private var lastPongNs: UInt64 = 0
    private var connectStartNs: UInt64 = 0
    private var hasReceivedPong = false
    private var livenessTimer: DispatchSourceTimer?

    var onStateChange: ((TransportConnectionState) -> Void)?
    var onRTTUpdate: ((Double) -> Void)?
    var onRumbleUpdate: ((UInt8, UInt8) -> Void)?
    var onSystemStatus: ((UInt8, Bool, Bool) -> Void)?

    init(mode: TransportMode, host: String, port: UInt16, allowBroadcast: Bool = false) {
        self.mode = mode
        self.host = host
        self.port = port
        self.allowBroadcast = allowBroadcast
    }

    func connect() {
        isStopped = false
        hasReceivedPong = false
        lastPongNs = 0
        connectStartNs = DispatchTime.now().uptimeNanoseconds
        onStateChange?(.connecting)

        guard let nwPort = NWEndpoint.Port(rawValue: port) else {
            onStateChange?(.error("Invalid port \(port)"))
            return
        }

        let params = NWParameters.udp
        params.allowLocalEndpointReuse = true
        params.serviceClass = .interactiveVideo

        let nwHost = NWEndpoint.Host(host)
        let conn = NWConnection(host: nwHost, port: nwPort, using: params)
        connection = conn

        conn.stateUpdateHandler = { [weak self] state in
            guard let self = self, !self.isStopped else { return }
            switch state {
            case .ready:
                let hello = GamepadPacket.neutral(sequence: 0, transport: self.mode, packetType: .hello)
                self.send(hello, useJSON: false, urgent: true)
                self.startReceiveLoop(on: conn)
                self.startLivenessMonitor()
            case .waiting(let err):
                self.onStateChange?(.error(err.localizedDescription))
            case .failed(let err):
                self.onStateChange?(.error(err.localizedDescription))
            case .cancelled:
                self.onStateChange?(.disconnected)
            default:
                break
            }
        }

        conn.start(queue: queue)
    }

    func disconnect(sendNeutral: Bool) {
        if sendNeutral, !isStopped {
            let reset = GamepadPacket.neutral(sequence: 0, transport: mode, packetType: .reset)
            send(reset, useJSON: false, urgent: true)
        }
        isStopped = true
        livenessTimer?.cancel()
        livenessTimer = nil
        connection?.stateUpdateHandler = nil
        connection?.cancel()
        connection = nil
    }

    func send(_ packet: GamepadPacket, useJSON: Bool, urgent: Bool) {
        guard !isStopped, let conn = connection, conn.state == .ready else { return }
        let payload = packet.encode(useJSON: useJSON)
        conn.send(content: payload, completion: .contentProcessed { _ in })
    }

    private func startLivenessMonitor() {
        livenessTimer?.cancel()
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + 1.0, repeating: 1.0)
        timer.setEventHandler { [weak self] in
            guard let self = self, !self.isStopped else { return }
            let now = DispatchTime.now().uptimeNanoseconds
            if self.hasReceivedPong {
                let elapsedSec = Double(now - self.lastPongNs) / 1_000_000_000.0
                if elapsedSec > 4.0 {
                    self.hasReceivedPong = false
                    self.onStateChange?(.error("PC stopped replying (check Wi-Fi/USB)"))
                }
            } else {
                let waitedSec = Double(now - self.connectStartNs) / 1_000_000_000.0
                if waitedSec > 3.5 {
                    self.onStateChange?(.error("No reply from \(self.host):\(self.port)"))
                }
            }
        }
        livenessTimer = timer
        timer.resume()
    }

    private func startReceiveLoop(on conn: NWConnection) {
        guard !isStopped else { return }
        conn.receiveMessage { [weak self] data, _, _, error in
            guard let self = self, !self.isStopped else { return }
            if let data = data, let decoded = GamepadPacket.decodeAny(data) {
                if decoded.packetType == .rumble {
                    self.onRumbleUpdate?(decoded.leftTrigger, decoded.rightTrigger)
                } else if decoded.packetType == .systemStatus {
                    self.onSystemStatus?(decoded.flags, decoded.leftTrigger != 0, decoded.rightTrigger != 0)
                } else if decoded.packetType == .pong {
                    let nowNs = DispatchTime.now().uptimeNanoseconds
                    self.lastPongNs = nowNs
                    if !self.hasReceivedPong {
                        self.hasReceivedPong = true
                        self.onStateChange?(.connected)
                    }
                    let nowUs = nowNs / 1_000
                    if nowUs >= decoded.timestampUs {
                        let rttMs = Double(nowUs - decoded.timestampUs) / 1000.0
                        if rttMs >= 0 && rttMs < 5000 {
                            self.onRTTUpdate?(rttMs)
                        }
                    }
                }
            }
            if error == nil {
                self.startReceiveLoop(on: conn)
            }
        }
    }
}

/// Zero-config LAN & USB Tethering UDP auto-discovery using POSIX BSD sockets (`SO_BROADCAST`).
/// Sends `GP_DISCOVER` to global broadcast, local subnet broadcasts, and the full iPhone USB
/// Personal Hotspot range (`172.20.10.2...15`).
final class LANDiscoveryHelper {
    private let queue = DispatchQueue(label: "com.gamepadbridge.discovery", qos: .userInitiated)
    private var cancelled = false

    func discover(
        port: UInt16,
        usbOnly: Bool = false,
        timeoutSeconds: TimeInterval = 2.0,
        onFound: @escaping ([DiscoveredServer]) -> Void
    ) {
        cancelled = false
        queue.async { [weak self] in
            guard let self = self else { return }
            let found = self.performScan(port: port, usbOnly: usbOnly, timeout: timeoutSeconds)
            DispatchQueue.main.async {
                if !self.cancelled {
                    onFound(found)
                }
            }
        }
    }

    func cancel() {
        cancelled = true
    }

    private func performScan(port: UInt16, usbOnly: Bool, timeout: TimeInterval) -> [DiscoveredServer] {
        let fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard fd >= 0 else { return [] }
        defer { close(fd) }

        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &yes, socklen_t(MemoryLayout<Int32>.size))
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))

        var tv = timeval(tv_sec: 0, tv_usec: 250_000)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        let probe = Data("GP_DISCOVER".utf8)
        let targets = buildTargets(usbOnly: usbOnly)

        // Send two quick bursts to overcome brief Wi-Fi packet loss.
        for _ in 0..<2 {
            if cancelled { return [] }
            for ip in targets {
                sendProbe(fd: fd, ip: ip, port: port, payload: probe)
            }
            usleep(60_000)
        }

        var servers: [String: DiscoveredServer] = [:]
        let deadline = Date().addingTimeInterval(timeout)
        var buffer = [UInt8](repeating: 0, count: 1024)

        while !cancelled && Date() < deadline {
            var from = sockaddr_in()
            var fromLen = socklen_t(MemoryLayout<sockaddr_in>.size)
            let count = withUnsafeMutablePointer(to: &from) { ptr in
                ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                    recvfrom(fd, &buffer, buffer.count, 0, sa, &fromLen)
                }
            }
            if count <= 0 { continue }

            var hostBuf = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            var addrCopy = from
            let ok = withUnsafePointer(to: &addrCopy) { ptr in
                ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                    getnameinfo(sa, fromLen, &hostBuf, socklen_t(hostBuf.count), nil, 0, NI_NUMERICHOST)
                }
            }
            guard ok == 0 else { continue }
            let ipStr = String(cString: hostBuf)
            let data = Data(buffer.prefix(count))

            if let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               (json["magic"] as? String) == "GP_SERVER" {
                let name = (json["name"] as? String) ?? ipStr
                let replyPort = (json["port"] as? NSNumber)?.uint16Value ?? port
                servers[ipStr] = DiscoveredServer(name: name, ip: ipStr, port: replyPort)
            }
        }

        return servers.values.sorted { lhs, rhs in
            if lhs.isUSB != rhs.isUSB { return usbOnly ? lhs.isUSB : !lhs.isUSB }
            return lhs.ip < rhs.ip
        }
    }

    private func buildTargets(usbOnly: Bool) -> [String] {
        var targets: Set<String> = []
        // Always include iPhone USB Personal Hotspot (/28 subnet 172.20.10.0/28)
        targets.insert("172.20.10.15")
        for lastOctet in 2...14 {
            targets.insert("172.20.10.\(lastOctet)")
        }
        if !usbOnly {
            targets.insert("255.255.255.255")
            for iface in NetworkInfoHelper.localIPv4Addresses() {
                let parts = iface.ip.split(separator: ".")
                if parts.count == 4 && !iface.ip.hasPrefix("172.20.10.") {
                    targets.insert("\(parts[0]).\(parts[1]).\(parts[2]).255")
                }
            }
        }
        return Array(targets)
    }

    private func sendProbe(fd: Int32, ip: String, port: UInt16, payload: Data) {
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        guard inet_pton(AF_INET, ip, &addr.sin_addr) == 1 else { return }

        payload.withUnsafeBytes { raw in
            guard let ptr = raw.baseAddress else { return }
            withUnsafePointer(to: &addr) { aptr in
                aptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                    _ = sendto(fd, ptr, raw.count, 0, sa, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
    }
}
