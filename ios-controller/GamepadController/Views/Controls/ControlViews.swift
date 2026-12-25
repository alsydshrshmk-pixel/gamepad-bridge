import SwiftUI

enum HUDTheme {
    static let backgroundTop = Color(red: 0.04, green: 0.055, blue: 0.08)
    static let backgroundBottom = Color(red: 0.07, green: 0.09, blue: 0.13)
    static let accentCyan = Color(red: 0.20, green: 0.84, blue: 0.98)
    static let accentIndigo = Color(red: 0.42, green: 0.48, blue: 1.0)
    static let accentGreen = Color(red: 0.20, green: 0.86, blue: 0.56)
    static let accentAmber = Color(red: 1.0, green: 0.74, blue: 0.22)
    static let accentCoral = Color(red: 1.0, green: 0.36, blue: 0.42)
    static let glassFill = Color.white.opacity(0.065)
    static let glassBorder = Color.white.opacity(0.18)
    static let activeGlow = Color(red: 0.20, green: 0.84, blue: 0.98)
}

struct ControlVisualView: View {
    let item: ControlLayoutItem
    let state: ControllerState
    let usePlayStationLabels: Bool
    let isEditing: Bool
    let isSelected: Bool
    var isTouchpadActive: Bool = false

    var body: some View {
        let base = item.controlID.baseSize
        Group {
            switch item.controlID {
            case .dpad:
                DPadControlView(buttons: state.buttons)
            case .leftStick:
                AnalogStickControlView(stick: state.leftStick, label: "L")
            case .rightStick:
                AnalogStickControlView(stick: state.rightStick, label: "R")
            case .faceButtons:
                FaceButtonsControlView(buttons: state.buttons, usePS: usePlayStationLabels)
            case .l1:
                ShoulderControlView(
                    label: usePlayStationLabels ? "L1" : "LB",
                    isActive: state.buttons.contains(.leftShoulder),
                    fillAmount: state.buttons.contains(.leftShoulder) ? 1.0 : 0.0,
                    isTrigger: false
                )
            case .l2:
                ShoulderControlView(
                    label: usePlayStationLabels ? "L2" : "LT",
                    isActive: state.leftTrigger > 0.05,
                    fillAmount: state.leftTrigger,
                    isTrigger: true
                )
            case .l3:
                ThumbClickControlView(
                    label: usePlayStationLabels ? "L3" : "LS",
                    isActive: state.buttons.contains(.leftThumb)
                )
            case .r1:
                ShoulderControlView(
                    label: usePlayStationLabels ? "R1" : "RB",
                    isActive: state.buttons.contains(.rightShoulder),
                    fillAmount: state.buttons.contains(.rightShoulder) ? 1.0 : 0.0,
                    isTrigger: false
                )
            case .r2:
                ShoulderControlView(
                    label: usePlayStationLabels ? "R2" : "RT",
                    isActive: state.rightTrigger > 0.05,
                    fillAmount: state.rightTrigger,
                    isTrigger: true
                )
            case .r3:
                ThumbClickControlView(
                    label: usePlayStationLabels ? "R3" : "RS",
                    isActive: state.buttons.contains(.rightThumb)
                )
            case .select:
                MenuPillControlView(
                    label: usePlayStationLabels ? "SHARE" : "BACK",
                    icon: "rectangle.on.rectangle",
                    isActive: state.buttons.contains(.back)
                )
            case .start:
                MenuPillControlView(
                    label: usePlayStationLabels ? "OPT" : "START",
                    icon: "line.3.horizontal",
                    isActive: state.buttons.contains(.start)
                )
            case .touchpad:
                TouchpadControlView(isActive: isTouchpadActive)
            }
        }
        .frame(width: base.width, height: base.height)
        .scaleEffect(item.scale)
        .opacity(item.isVisible ? item.opacity : (isEditing ? 0.25 : 0.0))
        .overlay {
            if isEditing {
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .strokeBorder(
                        isSelected ? HUDTheme.accentCyan : Color.white.opacity(0.28),
                        style: StrokeStyle(lineWidth: isSelected ? 2.0 : 1.0, dash: isSelected ? [] : [5, 4])
                    )
                    .frame(width: base.width * item.scale + 10, height: base.height * item.scale + 10)
                    .shadow(color: isSelected ? HUDTheme.accentCyan.opacity(0.45) : .clear, radius: 8)
            }
        }
    }
}

