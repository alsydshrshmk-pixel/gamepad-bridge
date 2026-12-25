import Foundation

public enum GamepadProtocolConstants {
    public static let magic0: UInt8 = 0x47 // 'G'
    public static let magic1: UInt8 = 0x50 // 'P'
    public static let version: UInt8 = 1
    public static let packetSize: Int = 32
    public static let defaultUDPPort: UInt16 = 5005
    public static let mdnsServiceType = "_gamepadbridge._udp"

    // Must match protocol/packet.py
    public static let bleServiceUUID = "7E400001-B5A3-F393-E0A9-E50E24DCCA9E"
    public static let bleInputCharUUID = "7E400002-B5A3-F393-E0A9-E50E24DCCA9E"
    public static let blePingCharUUID = "7E400003-B5A3-F393-E0A9-E50E24DCCA9E"

    public static let flagNone: UInt8 = 0x00
    public static let flagNeutralReset: UInt8 = 0x01
}

/// Shared transport mode enum matching Python `TransportMode`.
public enum TransportMode: UInt8, CaseIterable, Codable, Identifiable, Sendable {
    case wifiUDP = 0
    case usbWired = 1
    case bluetooth = 2

    public var id: UInt8 { rawValue }

    public var wireName: String {
        switch self {
        case .wifiUDP: return "wifiUDP"
        case .usbWired: return "usbWired"
        case .bluetooth: return "bluetooth"
        }
    }

    public var displayName: String {
        switch self {
        case .wifiUDP: return "Wi-Fi UDP"
        case .usbWired: return "USB Wired"
        case .bluetooth: return "Bluetooth"
        }
    }

    public var shortBadge: String {
        switch self {
        case .wifiUDP: return "WI-FI"
        case .usbWired: return "USB"
        case .bluetooth: return "BLE"
        }
    }

    public var symbolName: String {
        switch self {
        case .wifiUDP: return "wifi"
        case .usbWired: return "cable.connector"
        case .bluetooth: return "dot.radiowaves.left.and.right"
        }
    }
}

public enum PacketType: UInt8, Codable, Sendable {
    case state = 0x01
    case ping = 0x02
    case pong = 0x03
    case reset = 0x04
    case hello = 0x05
    case rumble = 0x06
    case mouse = 0x07
    case systemCmd = 0x08
    case systemStatus = 0x09

    public var wireName: String {
        switch self {
        case .state: return "state"
        case .ping: return "ping"
        case .pong: return "pong"
        case .reset: return "reset"
        case .hello: return "hello"
        case .rumble: return "rumble"
        case .mouse: return "mouse"
        case .systemCmd: return "system_cmd"
        case .systemStatus: return "system_status"
        }
    }
}

public enum MouseAction: UInt8, Codable, Sendable {
    case move = 0
    case leftClick = 1
    case rightClick = 2
    case scroll = 3
}

public enum SystemCommand: UInt8, Codable, Sendable {
    case gameBar = 1
    case toggleGameMode = 2
}

/// Xbox 360 / XInput compatible 16-bit button bitmask.
public struct ButtonFlag: OptionSet, Codable, Hashable, Sendable {
    public let rawValue: UInt16

    public init(rawValue: UInt16) {
        self.rawValue = rawValue
    }

    public static let dpadUp = ButtonFlag(rawValue: 0x0001)
    public static let dpadDown = ButtonFlag(rawValue: 0x0002)
    public static let dpadLeft = ButtonFlag(rawValue: 0x0004)
    public static let dpadRight = ButtonFlag(rawValue: 0x0008)
    public static let start = ButtonFlag(rawValue: 0x0010)
    public static let back = ButtonFlag(rawValue: 0x0020)
    public static let leftThumb = ButtonFlag(rawValue: 0x0040)
    public static let rightThumb = ButtonFlag(rawValue: 0x0080)
    public static let leftShoulder = ButtonFlag(rawValue: 0x0100)
    public static let rightShoulder = ButtonFlag(rawValue: 0x0200)
    public static let guide = ButtonFlag(rawValue: 0x0400)
    public static let a = ButtonFlag(rawValue: 0x1000)
    public static let b = ButtonFlag(rawValue: 0x2000)
    public static let x = ButtonFlag(rawValue: 0x4000)
    public static let y = ButtonFlag(rawValue: 0x8000)
}

