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
        case .error: return "No Reply"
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
    var onRumbleUpdate: ((UInt8, UInt8) -> Void)? { get set }
    var onSystemStatus: ((UInt8, Bool, Bool) -> Void)? { get set }

    func connect()
    func disconnect(sendNeutral: Bool)
    func send(_ packet: GamepadPacket, useJSON: Bool, urgent: Bool)
}

/// Coordinates active transport lifecycle with single-flight reconnect guard,
/// RTT ping loop, clean teardown, Auto-Find PC discovery, and guaranteed neutral resets.
final class TransportManager: ObservableObject {
    @Published private(set) var connectionState: TransportConnectionState = .disconnected
    @Published private(set) var rttMs: Double?
    @Published private(set) var lastError: String?
    @Published private(set) var activeMode: TransportMode = .wifiUDP
    @Published private(set) var gameModeEnabled: Bool?
    @Published private(set) var gameModeToast: String?
    @Published var discoveredServers: [DiscoveredServer] = []
    @Published var isScanning: Bool = false

    private var activeTransport: GamepadTransport?
    private var lanScanner: LANDiscoveryHelper?
    private var sequence: UInt32 = 0
    private var isReconnecting = false
    private var pingTimer: Timer?
    private var toastClearItem: DispatchWorkItem?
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
            let host = settings.useBroadcastDiscovery
                ? "255.255.255.255"
                : settings.wifiHostIP.trimmingCharacters(in: .whitespacesAndNewlines)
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
                    HapticEngine.shared.stopRumble()
                } else if state.isActive {
                    self.lastError = nil
                } else if state == .disconnected {
                    HapticEngine.shared.stopRumble()
                }
            }
        }

        transport.onRTTUpdate = { [weak self] ms in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if let prev = self.rttMs {
                    self.rttMs = prev * 0.6 + ms * 0.4
                } else {
                    self.rttMs = ms
                }
            }
        }

        transport.onRumbleUpdate = { large, small in
            HapticEngine.shared.updateRumble(large: large, small: small)
        }

        transport.onSystemStatus = { [weak self] commandRaw, enabled, ok in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if commandRaw == SystemCommand.toggleGameMode.rawValue {
                    if ok {
                        self.gameModeEnabled = enabled
                        self.showToast(enabled ? "Game Mode: ON" : "Game Mode: OFF")
                    } else {
                        self.showToast("Game Mode unavailable on PC")
                    }
                } else if commandRaw == SystemCommand.gameBar.rawValue {
                    self.showToast(ok ? "Xbox Game Bar (Win+G)" : "Game Bar unavailable")
                }
            }
        }

        activeTransport = transport
        transport.connect()
        startPingLoop(useJSON: settings.jsonDebugEnabled)

        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { [weak self] in
            self?.isReconnecting = false
        }
    }

    func reconnect() {
        guard let settings = currentSettings else { return }
        connect(using: settings)
    }

    func disconnect(sendNeutral: Bool = true) {
        isReconnecting = false
        stopAutoDiscovery()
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

    func sendMouse(action: MouseAction, dx: Int16 = 0, dy: Int16 = 0, scroll: Int16 = 0) {
        guard let transport = activeTransport else { return }
        let useJSON = currentSettings?.jsonDebugEnabled ?? false
        let pkt = GamepadPacket(
            sequence: nextSequence(),
            timestampUs: GamepadPacket.nowMicroseconds(),
            leftStickX: dx,
            leftStickY: dy,
            rightStickY: scroll,
            packetType: .mouse,
            transport: activeMode,
            flags: action.rawValue
        )
        let urgent = action != .move
        sendQueue.async {
            transport.send(pkt, useJSON: useJSON, urgent: urgent)
        }
    }

    func sendSystemCommand(_ command: SystemCommand) {
        guard let transport = activeTransport else { return }
        let useJSON = currentSettings?.jsonDebugEnabled ?? false
        let pkt = GamepadPacket(
            sequence: nextSequence(),
            timestampUs: GamepadPacket.nowMicroseconds(),
            packetType: .systemCmd,
            transport: activeMode,
            flags: command.rawValue
        )
        sendQueue.async {
            transport.send(pkt, useJSON: useJSON, urgent: true)
        }
        if !connectionState.isActive {
            showToast("PC not connected")
        }
    }

    func showToast(_ message: String) {
        toastClearItem?.cancel()
        gameModeToast = message
        let item = DispatchWorkItem { [weak self] in
            self?.gameModeToast = nil
        }
        toastClearItem = item
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.4, execute: item)
    }

    func sendNeutralReset() {
        guard let transport = activeTransport else { return }
        let useJSON = currentSettings?.jsonDebugEnabled ?? false
        let pkt = GamepadPacket.neutral(sequence: nextSequence(), transport: activeMode, packetType: .reset)
        sendQueue.async {
            transport.send(pkt, useJSON: useJSON, urgent: true)
        }
    }

    func autoFindPC(port: UInt16, usbOnly: Bool = false) {
        stopAutoDiscovery()
        discoveredServers = []
        isScanning = true
        let scanner = LANDiscoveryHelper()
        lanScanner = scanner
        scanner.discover(port: port, usbOnly: usbOnly, timeoutSeconds: 2.2) { [weak self] found in
            guard let self = self else { return }
            self.discoveredServers = found
            self.isScanning = false
            self.lanScanner = nil
        }
    }

    func stopAutoDiscovery() {
        lanScanner?.cancel()
        lanScanner = nil
        isScanning = false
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
        toastClearItem?.cancel()
        toastClearItem = nil
        HapticEngine.shared.stopRumble()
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
            existing.onRumbleUpdate = nil
            existing.onSystemStatus = nil
            existing.disconnect(sendNeutral: false)
            activeTransport = nil
        }
    }
}
