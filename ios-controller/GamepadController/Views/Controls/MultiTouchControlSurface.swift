import SwiftUI
import UIKit

/// True simultaneous multi-touch input surface powered by UIKit (`UITouch` identity tracking).
/// Mounted strictly during gameplay mode so touches never conflict with Edit Layout gestures.
struct MultiTouchControlSurface: UIViewRepresentable {
    let layoutItems: [ControlLayoutItem]
    let canvasSize: CGSize
    let resetToken: Int
    let onStateChange: (ControllerState, Bool) -> Void

    func makeUIView(context: Context) -> TouchCaptureUIView {
        let view = TouchCaptureUIView()
        view.backgroundColor = .clear
        view.isMultipleTouchEnabled = true
        view.isExclusiveTouch = false
        view.onStateChange = onStateChange
        view.updateLayout(items: layoutItems, canvasSize: canvasSize)
        return view
    }

    func updateUIView(_ uiView: TouchCaptureUIView, context: Context) {
        uiView.onStateChange = onStateChange
        uiView.updateLayout(items: layoutItems, canvasSize: canvasSize)
        if uiView.lastResetToken != resetToken {
            uiView.lastResetToken = resetToken
            uiView.cancelAllTouchesAndReset()
        }
    }

    static func dismantleUIView(_ uiView: TouchCaptureUIView, coordinator: ()) {
        uiView.cancelAllTouchesAndReset()
    }
}

final class TouchCaptureUIView: UIView {
    private struct ActiveTouch {
        let controlID: ControlID
        let origin: CGPoint
        var current: CGPoint
    }

    var onStateChange: ((ControllerState, Bool) -> Void)?
    var lastResetToken: Int = 0

    private var layoutItems: [ControlLayoutItem] = []
    private var canvasSize: CGSize = .zero
    private var activeTouches: [ObjectIdentifier: ActiveTouch] = [:]
    private var currentState = ControllerState()
    private var previousButtons: ButtonFlag = []

    func updateLayout(items: [ControlLayoutItem], canvasSize: CGSize) {
        self.layoutItems = items
        self.canvasSize = canvasSize
    }

    override func willMove(toWindow newWindow: UIWindow?) {
        super.willMove(toWindow: newWindow)
        if newWindow == nil {
            cancelAllTouchesAndReset()
        }
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        for touch in touches {
            let loc = touch.location(in: self)
            if let hit = hitTestControl(at: loc) {
                let id = ObjectIdentifier(touch)
                let frame = hit.frame(in: canvasSize)
                let center = CGPoint(x: frame.midX, y: frame.midY)
                activeTouches[id] = ActiveTouch(controlID: hit.controlID, origin: center, current: loc)
            }
        }
        recomputeState(triggerHaptics: true)
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) {
        var changed = false
        for touch in touches {
            let id = ObjectIdentifier(touch)
            if var entry = activeTouches[id] {
                entry.current = touch.location(in: self)
                activeTouches[id] = entry
                changed = true
            }
        }
        if changed {
            recomputeState(triggerHaptics: false)
        }
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) {
        for touch in touches {
            activeTouches.removeValue(forKey: ObjectIdentifier(touch))
        }
        recomputeState(triggerHaptics: false)
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) {
        for touch in touches {
            activeTouches.removeValue(forKey: ObjectIdentifier(touch))
        }
        recomputeState(triggerHaptics: false)
    }

    func cancelAllTouchesAndReset() {
        activeTouches.removeAll()
        if !currentState.isNeutral {
            currentState.reset()
            previousButtons = []
            onStateChange?(currentState, true)
        }
    }

    private func hitTestControl(at point: CGPoint) -> ControlLayoutItem? {
        guard canvasSize.width > 0, canvasSize.height > 0 else { return nil }
        var best: (item: ControlLayoutItem, dist: CGFloat)?

        for item in layoutItems where item.isVisible {
            let frame = item.frame(in: canvasSize).insetBy(dx: -12, dy: -12)
            if frame.contains(point) {
                let dist = hypot(point.x - frame.midX, point.y - frame.midY)
                if let currentBest = best {
                    if dist < currentBest.dist {
                        best = (item, dist)
                    }
                } else {
                    best = (item, dist)
                }
            }
        }
        return best?.item
    }

    private func recomputeState(triggerHaptics: Bool) {
        var next = ControllerState()
        let size = canvasSize

        for entry in activeTouches.values {
            guard let item = layoutItems.first(where: { $0.controlID == entry.controlID }) else { continue }
            let frame = item.frame(in: size)
            let dx = entry.current.x - frame.midX
            let dy = entry.current.y - frame.midY

            switch entry.controlID {
            case .leftStick:
                let radius = max(24.0, frame.width * 0.40)
                let dist = hypot(dx, dy)
                let clamped = min(1.0, dist / radius)
                if dist > 0.001 {
                    next.leftStick = CGPoint(x: (dx / dist) * clamped, y: (-dy / dist) * clamped)
                }
            case .rightStick:
                let radius = max(24.0, frame.width * 0.40)
                let dist = hypot(dx, dy)
                let clamped = min(1.0, dist / radius)
                if dist > 0.001 {
                    next.rightStick = CGPoint(x: (dx / dist) * clamped, y: (-dy / dist) * clamped)
                }
            case .dpad:
                let dead = frame.width * 0.12
                if dy < -dead { next.buttons.insert(.dpadUp) }
                if dy > dead { next.buttons.insert(.dpadDown) }
                if dx < -dead { next.buttons.insert(.dpadLeft) }
                if dx > dead { next.buttons.insert(.dpadRight) }
            case .faceButtons:
                let radius = max(14.0, frame.width * 0.14)
                let dist = hypot(dx, dy)
                if dist >= radius * 0.55 {
                    let angle = Double(atan2(dy, dx)) // -pi..pi, down is positive pi/2
                    if angle >= -Double.pi * 0.75 && angle < -Double.pi * 0.25 {
                        next.buttons.insert(.y)
                    } else if angle >= -Double.pi * 0.25 && angle < Double.pi * 0.25 {
                        next.buttons.insert(.b)
                    } else if angle >= Double.pi * 0.25 && angle < Double.pi * 0.75 {
                        next.buttons.insert(.a)
                    } else {
                        next.buttons.insert(.x)
                    }
                }
            case .l1:
                next.buttons.insert(.leftShoulder)
            case .r1:
                next.buttons.insert(.rightShoulder)
            case .l2:
                next.leftTrigger = 1.0
            case .l3:
                next.buttons.insert(.leftThumb)
            case .r2:
                next.rightTrigger = 1.0
            case .r3:
                next.buttons.insert(.rightThumb)
            case .select:
                next.buttons.insert(.back)
            case .start:
                next.buttons.insert(.start)
            }
        }

        let buttonEdge = next.buttons != previousButtons
        let newlyPressed = !next.buttons.subtracting(previousButtons).isEmpty
        let triggerPressed = (next.leftTrigger > 0.5 && currentState.leftTrigger <= 0.5) ||
                             (next.rightTrigger > 0.5 && currentState.rightTrigger <= 0.5)

        if triggerHaptics || newlyPressed || triggerPressed {
            if newlyPressed || triggerPressed {
                HapticEngine.shared.impact(.light)
            }
        }

        if next != currentState {
            let urgent = buttonEdge || next.isNeutral
            currentState = next
            previousButtons = next.buttons
            onStateChange?(next, urgent)
        }
    }
}