public func crc16CCITT(_ data: Data) -> UInt16 {
    var crc: UInt16 = 0xFFFF
    for byte in data {
        crc ^= UInt16(byte) << 8
        for _ in 0..<8 {
            if (crc & 0x8000) != 0 {
                crc = (crc << 1) ^ 0x1021
            } else {
                crc <<= 1
            }
        }
    }
    return crc
}

public struct GamepadPacket: Equatable, Sendable {
    public var sequence: UInt32
    public var timestampUs: UInt64
    public var buttons: UInt16
    public var leftTrigger: UInt8
    public var rightTrigger: UInt8
    public var leftStickX: Int16
    public var leftStickY: Int16
    public var rightStickX: Int16
    public var rightStickY: Int16
    public var packetType: PacketType
    public var transport: TransportMode
    public var flags: UInt8
    public var version: UInt8

    public init(
        sequence: UInt32,
        timestampUs: UInt64 = GamepadPacket.nowMicroseconds(),
        buttons: UInt16 = 0,
        leftTrigger: UInt8 = 0,
        rightTrigger: UInt8 = 0,
        leftStickX: Int16 = 0,
        leftStickY: Int16 = 0,
        rightStickX: Int16 = 0,
        rightStickY: Int16 = 0,
        packetType: PacketType = .state,
        transport: TransportMode = .wifiUDP,
        flags: UInt8 = GamepadProtocolConstants.flagNone,
        version: UInt8 = GamepadProtocolConstants.version
    ) {
        self.sequence = sequence
        self.timestampUs = timestampUs
        self.buttons = buttons
        self.leftTrigger = leftTrigger
        self.rightTrigger = rightTrigger
        self.leftStickX = leftStickX
        self.leftStickY = leftStickY
        self.rightStickX = rightStickX
        self.rightStickY = rightStickY
        self.packetType = packetType
        self.transport = transport
        self.flags = flags
        self.version = version
    }

    public static func nowMicroseconds() -> UInt64 {
        DispatchTime.now().uptimeNanoseconds / 1_000
    }

    public static func neutral(
        sequence: UInt32,
        transport: TransportMode,
        packetType: PacketType = .reset
    ) -> GamepadPacket {
        GamepadPacket(
            sequence: sequence,
            buttons: 0,
            leftTrigger: 0,
            rightTrigger: 0,
            leftStickX: 0,
            leftStickY: 0,
            rightStickX: 0,
            rightStickY: 0,
            packetType: packetType,
            transport: transport,
            flags: packetType == .reset ? GamepadProtocolConstants.flagNeutralReset : GamepadProtocolConstants.flagNone
        )
    }

    public func encode(useJSON: Bool) -> Data {
        if useJSON, let json = encodeJSON() {
            return json
        }
        return encodeBinary()
    }

    public func encodeBinary() -> Data {
        var data = Data(capacity: GamepadProtocolConstants.packetSize)
        data.append(GamepadProtocolConstants.magic0)
        data.append(GamepadProtocolConstants.magic1)
        data.append(version)
        data.append(packetType.rawValue)
        data.append(transport.rawValue)
        data.append(flags)
        appendLE(&data, buttons)
        appendLE(&data, sequence)
        appendLE(&data, timestampUs)
        data.append(leftTrigger)
        data.append(rightTrigger)
        appendLE(&data, leftStickX)
        appendLE(&data, leftStickY)
        appendLE(&data, rightStickX)
        appendLE(&data, rightStickY)
        let checksum = crc16CCITT(data)
        appendLE(&data, checksum)
        return data
    }

