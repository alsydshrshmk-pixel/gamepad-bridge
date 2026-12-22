import CoreGraphics
import Foundation

/// Live controller input state shared between the multi-touch surface, visual HUD, and transports.
struct ControllerState: Equatable {
    var buttons: ButtonFlag = []
    var leftTrigger: Double = 0.0   // 0..1
    var rightTrigger: Double = 0.0  // 0..1
    var leftStick: CGPoint = .zero  // x,y in -1..1 (y positive = up)
    var rightStick: CGPoint = .zero // x,y in -1..1 (y positive = up)

    var isNeutral: Bool {
        buttons.isEmpty &&
        leftTrigger == 0 &&
        rightTrigger == 0 &&
        leftStick == .zero &&
        rightStick == .zero
    }

    mutating func reset() {
        buttons = []
        leftTrigger = 0.0
        rightTrigger = 0.0
        leftStick = .zero
        rightStick = .zero
    }

    func toPacket(
        sequence: UInt32,
        transport: TransportMode,
        packetType: PacketType = .state,
        deadzone: Double = 0.0
    ) -> GamepadPacket {
        let (lx, ly) = Self.scaleStick(leftStick, deadzone: deadzone)
        let (rx, ry) = Self.scaleStick(rightStick, deadzone: deadzone)
        let lt = UInt8(max(0, min(255, Int((leftTrigger * 255.0).rounded()))))
        let rt = UInt8(max(0, min(255, Int((rightTrigger * 255.0).rounded()))))
        return GamepadPacket(
            sequence: sequence,
            buttons: buttons.rawValue,
            leftTrigger: lt,
            rightTrigger: rt,
            leftStickX: lx,
            leftStickY: ly,
            rightStickX: rx,
            rightStickY: ry,
            packetType: packetType,
            transport: transport,
            flags: packetType == .reset ? GamepadProtocolConstants.flagNeutralReset : GamepadProtocolConstants.flagNone
        )
    }

    static func scaleStick(_ point: CGPoint, deadzone: Double) -> (Int16, Int16) {
        let x = Double(point.x)
        let y = Double(point.y)
        let mag = hypot(x, y)
        let clampedMag = min(1.0, mag)
        if clampedMag <= deadzone || mag == 0 {
            return (0, 0)
        }
        let dz = max(0.0, min(0.45, deadzone))
        let rescaled = (clampedMag - dz) / (1.0 - dz)
        let nx = (x / mag) * rescaled
        let ny = (y / mag) * rescaled
        let ix = Int16(max(-32768, min(32767, Int((nx * 32767.0).rounded()))))
        let iy = Int16(max(-32768, min(32767, Int((ny * 32767.0).rounded()))))
        return (ix, iy)
    }
}