struct DPadControlView: View {
    let buttons: ButtonFlag

    var body: some View {
        ZStack {
            Circle()
                .fill(HUDTheme.glassFill)
                .overlay(Circle().stroke(HUDTheme.glassBorder, lineWidth: 1.2))
                .shadow(color: .black.opacity(0.4), radius: 10, y: 4)

            // Cross backing
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(Color.white.opacity(0.08))
                .frame(width: 40, height: 104)
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(Color.white.opacity(0.08))
                .frame(width: 104, height: 40)

            dpadSegment(icon: "chevron.up", active: buttons.contains(.dpadUp))
                .offset(y: -34)
            dpadSegment(icon: "chevron.down", active: buttons.contains(.dpadDown))
                .offset(y: 34)
            dpadSegment(icon: "chevron.left", active: buttons.contains(.dpadLeft))
                .offset(x: -34)
            dpadSegment(icon: "chevron.right", active: buttons.contains(.dpadRight))
                .offset(x: 34)

            Circle()
                .fill(Color.white.opacity(0.12))
                .frame(width: 18, height: 18)
        }
    }

    private func dpadSegment(icon: String, active: Bool) -> some View {
        ZStack {
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(active ? HUDTheme.activeGlow.opacity(0.35) : Color.clear)
                .frame(width: 34, height: 34)
                .overlay(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .stroke(active ? HUDTheme.activeGlow : Color.clear, lineWidth: 1.2)
                )
            Image(systemName: icon)
                .font(.system(size: 15, weight: .bold))
                .foregroundColor(active ? .white : Color.white.opacity(0.75))
        }
        .scaleEffect(active ? 1.12 : 1.0)
        .shadow(color: active ? HUDTheme.activeGlow.opacity(0.75) : .clear, radius: 8)
        .animation(.easeOut(duration: 0.08), value: active)
    }
}

struct FaceButtonsControlView: View {
    let buttons: ButtonFlag
    let usePS: Bool

    var body: some View {
        ZStack {
            Circle()
                .fill(Color.white.opacity(0.03))
                .overlay(Circle().stroke(Color.white.opacity(0.1), lineWidth: 1))

            faceButton(
                label: usePS ? "△" : "Y",
                color: usePS ? HUDTheme.accentGreen : HUDTheme.accentAmber,
                active: buttons.contains(.y)
            )
            .offset(y: -44)

            faceButton(
                label: usePS ? "○" : "B",
                color: HUDTheme.accentCoral,
                active: buttons.contains(.b)
            )
            .offset(x: 44)

            faceButton(
                label: usePS ? "×" : "A",
                color: usePS ? HUDTheme.accentCyan : HUDTheme.accentGreen,
                active: buttons.contains(.a)
            )
            .offset(y: 44)

            faceButton(
                label: usePS ? "□" : "X",
                color: usePS ? Color(red: 0.88, green: 0.56, blue: 0.96) : HUDTheme.accentCyan,
                active: buttons.contains(.x)
            )
            .offset(x: -44)
        }
    }

    private func faceButton(label: String, color: Color, active: Bool) -> some View {
        ZStack {
            Circle()
                .fill(active ? color.opacity(0.45) : Color.white.opacity(0.09))
                .overlay(
                    Circle()
                        .stroke(active ? color : color.opacity(0.55), lineWidth: active ? 2.2 : 1.4)
                )
            Text(label)
                .font(.system(size: label.count == 1 ? 20 : 17, weight: .bold, design: .rounded))
                .foregroundColor(active ? .white : color.opacity(0.95))
        }
        .frame(width: 48, height: 48)
        .scaleEffect(active ? 0.90 : 1.0)
        .shadow(color: active ? color.opacity(0.85) : .black.opacity(0.35), radius: active ? 12 : 6, y: active ? 0 : 3)
        .animation(.easeOut(duration: 0.07), value: active)
    }
}

