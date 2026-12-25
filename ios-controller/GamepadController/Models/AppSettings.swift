import Foundation

enum AudioJitterPreset: String, CaseIterable, Identifiable {
    case low
    case balanced
    case stable
    case veryStable

    var id: String { rawValue }

    var title: String {
        switch self {
        case .low: return "Low (40 ms)"
        case .balanced: return "Balanced (80 ms)"
        case .stable: return "Stable (150 ms)"
        case .veryStable: return "Very Stable (300 ms)"
        }
    }

    var packetCount: Int {
        switch self {
        case .low: return 8
        case .balanced: return 16
        case .stable: return 30
        case .veryStable: return 60
        }
    }
}

final class AppSettings: ObservableObject {
    private let defaults = UserDefaults.standard

    @Published var transportMode: TransportMode {
        didSet { defaults.set(Int(transportMode.rawValue), forKey: Keys.transportMode) }
    }
    @Published var wifiHostIP: String {
        didSet { defaults.set(wifiHostIP, forKey: Keys.wifiHostIP) }
    }
    @Published var udpPort: UInt16 {
        didSet { defaults.set(Int(udpPort), forKey: Keys.udpPort) }
    }
    @Published var usbGatewayOverride: String {
        didSet { defaults.set(usbGatewayOverride, forKey: Keys.usbGatewayOverride) }
    }
    @Published var useBroadcastDiscovery: Bool {
        didSet { defaults.set(useBroadcastDiscovery, forKey: Keys.useBroadcastDiscovery) }
    }
    @Published var usePlayStationLabels: Bool {
        didSet { defaults.set(usePlayStationLabels, forKey: Keys.usePlayStationLabels) }
    }
    @Published var hapticsEnabled: Bool {
        didSet { defaults.set(hapticsEnabled, forKey: Keys.hapticsEnabled) }
    }
    @Published var rumbleEnabled: Bool {
        didSet { defaults.set(rumbleEnabled, forKey: Keys.rumbleEnabled) }
    }
    @Published var rumbleIntensity: Double {
        didSet { defaults.set(rumbleIntensity, forKey: Keys.rumbleIntensity) }
    }
    @Published var jsonDebugEnabled: Bool {
        didSet { defaults.set(jsonDebugEnabled, forKey: Keys.jsonDebugEnabled) }
    }
    @Published var localDeadzone: Double {
        didSet { defaults.set(localDeadzone, forKey: Keys.localDeadzone) }
    }
    @Published var bleMaxHz: Double {
        didSet { defaults.set(bleMaxHz, forKey: Keys.bleMaxHz) }
    }
    @Published var streamPCAudio: Bool {
        didSet { defaults.set(streamPCAudio, forKey: Keys.streamPCAudio) }
    }
    @Published var audioJitterPreset: AudioJitterPreset {
        didSet { defaults.set(audioJitterPreset.rawValue, forKey: Keys.audioJitterPreset) }
    }
    @Published var touchpadSensitivity: Double {
        didSet { defaults.set(touchpadSensitivity, forKey: Keys.touchpadSensitivity) }
    }

    private enum Keys {
        static let transportMode = "GamepadController.transportMode"
        static let wifiHostIP = "GamepadController.wifiHostIP"
        static let udpPort = "GamepadController.udpPort"
        static let usbGatewayOverride = "GamepadController.usbGatewayOverride"
        static let useBroadcastDiscovery = "GamepadController.useBroadcastDiscovery"
        static let usePlayStationLabels = "GamepadController.usePlayStationLabels"
        static let hapticsEnabled = "GamepadController.hapticsEnabled"
        static let rumbleEnabled = "GamepadController.rumbleEnabled"
        static let rumbleIntensity = "GamepadController.rumbleIntensity"
        static let jsonDebugEnabled = "GamepadController.jsonDebugEnabled"
        static let localDeadzone = "GamepadController.localDeadzone"
        static let bleMaxHz = "GamepadController.bleMaxHz"
        static let streamPCAudio = "GamepadController.streamPCAudio"
        static let audioJitterPreset = "GamepadController.audioJitterPreset"
        static let touchpadSensitivity = "GamepadController.touchpadSensitivity"
    }

    init() {
        let rawMode = defaults.object(forKey: Keys.transportMode) as? Int ?? Int(TransportMode.wifiUDP.rawValue)
        self.transportMode = TransportMode(rawValue: UInt8(rawMode)) ?? .wifiUDP
        self.wifiHostIP = defaults.string(forKey: Keys.wifiHostIP) ?? "192.168.1.100"
        let savedPort = defaults.object(forKey: Keys.udpPort) as? Int ?? Int(GamepadProtocolConstants.defaultUDPPort)
        self.udpPort = UInt16(max(1, min(65535, savedPort)))
        self.usbGatewayOverride = defaults.string(forKey: Keys.usbGatewayOverride) ?? ""
        self.useBroadcastDiscovery = defaults.bool(forKey: Keys.useBroadcastDiscovery)
        self.usePlayStationLabels = defaults.bool(forKey: Keys.usePlayStationLabels)
        self.hapticsEnabled = defaults.object(forKey: Keys.hapticsEnabled) as? Bool ?? true
        self.rumbleEnabled = defaults.object(forKey: Keys.rumbleEnabled) as? Bool ?? true
        self.rumbleIntensity = defaults.object(forKey: Keys.rumbleIntensity) as? Double ?? 1.0
        self.jsonDebugEnabled = defaults.bool(forKey: Keys.jsonDebugEnabled)
        self.localDeadzone = defaults.object(forKey: Keys.localDeadzone) as? Double ?? 0.05
        self.bleMaxHz = defaults.object(forKey: Keys.bleMaxHz) as? Double ?? 60.0
        self.streamPCAudio = defaults.bool(forKey: Keys.streamPCAudio)
        self.audioJitterPreset = AudioJitterPreset(
            rawValue: defaults.string(forKey: Keys.audioJitterPreset) ?? ""
        ) ?? .balanced
        self.touchpadSensitivity = defaults.object(forKey: Keys.touchpadSensitivity) as? Double ?? 1.0
    }

    var resolvedUSBTargetHost: String {
        let trimmed = usbGatewayOverride.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            return trimmed
        }
        return NetworkInfoHelper.suggestedUSBPCAddress() ?? "172.20.10.2"
    }

    var resolvedAudioTargetHost: String {
        if transportMode == .usbWired {
            return resolvedUSBTargetHost
        }
        let trimmed = wifiHostIP.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "192.168.1.100" : trimmed
    }
}