    public static func decodeBinary(_ data: Data) -> GamepadPacket? {
        guard data.count == GamepadProtocolConstants.packetSize else { return nil }
        let bytes = [UInt8](data)
        guard bytes[0] == GamepadProtocolConstants.magic0,
              bytes[1] == GamepadProtocolConstants.magic1,
              bytes[2] == GamepadProtocolConstants.version else { return nil }

        let expectedCRC = crc16CCITT(data.prefix(30))
        let wireCRC = readLE(bytes, offset: 30, as: UInt16.self)
        guard wireCRC == expectedCRC else { return nil }

        guard let packetType = PacketType(rawValue: bytes[3]),
              let transport = TransportMode(rawValue: bytes[4]) else { return nil }

        return GamepadPacket(
            sequence: readLE(bytes, offset: 8, as: UInt32.self),
            timestampUs: readLE(bytes, offset: 12, as: UInt64.self),
            buttons: readLE(bytes, offset: 6, as: UInt16.self),
            leftTrigger: bytes[20],
            rightTrigger: bytes[21],
            leftStickX: readLE(bytes, offset: 22, as: Int16.self),
            leftStickY: readLE(bytes, offset: 24, as: Int16.self),
            rightStickX: readLE(bytes, offset: 26, as: Int16.self),
            rightStickY: readLE(bytes, offset: 28, as: Int16.self),
            packetType: packetType,
            transport: transport,
            flags: bytes[5],
            version: bytes[2]
        )
    }

    public func encodeJSON() -> Data? {
        let dict: [String: Any] = [
            "magic": "GP",
            "version": Int(version),
            "type": packetType.wireName,
            "transport": transport.wireName,
            "flags": Int(flags),
            "seq": sequence,
            "ts_us": timestampUs,
            "buttons": Int(buttons),
            "lt": Int(leftTrigger),
            "rt": Int(rightTrigger),
            "lx": Int(leftStickX),
            "ly": Int(leftStickY),
            "rx": Int(rightStickX),
            "ry": Int(rightStickY),
        ]
        return try? JSONSerialization.data(withJSONObject: dict, options: [])
    }

    public static func decodeAny(_ data: Data) -> GamepadPacket? {
        if let first = data.first, first == 0x7B {
            guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let seqNum = json["seq"] as? NSNumber,
                  let tsNum = json["ts_us"] as? NSNumber else { return nil }
            let typeName = (json["type"] as? String ?? "state").lowercased()
            let packetType: PacketType
            switch typeName {
            case "ping": packetType = .ping
            case "pong": packetType = .pong
            case "reset": packetType = .reset
            case "hello": packetType = .hello
            case "rumble": packetType = .rumble
            case "mouse": packetType = .mouse
            case "system_cmd": packetType = .systemCmd
            case "system_status": packetType = .systemStatus
            default: packetType = .state
            }
            let transportRaw = (json["transport"] as? String ?? "wifiUDP").lowercased()
            let transport: TransportMode
            switch transportRaw {
            case "usbwired", "usb": transport = .usbWired
            case "bluetooth", "ble": transport = .bluetooth
            default: transport = .wifiUDP
            }
            return GamepadPacket(
                sequence: seqNum.uint32Value,
                timestampUs: tsNum.uint64Value,
                buttons: (json["buttons"] as? NSNumber)?.uint16Value ?? 0,
                leftTrigger: (json["lt"] as? NSNumber)?.uint8Value ?? 0,
                rightTrigger: (json["rt"] as? NSNumber)?.uint8Value ?? 0,
                leftStickX: (json["lx"] as? NSNumber)?.int16Value ?? 0,
                leftStickY: (json["ly"] as? NSNumber)?.int16Value ?? 0,
                rightStickX: (json["rx"] as? NSNumber)?.int16Value ?? 0,
                rightStickY: (json["ry"] as? NSNumber)?.int16Value ?? 0,
                packetType: packetType,
                transport: transport,
                flags: (json["flags"] as? NSNumber)?.uint8Value ?? 0,
                version: (json["version"] as? NSNumber)?.uint8Value ?? GamepadProtocolConstants.version
            )
        }
        return decodeBinary(data)
    }

    private func appendLE<T: FixedWidthInteger>(_ data: inout Data, _ value: T) {
        var le = value.littleEndian
        withUnsafeBytes(of: &le) { data.append(contentsOf: $0) }
    }

    private static func readLE<T: FixedWidthInteger>(_ bytes: [UInt8], offset: Int, as type: T.Type) -> T {
        var value: T = 0
        withUnsafeMutableBytes(of: &value) { dest in
            for i in 0..<MemoryLayout<T>.size {
                dest[i] = bytes[offset + i]
            }
        }
        return T(littleEndian: value)
    }
}