struct ShoulderControlView: View {
    let label: String
    let isActive: Bool
    let fillAmount: Double
    let isTrigger: Bool

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: isTrigger ? 14 : 12, style: .continuous)
                .fill(HUDTheme.glassFill)
                .overlay(
                    GeometryReader { geo in
                        if fillAmount > 0.01 {
                            RoundedRectangle(cornerRadius: isTrigger ? 14 : 12, style: .continuous)
                                .fill(
                                    LinearGradient(
                                        colors: [HUDTheme.accentCyan.opacity(0.55), HUDTheme.accentIndigo.opacity(0.45)],
                                        startPoint: .leading,
                                        endPoint: .trailing
                                    )
                                )
                                .frame(width: geo.size.width * min(1.0, max(0.0, fillAmount)))
                        }
                    }
                    .clipShape(RoundedRectangle(cornerRadius: isTrigger ? 14 : 12, style: .continuous))
                )
                .overlay(
                    RoundedRectangle(cornerRadius: isTrigger ? 14 : 12, style: .continuous)
                        .stroke(isActive ? HUDTheme.accentCyan : HUDTheme.glassBorder, lineWidth: isActive ? 1.8 : 1.2)
                )

            HStack(spacing: 6) {
                Text(label)
                    .font(.system(size: 14, weight: .bold, design: .rounded))
                    .foregroundColor(isActive ? .white : Color.white.opacity(0.88))
                if isTrigger {
                    Text(String(format: "%.0f%%", fillAmount * 100))
                        .font(.system(size: 10, weight: .semibold, design: .monospaced))
                        .foregroundColor(isActive ? HUDTheme.accentCyan : Color.white.opacity(0.42))
                }
            }
        }
        .scaleEffect(isActive ? 0.95 : 1.0)
        .shadow(color: isActive ? HUDTheme.accentCyan.opacity(0.55) : .black.opacity(0.35), radius: isActive ? 10 : 5, y: 2)
        .animation(.easeOut(duration: 0.06), value: isActive)
    }
}

struct MenuPillControlView: View {
    let label: String
    let icon: String
    let isActive: Bool

    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: icon)
                .font(.system(size: 10, weight: .bold))
            Text(label)
                .font(.system(size: 10, weight: .bold, design: .rounded))
                .tracking(0.6)
        }
        .foregroundColor(isActive ? .white : Color.white.opacity(0.82))
        .padding(.horizontal, 12)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(
            Capsule(style: .continuous)
                .fill(isActive ? HUDTheme.accentCyan.opacity(0.38) : HUDTheme.glassFill)
                .overlay(
                    Capsule(style: .continuous)
                        .stroke(isActive ? HUDTheme.accentCyan : HUDTheme.glassBorder, lineWidth: 1.1)
                )
        )
        .scaleEffect(isActive ? 0.93 : 1.0)
        .shadow(color: isActive ? HUDTheme.accentCyan.opacity(0.65) : .clear, radius: 8)
        .animation(.easeOut(duration: 0.07), value: isActive)
    }
}

struct AnalogStickControlView: View {
    let stick: CGPoint // -1..1, y+ = up
    let label: String

