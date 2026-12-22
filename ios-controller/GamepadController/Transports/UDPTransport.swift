import Foundation
import Network

/// Low-latency UDP transport backed by Apple Network.framework (`NWConnection`).
/// Used for both Wi-Fi UDP and USB Wired (iPhone USB Tethering) modes.
final class UDPTransport: GamepadTransport {
    let mode: TransportMode
    private let host: String
    private let port: UInt16
    private let allowBroadcast: Bool
    private let queue = DispatchQueue(label: "com.gamepadbridge.udp", qos: .userInteractive)

    private var connection: NWConnection?
    private var isStopped = false

    var onStateChange: ((TransportConnectionState) -> Void)?
    var onRTTUpdate: ((Double) -> Void)?

    init(mode: TransportMode, host: String, port: UInt16, allowBroadcast: Bool = false) {
        self.mode = mode
        self.host = host
        self.port = port
        self.allowBroadcast = allowBroadcast
    }

    func connect() {
        isStopped = false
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
                self.onStateChange?(.connected)
                let hello = GamepadPacket.neutral(sequence: 0, transport: self.mode, packetType: .hello)
                self.send(hello, useJSON: false, urgent: true)
                self.startReceiveLoop(on: conn)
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
        connection?.stateUpdateHandler = nil
        connection?.cancel()
        connection = nil
    }

    func send(_ packet: GamepadPacket, useJSON: Bool, urgent: Bool) {
        guard !isStopped, let conn = connection, conn.state == .ready else { return }
        let payload = packet.encode(useJSON: useJSON)
        conn.send(content: payload, completion: .contentProcessed { _ in })
    }

    private func startReceiveLoop(on conn: NWConnection) {
        guard !isStopped else { return }
        conn.receiveMessage { [weak self] data, _, _, error in
            guard let self = self, !self.isStopped else { return }
            if let data = data, let decoded = GamepadPacket.decodeAny(data), decoded.packetType == .pong {
                let nowUs = GamepadPacket.nowMicroseconds()
                if nowUs >= decoded.timestampUs {
                    let rttMs = Double(nowUs - decoded.timestampUs) / 1000.0
                    if rttMs >= 0 && rttMs < 5000 {
                        self.onRTTUpdate?(rttMs)
                    }
                }
            }
            if error == nil {
                self.startReceiveLoop(on: conn)
            }
        }
    }
}

/// Bonjour / mDNS browser for discovering `_gamepadbridge._udp` PC servers on the LAN.
final class MDNSDiscoveryHelper {
    private var browser: NWBrowser?
    private let queue = DispatchQueue(label: "com.gamepadbridge.mdns")
    private var hosts: Set<String> = []

    var onHostsUpdated: (([String]) -> Void)?

    func start() {
        stop()
        let descriptor = NWBrowser.Descriptor.bonjour(
            type: GamepadProtocolConstants.mdnsServiceType,
            domain: nil
        )
        let params = NWParameters()
        params.includePeerToPeer = true
        let browser = NWBrowser(for: descriptor, using: params)
        self.browser = browser

        browser.browseResultsChangedHandler = { [weak self] results, _ in
            guard let self = self else { return }
            var found: Set<String> = []
            for result in results {
                if case .service(let name, _, _, _) = result.endpoint {
                    found.insert(name)
                }
            }
            self.hosts = found
            self.onHostsUpdated?(Array(found).sorted())
        }
        browser.start(queue: queue)
    }

    func stop() {
        browser?.cancel()
        browser = nil
    }
}
