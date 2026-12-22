import Combine
import Foundation

enum TransportConnectionState: Equatable {
    case disconnected
    case connecting
    case advertising
    case connected
    case error(String)

    var label: String {
        switch self {
        case .disconnected: return "Offline"
        case .connecting: return "Connecting"
        case .advertising: return "Advertising"
        case .connected: return "Connected"
        case .error: return "Error"
        }
    }

    var isActive: Bool {
        switch self {
        case .connected, .advertising: return true
        default: return false
        }
    }
}

protocol GamepadTransport: AnyObject {
    var mode: TransportMode { get }
    var onStateChange: ((TransportConnectionState) -> Void)? { get set }
    var onRTTUpdate: ((Double) -> Void)? { get set }

    func connect()
    func disconnect(sendNeutral: Bool)
    func send(_ packet: GamepadPacket, useJSON: Bool, urgent: Bool)
}

/// Coordinates active transport lifecycle with single-flight reconnect guard,
/// RTT ping loop, clean teardown, and guaranteed neutral state reset on exit/switch.
final class TransportManager: ObservableObject {
    @Published private(set) var connectionState: TransportConnectionState = .disconnected
    @Published private(set) var rttMs: Double?
    @Published private(set) var lastError: String?
    @Published private(set) var activeMode: TransportMode = .wifiUDP
    @Published var discoveredHosts: [String] = []
    @Published var isScanningMDNS: Bool = false

    private var activeTransport: GamepadTransport?
    private var mdnsBrowser: MDNSDiscoveryHelper?
    private var sequence: UInt32 = 0
    private var isReconnecting = false
    private var pingTimer: Timer?
    private let sendQueue = DispatchQueue(label: "com.gamepadbridge.transport", qos: .userInteractive)

    var currentSettings: AppSettings?

    deinit {
        teardownInternal(sendNeutral: false)
    }

    func nextSequence() -> UInt32 {
        sequence &+= 1
        return sequence
    }

    func connect(using settings: AppSettings) {
        currentSettings = settings
        guard !isReconnecting else { return }
        isReconnecting = true
        lastError = nil

        teardownInternal(sendNeutral: true)

        let mode = settings.transportMode
        activeMode = mode
        sequence = 0
        rttMs = nil

        let transport: GamepadTransport
        switch mode {
        case .wifiUDP:
            let host = settings.useBroadcastDiscovery ? "255.255.255.255" : settings.wifiHostIP.trimmingCharacters(in: .whitespacesAndNewlines)
            transport = UDPTransport(
                mode: .wifiUDP,
                host: host.isEmpty ? "192.168.1.100" : host,
                port: settings.udpPort,
                allowBroadcast: settings.useBroadcastDiscovery
            )
        case .usbWired:
            transport = UDPTransport(
                mode: .usbWired,
                host: settings.resolvedUSBTargetHost,
                port: settings.udpPort,
                allowBroadcast: false
            )
        case .bluetooth:
            transport = BLETransport(maxSendHz: settings.bleMaxHz)
        }

        transport.onStateChange = { [weak self] state in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.connectionState = state
                if case .error(let msg) = state {
                    self.lastError = msg
                } else if state.isActive {
                    self.lastError = nil
                }
            }
        }

        transport.onRTTUpdate = { [weak self] ms in
            DispatchQueue.main.async {
                guard let self = self else { return }
                // Light exponential smoothing keeps HUD readable without hiding spikes.
                if let prev = self.rttMs {
                    self.rttMs = prev * 0.6 + ms * 0.4
                } else {
                    self.rttMs = ms
                }
            }
        }

        activeTransport = transport
        transport.connect()
        startPingLoop(useJSON: settings.jsonDebugEnabled)

        // Release single-flight guard once the new transport setup has started.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { [weak self] in
            self?.isReconnecting = false
        }
    }

    func reconnect() {
        guard let settings = currentSettings else { return }
        connect(using: settings)
    }

    func disconnect(sendNeutral: Bool = true) {
        isReconnecting = false
        teardownInternal(sendNeutral: sendNeutral)
        DispatchQueue.main.async {
            self.connectionState = .disconnected
            self.rttMs = nil
        }
    }

    func sendState(_ state: ControllerState, urgent: Bool = false) {
        guard let transport = activeTransport, let settings = currentSettings else { return }
        let pkt = state.toPacket(
            sequence: nextSequence(),
            transport: activeMode,
            packetType: .state,
            deadzone: settings.localDeadzone
        )
        let useJSON = settings.jsonDebugEnabled
        sendQueue.async {
            transport.send(pkt, useJSON: useJSON, urgent: urgent)
        }
    }

    func sendNeutralReset() {
        guard let transport = activeTransport else { return }
        let useJSON = currentSettings?.jsonDebugEnabled ?? false
        let pkt = GamepadPacket.neutral(sequence: nextSequence(), transport: activeMode, packetType: .reset)
        sendQueue.async {
            transport.send(pkt, useJSON: useJSON, urgent: true)
        }
    }

    func startMDNSDiscovery() {
        stopMDNSDiscovery()
        discoveredHosts = []
        isScanningMDNS = true
        let helper = MDNSDiscoveryHelper()
        helper.onHostsUpdated = { [weak self] hosts in
            DispatchQueue.main.async {
                self?.discoveredHosts = hosts
            }
        }
        mdnsBrowser = helper
        helper.start()
        DispatchQueue.main.asyncAfter(deadline: .now() + 6.0) { [weak self] in
            self?.stopMDNSDiscovery()
        }
    }

    func stopMDNSDiscovery() {
        mdnsBrowser?.stop()
        mdnsBrowser = nil
        isScanningMDNS = false
    }

    private func startPingLoop(useJSON: Bool) {
        stopPingLoop()
        guard activeMode != .bluetooth else { return }
        pingTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            guard let self = self, let transport = self.activeTransport else { return }
            let ping = GamepadPacket(
                sequence: self.nextSequence(),
                timestampUs: GamepadPacket.nowMicroseconds(),
                packetType: .ping,
                transport: self.activeMode
            )
            self.sendQueue.async {
                transport.send(ping, useJSON: useJSON, urgent: false)
            }
        }
    }

    private func stopPingLoop() {
        pingTimer?.invalidate()
        pingTimer = nil
    }

    private func teardownInternal(sendNeutral: Bool) {
        stopPingLoop()
        if let existing = activeTransport {
            if sendNeutral {
                let resetPkt = GamepadPacket.neutral(
                    sequence: nextSequence(),
                    transport: existing.mode,
                    packetType: .reset
                )
                let useJSON = currentSettings?.jsonDebugEnabled ?? false
                existing.send(resetPkt, useJSON: useJSON, urgent: true)
            }
            existing.onStateChange = nil
            existing.onRTTUpdate = nil
            existing.disconnect(sendNeutral: false)
            activeTransport = nil
        }
    }
}