    var body: some View {
        let isMoved = hypot(stick.x, stick.y) > 0.06
        ZStack {
            Circle()
                .fill(
                    RadialGradient(
                        colors: [Color.white.opacity(0.08), Color.black.opacity(0.28)],
                        center: .center,
                        startRadius: 6,
                        endRadius: 66
                    )
                )
                .overlay(
                    Circle()
                        .stroke(isMoved ? HUDTheme.accentCyan.opacity(0.65) : HUDTheme.glassBorder, lineWidth: 1.4)
                )
                .shadow(color: .black.opacity(0.45), radius: 10, y: 4)

            // Cardinal reticle ticks
            Circle()
                .stroke(Color.white.opacity(0.08), style: StrokeStyle(lineWidth: 1, dash: [3, 6]))
                .padding(16)

            // Thumb cap
            ZStack {
                Circle()
                    .fill(
                        RadialGradient(
                            colors: [
                                isMoved ? HUDTheme.accentCyan.opacity(0.50) : Color.white.opacity(0.26),
                                Color(red: 0.14, green: 0.17, blue: 0.24).opacity(0.92),
                            ],
                            center: .topLeading,
                            startRadius: 4,
                            endRadius: 34
                        )
                    )
                    .overlay(
                        Circle()
                            .stroke(isMoved ? HUDTheme.accentCyan : Color.white.opacity(0.32), lineWidth: 1.5)
                    )
                Text(label)
                    .font(.system(size: 13, weight: .bold, design: .rounded))
                    .foregroundColor(isMoved ? .white : Color.white.opacity(0.65))
            }
            .frame(width: 54, height: 54)
            .offset(x: stick.x * 34, y: -stick.y * 34)
            .shadow(color: isMoved ? HUDTheme.accentCyan.opacity(0.55) : .black.opacity(0.5), radius: isMoved ? 10 : 6, y: 3)
        }
    }
}

struct ThumbClickControlView: View {
    let label: String
    let isActive: Bool

    var body: some View {
        ZStack {
            Circle()
                .fill(isActive ? HUDTheme.accentCyan.opacity(0.42) : HUDTheme.glassFill)
                .overlay(
                    Circle()
                        .stroke(
                            isActive ? HUDTheme.accentCyan : HUDTheme.glassBorder,
                            lineWidth: isActive ? 2.0 : 1.3
                        )
                )
            Text(label)
                .font(.system(size: 13, weight: .bold, design: .rounded))
                .foregroundColor(isActive ? .white : Color.white.opacity(0.88))
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .scaleEffect(isActive ? 0.90 : 1.0)
        .shadow(
            color: isActive ? HUDTheme.accentCyan.opacity(0.75) : .black.opacity(0.35),
            radius: isActive ? 10 : 5,
            y: isActive ? 0 : 2
        )
        .animation(.easeOut(duration: 0.06), value: isActive)
    }
}

struct TouchpadControlView: View {
    let isActive: Bool

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .fill(
                    LinearGradient(
                        colors: [
                            Color(red: 0.08, green: 0.10, blue: 0.15).opacity(0.92),
                            Color(red: 0.04, green: 0.055, blue: 0.09).opacity(0.94),
                        ],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                        .stroke(
                            isActive ? HUDTheme.accentCyan.opacity(0.85) : Color.white.opacity(0.18),
                            lineWidth: isActive ? 1.8 : 1.1
                        )
                )

            // Subtle DualShock 4 top light-bar strip
            VStack {
                Capsule()
                    .fill(isActive ? HUDTheme.accentCyan : HUDTheme.accentCyan.opacity(0.32))
                    .frame(width: 68, height: 2.5)
                    .shadow(color: isActive ? HUDTheme.accentCyan.opacity(0.9) : .clear, radius: 5)
                    .padding(.top, 8)
                Spacer()
                HStack(spacing: 6) {
                    Image(systemName: "hand.point.up.left.fill")
                        .font(.system(size: 10, weight: .semibold))
                    Text("TOUCHPAD")
                        .font(.system(size: 9, weight: .bold, design: .rounded))
                        .tracking(1.2)
                }
                .foregroundColor(isActive ? .white.opacity(0.9) : .white.opacity(0.34))
                .padding(.bottom, 10)
            }

            // Subtle dotted texture across center
            VStack(spacing: 10) {
                ForEach(0..<3, id: \.self) { _ in
                    HStack(spacing: 12) {
                        ForEach(0..<7, id: \.self) { _ in
                            Circle()
                                .fill(Color.white.opacity(isActive ? 0.14 : 0.06))
                                .frame(width: 2.2, height: 2.2)
                        }
                    }
                }
            }
            .offset(y: -2)
        }
        .shadow(
            color: isActive ? HUDTheme.accentCyan.opacity(0.35) : .black.opacity(0.42),
            radius: isActive ? 12 : 8,
            y: 3
        )
        .animation(.easeOut(duration: 0.08), value: isActive)
    }
}
