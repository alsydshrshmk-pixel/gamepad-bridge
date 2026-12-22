import SwiftUI

struct EditLayoutInspectorView: View {
    @ObservedObject var layoutStore: LayoutStore
    @Binding var selectedControl: ControlID
    let onSaveDone: () -> Void

    var body: some View {
        let item = layoutStore.item(for: selectedControl)
        VStack(spacing: 8) {
            // Top row: presets + snap-to-grid + reset + save/done
            HStack(spacing: 8) {
                ForEach(LayoutPreset.allCases) { preset in
                    Button {
                        layoutStore.applyPreset(preset)
                        HapticEngine.shared.selection()
                    } label: {
                        Text(preset.rawValue)
                            .font(.system(size: 11, weight: .semibold, design: .rounded))
                            .foregroundColor(layoutStore.activePreset == preset ? .black : .white.opacity(0.86))
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .background(
                                Capsule().fill(layoutStore.activePreset == preset ? HUDTheme.accentCyan : Color.white.opacity(0.10))
                            )
                    }
                    .buttonStyle(.plain)
                }

                Spacer(minLength: 8)

                Button {
                    layoutStore.snapToGrid.toggle()
                    HapticEngine.shared.selection()
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "grid")
                        Text("Snap")
                    }
                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                    .foregroundColor(layoutStore.snapToGrid ? HUDTheme.accentCyan : .white.opacity(0.75))
                    .padding(.horizontal, 9)
                    .padding(.vertical, 5)
                    .background(
                        Capsule()
                            .fill(layoutStore.snapToGrid ? HUDTheme.accentCyan.opacity(0.18) : Color.white.opacity(0.08))
                            .overlay(Capsule().stroke(layoutStore.snapToGrid ? HUDTheme.accentCyan.opacity(0.5) : .clear, lineWidth: 0.8))
                    )
                }
                .buttonStyle(.plain)

                Button {
                    layoutStore.resetCurrentPreset()
                    HapticEngine.shared.impact(.medium)
                } label: {
                    Text("Reset")
                        .font(.system(size: 11, weight: .semibold, design: .rounded))
                        .foregroundColor(HUDTheme.accentCoral)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(Capsule().fill(HUDTheme.accentCoral.opacity(0.14)))
                }
                .buttonStyle(.plain)

                Button(action: onSaveDone) {
                    Text("Save / Done")
                        .font(.system(size: 11, weight: .bold, design: .rounded))
                        .foregroundColor(.black)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 5)
                        .background(Capsule().fill(HUDTheme.accentGreen))
                }
                .buttonStyle(.plain)
            }

            Divider().background(Color.white.opacity(0.12))

            // Bottom row: selected control chip, visibility, scale, opacity, nudge arrows
            HStack(spacing: 12) {
                Menu {
                    ForEach(ControlID.allCases) { id in
                        Button(id.displayName) {
                            selectedControl = id
                        }
                    }
                } label: {
                    HStack(spacing: 4) {
                        Text(selectedControl.displayName)
                            .font(.system(size: 11, weight: .bold, design: .rounded))
                        Image(systemName: "chevron.up.chevron.down")
                            .font(.system(size: 9))
                    }
                    .foregroundColor(.white)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(RoundedRectangle(cornerRadius: 9).fill(Color.white.opacity(0.11)))
                }

                Button {
                    layoutStore.updateItem(selectedControl) { $0.isVisible.toggle() }
                    HapticEngine.shared.selection()
                } label: {
                    Image(systemName: item.isVisible ? "eye.fill" : "eye.slash.fill")
                        .font(.system(size: 12))
                        .foregroundColor(item.isVisible ? HUDTheme.accentCyan : HUDTheme.accentAmber)
                        .frame(width: 28, height: 28)
                        .background(RoundedRectangle(cornerRadius: 8).fill(Color.white.opacity(0.09)))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Toggle visibility")

                // Scale slider (0.6x - 1.8x)
                VStack(alignment: .leading, spacing: 1) {
                    Text(String(format: "Scale %.2fx", item.scale))
                        .font(.system(size: 9, weight: .semibold, design: .monospaced))
                        .foregroundColor(.white.opacity(0.75))
                    Slider(
                        value: Binding(
                            get: { item.scale },
                            set: { val in layoutStore.updateItem(selectedControl) { $0.scale = val } }
                        ),
                        in: 0.6...1.8
                    )
                    .tint(HUDTheme.accentCyan)
                    .frame(width: 118)
                }

                // Opacity slider (0.3 - 1.0)
                VStack(alignment: .leading, spacing: 1) {
                    Text(String(format: "Opacity %.0f%%", item.opacity * 100))
                        .font(.system(size: 9, weight: .semibold, design: .monospaced))
                        .foregroundColor(.white.opacity(0.75))
                    Slider(
                        value: Binding(
                            get: { item.opacity },
                            set: { val in layoutStore.updateItem(selectedControl) { $0.opacity = val } }
                        ),
                        in: 0.3...1.0
                    )
                    .tint(HUDTheme.accentIndigo)
                    .frame(width: 110)
                }

                // Fine nudge arrows
                HStack(spacing: 4) {
                    nudgeButton("arrow.left", dx: -1, dy: 0)
                    VStack(spacing: 2) {
                        nudgeButton("arrow.up", dx: 0, dy: -1)
                        nudgeButton("arrow.down", dx: 0, dy: 1)
                    }
                    nudgeButton("arrow.right", dx: 1, dy: 0)
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .fill(.ultraThinMaterial)
                .overlay(RoundedRectangle(cornerRadius: 18).fill(Color.black.opacity(0.45)))
                .overlay(RoundedRectangle(cornerRadius: 18).stroke(Color.white.opacity(0.18), lineWidth: 1))
        )
        .shadow(color: .black.opacity(0.55), radius: 18, y: 6)
    }

    private func nudgeButton(_ icon: String, dx: Double, dy: Double) -> some View {
        Button {
            layoutStore.nudge(selectedControl, dx: dx, dy: dy)
            HapticEngine.shared.selection()
        } label: {
            Image(systemName: icon)
                .font(.system(size: 10, weight: .bold))
                .foregroundColor(.white.opacity(0.9))
                .frame(width: 24, height: 22)
                .background(RoundedRectangle(cornerRadius: 6).fill(Color.white.opacity(0.12)))
        }
        .buttonStyle(.plain)
    }
}
