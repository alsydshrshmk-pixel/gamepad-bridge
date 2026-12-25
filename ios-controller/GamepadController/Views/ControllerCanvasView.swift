import SwiftUI

struct ControllerCanvasView: View {
    @ObservedObject var layoutStore: LayoutStore
    let controllerState: ControllerState
    let usePlayStationLabels: Bool
    let isEditing: Bool
    @Binding var selectedControl: ControlID
    let resetToken: Int
    let touchpadSensitivity: Double
    let onStateChange: (ControllerState, Bool) -> Void
    let onTouchpadMouse: (MouseAction, Int16, Int16, Int16) -> Void

    @State private var dragStartCenter: [ControlID: CGPoint] = [:]
    @State private var pinchStartScale: [ControlID: Double] = [:]
    @State private var isTouchpadActive = false

    var body: some View {
        GeometryReader { geo in
            let size = geo.size
            ZStack {
                if isEditing && layoutStore.snapToGrid {
                    GridOverlayView()
                        .allowsHitTesting(false)
                }

                // Render controls in their clamped positions.
                // IMPORTANT: hit-testing modifiers (contentShape + gestures) MUST be applied
                // BEFORE `.position(center)` because `.position` expands the layout frame to
                // fill the entire parent ZStack.
                ForEach(layoutStore.items) { item in
                    let center = item.clampedCenter(in: size)
                    let isSelected = isEditing && selectedControl == item.controlID
                    let hitWidth = max(48, item.controlID.baseSize.width * item.scale + 16)
                    let hitHeight = max(44, item.controlID.baseSize.height * item.scale + 16)

                    if isEditing {
                        ControlVisualView(
                            item: item,
                            state: ControllerState(),
                            usePlayStationLabels: usePlayStationLabels,
                            isEditing: true,
                            isSelected: isSelected
                        )
                        .frame(width: hitWidth, height: hitHeight)
                        .contentShape(Rectangle())
                        .onTapGesture {
                            selectedControl = item.controlID
                            HapticEngine.shared.selection()
                        }
                        .gesture(
                            DragGesture(minimumDistance: 2, coordinateSpace: .named("canvas"))
                                .onChanged { value in
                                    selectedControl = item.controlID
                                    let start = dragStartCenter[item.controlID] ?? center
                                    if dragStartCenter[item.controlID] == nil {
                                        dragStartCenter[item.controlID] = center
                                    }
                                    var relX = Double((start.x + value.translation.width) / max(1, size.width))
                                    var relY = Double((start.y + value.translation.height) / max(1, size.height))
                                    if layoutStore.snapToGrid {
                                        relX = (relX / 0.02).rounded() * 0.02
                                        relY = (relY / 0.02).rounded() * 0.02
                                    }
                                    layoutStore.updateItem(item.controlID) { copy in
                                        copy.relativeX = relX
                                        copy.relativeY = relY
                                    }
                                }
                                .onEnded { _ in
                                    dragStartCenter.removeValue(forKey: item.controlID)
                                }
                        )
                        .simultaneousGesture(
                            MagnificationGesture()
                                .onChanged { mag in
                                    selectedControl = item.controlID
                                    let baseScale = pinchStartScale[item.controlID] ?? item.scale
                                    if pinchStartScale[item.controlID] == nil {
                                        pinchStartScale[item.controlID] = item.scale
                                    }
                                    layoutStore.updateItem(item.controlID) { copy in
                                        copy.scale = baseScale * Double(mag)
                                    }
                                }
                                .onEnded { _ in
                                    pinchStartScale.removeValue(forKey: item.controlID)
                                }
                        )
                        .position(center)
                        .zIndex(isSelected ? 10 : 1)
                    } else {
                        ControlVisualView(
                            item: item,
                            state: controllerState,
                            usePlayStationLabels: usePlayStationLabels,
                            isEditing: false,
                            isSelected: false,
                            isTouchpadActive: item.controlID == .touchpad && isTouchpadActive
                        )
                        .position(center)
                        .allowsHitTesting(false)
                    }
                }

                // True UIKit multi-touch overlay is mounted ONLY in gameplay mode.
                if !isEditing {
                    MultiTouchControlSurface(
                        layoutItems: layoutStore.items,
                        canvasSize: size,
                        resetToken: resetToken,
                        onStateChange: onStateChange
                    )
                    .frame(width: size.width, height: size.height)

                    // Dedicated isolated touch surface for the PS4-style center touchpad.
                    let touchpadItem = layoutStore.item(for: .touchpad)
                    if touchpadItem.isVisible {
                        let padFrame = touchpadItem.frame(in: size)
                        TouchpadSurfaceView(
                            sensitivity: touchpadSensitivity,
                            resetToken: resetToken,
                            onMouseAction: onTouchpadMouse,
                            onActiveChange: { active in
                                isTouchpadActive = active
                            }
                        )
                        .frame(width: padFrame.width, height: padFrame.height)
                        .position(x: padFrame.midX, y: padFrame.midY)
                        .zIndex(5)
                    }
                }
            }
            .coordinateSpace(name: "canvas")
            .frame(width: size.width, height: size.height)
            .clipped()
            .onChange(of: layoutStore.activeProfileID) { _ in
                dragStartCenter.removeAll()
                pinchStartScale.removeAll()
            }
            .onChange(of: layoutStore.activePreset) { _ in
                dragStartCenter.removeAll()
                pinchStartScale.removeAll()
            }
        }
    }
}

private struct GridOverlayView: View {
    var body: some View {
        Canvas { context, size in
            let stepX = size.width / 20.0
            let stepY = size.height / 12.0
            var path = Path()
            var x: CGFloat = stepX
            while x < size.width {
                path.move(to: CGPoint(x: x, y: 0))
                path.addLine(to: CGPoint(x: x, y: size.height))
                x += stepX
            }
            var y: CGFloat = stepY
            while y < size.height {
                path.move(to: CGPoint(x: 0, y: y))
                path.addLine(to: CGPoint(x: size.width, y: y))
                y += stepY
            }
            context.stroke(path, with: .color(Color.white.opacity(0.06)), lineWidth: 0.75)

            // Center crosshair guide
            var centerPath = Path()
            centerPath.move(to: CGPoint(x: size.width * 0.5, y: 0))
            centerPath.addLine(to: CGPoint(x: size.width * 0.5, y: size.height))
            context.stroke(centerPath, with: .color(HUDTheme.accentCyan.opacity(0.22)), style: StrokeStyle(lineWidth: 1, dash: [4, 4]))
        }
    }
}
