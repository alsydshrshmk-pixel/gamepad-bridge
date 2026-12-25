import SwiftUI

struct TopStatusBarView: View {
    @ObservedObject var transport: TransportManager
    let isEditingLayout: Bool
    let isAudioStreaming: Bool
    let onToggleAudioStream: () -> Void
    let onGameBarTap: () -> Void
    let onToggleGameMode: () -> Void
    let onReconnect: () -> Void
    let onToggleEdit: () -> Void
    let onOpenSettings: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            // Connection state pill
            HStack(spacing: 5) {
                Circle()
                    .fill(statusColor)
                    .frame(width: 8, height: 8)
                    .shadow(color: statusColor.opacity(0.85), radius: 5)
                Text(transport.connectionState.label)
                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                    .foregroundColor(.white.opacity(0.94))
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 5)
            .background(Capsule().fill(statusColor.opacity(0.16)))

            // Active transport badge
            HStack(spacing: 4) {
                Image(systemName: transport.activeMode.symbolName)
                    .font(.system(size: 10, weight: .bold))
                Text(transport.activeMode.shortBadge)
                    .font(.system(size: 10, weight: .bold, design: .rounded))
                    .tracking(0.6)
            }
            .foregroundColor(HUDTheme.accentCyan)
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(
                Capsule()
                    .fill(HUDTheme.accentCyan.opacity(0.13))
                    .overlay(Capsule().stroke(HUDTheme.accentCyan.opacity(0.35), lineWidth: 0.8))
            )

            // RTT latency readout
            HStack(spacing: 3) {
                Image(systemName: "waveform.path.ecg")
                    .font(.system(size: 9, weight: .semibold))
                Text(rttText)
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
            }
            .foregroundColor(rttColor)
            .frame(minWidth: 48)

            Divider()
                .frame(height: 16)
                .background(Color.white.opacity(0.18))

            // Quick PC Audio Stream toggle
            Button(action: onToggleAudioStream) {
                Image(systemName: isAudioStreaming ? "speaker.wave.2.fill" : "speaker.slash.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(isAudioStreaming ? HUDTheme.accentGreen : .white.opacity(0.55))
                    .frame(width: 26, height: 26)
                    .background(
                        Circle()
                            .fill(isAudioStreaming ? HUDTheme.accentGreen.opacity(0.22) : Color.white.opacity(0.08))
                            .overlay(
                                Circle().stroke(
                                    isAudioStreaming ? HUDTheme.accentGreen.opacity(0.7) : Color.clear,
                                    lineWidth: 1
                                )
                            )
                    )
            }
            .buttonStyle(.plain)
            .accessibilityLabel(isAudioStreaming ? "Stop PC Audio Stream" : "Start PC Audio Stream")

            // Windows Game Bar (short tap: Win+G) / Game Mode (long press: registry toggle)
            let gameModeOn = transport.gameModeEnabled == true
            Image(systemName: "gamecontroller.fill")
                .font(.system(size: 11, weight: .bold))
                .foregroundColor(gameModeOn ? HUDTheme.accentCyan : .white.opacity(0.88))
                .frame(width: 28, height: 26)
                .background(
                    Circle()
                        .fill(gameModeOn ? HUDTheme.accentCyan.opacity(0.22) : Color.white.opacity(0.09))
                        .overlay(
                            Circle().stroke(
                                gameModeOn ? HUDTheme.accentCyan.opacity(0.75) : Color.clear,
                                lineWidth: 1
                            )
                        )
                )
                .contentShape(Circle())
                .onTapGesture {
                    onGameBarTap()
                }
                .highPriorityGesture(
                    LongPressGesture(minimumDuration: 0.45).onEnded { _ in
                        onToggleGameMode()
                    }
                )
                .accessibilityLabel("Game Bar (tap) or Game Mode (hold)")

            // One-tap reconnect
            hudIconButton(icon: "arrow.clockwise", tint: .white.opacity(0.9), help: "Reconnect", action: onReconnect)

            // Edit Layout toggle
            Button(action: onToggleEdit) {
                HStack(spacing: 4) {
                    Image(systemName: isEditingLayout ? "checkmark.circle.fill" : "slider.horizontal.3")
                        .font(.system(size: 11, weight: .bold))
                    Text(isEditingLayout ? "Done" : "Edit")
                        .font(.system(size: 11, weight: .bold, design: .rounded))
                }
                .foregroundColor(isEditingLayout ? .black : .white.opacity(0.92))
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(
                    Capsule().fill(isEditingLayout ? HUDTheme.accentCyan : Color.white.opacity(0.11))
                )
            }
            .buttonStyle(.plain)

            // Settings button
            hudIconButton(icon: "gearshape.fill", tint: .white.opacity(0.9), help: "Settings", action: onOpenSettings)
        }
        .padding(.horizontal, 11)
        .padding(.vertical, 6)
        .background(
            Capsule(style: .continuous)
                .fill(.ultraThinMaterial)
                .overlay(Capsule().fill(Color.black.opacity(0.36)))
                .overlay(Capsule().stroke(Color.white.opacity(0.16), lineWidth: 1))
        )
        .shadow(color: .black.opacity(0.45), radius: 12, y: 4)
    }

    private func hudIconButton(icon: String, tint: Color, help: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: icon)
                .font(.system(size: 12, weight: .semibold))
                .foregroundColor(tint)
                .frame(width: 26, height: 26)
                .background(Circle().fill(Color.white.opacity(0.09)))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(help)
    }

    private var statusColor: Color {
        switch transport.connectionState {
        case .connected: return HUDTheme.accentGreen
        case .advertising, .connecting: return HUDTheme.accentAmber
        case .disconnected: return Color.gray
        case .error: return HUDTheme.accentCoral
        }
    }

    private var rttText: String {
        guard let ms = transport.rttMs else { return "— ms" }
        if ms < 10 {
            return String(format: "%.1fms", ms)
        }
        return String(format: "%.0fms", ms)
    }

    private var rttColor: Color {
        guard let ms = transport.rttMs else { return .white.opacity(0.45) }
        if ms < 15 { return HUDTheme.accentGreen }
        if ms < 40 { return HUDTheme.accentAmber }
        return HUDTheme.accentCoral
    }
}
