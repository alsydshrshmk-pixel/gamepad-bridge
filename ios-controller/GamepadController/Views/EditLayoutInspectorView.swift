import SwiftUI

struct EditLayoutInspectorView: View {
    @ObservedObject var layoutStore: LayoutStore
    @Binding var selectedControl: ControlID
    let onSaveDone: () -> Void

    @State private var showSaveAsAlert = false
    @State private var newProfileName = ""
    @State private var showRenameAlert = false
    @State private var renameProfileText = ""

    var body: some View {
        let item = layoutStore.item(for: selectedControl)
        VStack(spacing: 8) {
            // Top row: scrollable Saved game profiles + direct Save button + presets + actions
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    Menu {
                        Button {
                            newProfileName = ""
                            showSaveAsAlert = true
                        } label: {
                            Label("Save Current As New Game…", systemImage: "plus.circle")
                        }

                        if let active = layoutStore.activeProfile {
                            Button {
                                layoutStore.updateActiveProfile()
                                HapticEngine.shared.impact(.light)
                            } label: {
                                Label("Overwrite \"\(active.name)\"", systemImage: "arrow.down.doc")
                            }
                            Button {
                                renameProfileText = active.name
                                showRenameAlert = true
                            } label: {
                                Label("Rename \"\(active.name)\"", systemImage: "pencil")
                            }
                            Button(role: .destructive) {
                                layoutStore.deleteProfile(active.id)
                                HapticEngine.shared.impact(.medium)
                            } label: {
                                Label("Delete \"\(active.name)\"", systemImage: "trash")
                            }
                        }

                        if !layoutStore.savedProfiles.isEmpty {
                            Divider()
                            ForEach(layoutStore.savedProfiles) { profile in
                                Button {
                                    layoutStore.loadProfile(byID: profile.id)
                                    HapticEngine.shared.selection()
                                } label: {
                                    if layoutStore.activeProfileID == profile.id {
                                        Label(profile.name, systemImage: "checkmark")
                                    } else {
                                        Text(profile.name)
                                    }
                                }
                            }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "folder.fill")
                                .font(.system(size: 10))
                            Text(layoutStore.activeProfile?.name ?? "Saves")
                                .font(.system(size: 11, weight: .bold, design: .rounded))
                                .lineLimit(1)
                            Image(systemName: "chevron.up.chevron.down")
                                .font(.system(size: 8))
                        }
                        .foregroundColor(layoutStore.activeProfile != nil ? .black : .white.opacity(0.9))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(
                            Capsule().fill(
                                layoutStore.activeProfile != nil
                                    ? HUDTheme.accentAmber
                                    : Color.white.opacity(0.14)
                            )
                        )
                    }

                    // Dedicated visible Save Game button
                    Button {
                        newProfileName = layoutStore.activeProfile?.name ?? ""
                        showSaveAsAlert = true
                        HapticEngine.shared.selection()
                    } label: {
                        HStack(spacing: 3) {
                            Image(systemName: "plus.circle.fill")
                                .font(.system(size: 10))
                            Text("Save")
                                .font(.system(size: 10, weight: .bold, design: .rounded))
                        }
                        .foregroundColor(HUDTheme.accentCyan)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 5)
                        .background(
                            Capsule()
                                .fill(HUDTheme.accentCyan.opacity(0.16))
                                .overlay(Capsule().stroke(HUDTheme.accentCyan.opacity(0.45), lineWidth: 0.8))
                        )
                    }
                    .buttonStyle(.plain)

                    ForEach(LayoutPreset.allCases) { preset in
                        Button {
                            layoutStore.applyPreset(preset)
                            HapticEngine.shared.selection()
                        } label: {
                            Text(preset.rawValue)
                                .font(.system(size: 10, weight: .semibold, design: .rounded))
                                .foregroundColor(
                                    layoutStore.activeProfileID == nil && layoutStore.activePreset == preset
                                        ? .black
                                        : .white.opacity(0.86)
                                )
                                .padding(.horizontal, 9)
                                .padding(.vertical, 5)
                                .background(
                                    Capsule().fill(
                                        layoutStore.activeProfileID == nil && layoutStore.activePreset == preset
                                            ? HUDTheme.accentCyan
                                            : Color.white.opacity(0.10)
                                    )
                                )
                        }
                        .buttonStyle(.plain)
                    }

                    Button {
                        layoutStore.snapToGrid.toggle()
                        HapticEngine.shared.selection()
                    } label: {
                        HStack(spacing: 3) {
                            Image(systemName: "grid")
                            Text("Snap")
                        }
                        .font(.system(size: 10, weight: .semibold, design: .rounded))
                        .foregroundColor(layoutStore.snapToGrid ? HUDTheme.accentCyan : .white.opacity(0.75))
                        .padding(.horizontal, 8)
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
                            .font(.system(size: 10, weight: .semibold, design: .rounded))
                            .foregroundColor(HUDTheme.accentCoral)
                            .padding(.horizontal, 9)
                            .padding(.vertical, 5)
                            .background(Capsule().fill(HUDTheme.accentCoral.opacity(0.14)))
                    }
                    .buttonStyle(.plain)

                    Button(action: onSaveDone) {
                        Text("Done")
                            .font(.system(size: 11, weight: .bold, design: .rounded))
                            .foregroundColor(.black)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 5)
                            .background(Capsule().fill(HUDTheme.accentGreen))
                    }
                    .buttonStyle(.plain)
                }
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
        .alert("Save Layout for Game", isPresented: $showSaveAsAlert) {
            TextField("e.g. FIFA, PUBG, GTA", text: $newProfileName)
            Button("Save") {
                if layoutStore.saveProfileAs(name: newProfileName) != nil {
                    HapticEngine.shared.impact(.light)
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Enter a game name to save the current button positions, sizes, and opacity.")
        }
        .alert("Rename Layout", isPresented: $showRenameAlert) {
            TextField("Game name", text: $renameProfileText)
            Button("Rename") {
                if let activeID = layoutStore.activeProfileID {
                    layoutStore.renameProfile(activeID, to: renameProfileText)
                    HapticEngine.shared.selection()
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Enter a new name for this saved layout.")
        }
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
