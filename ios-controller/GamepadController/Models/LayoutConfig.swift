import CoreGraphics
import Foundation

enum ControlID: String, CaseIterable, Codable, Identifiable {
    case dpad
    case leftStick
    case rightStick
    case faceButtons
    case l1
    case l2
    case r1
    case r2
    case select
    case start

    var id: String { rawValue }

    var displayName: String {
        switch self {
        case .dpad: return "D-Pad"
        case .leftStick: return "Left Stick"
        case .rightStick: return "Right Stick"
        case .faceButtons: return "Face Buttons"
        case .l1: return "L1 / LB"
        case .l2: return "L2 / LT"
        case .r1: return "R1 / RB"
        case .r2: return "R2 / RT"
        case .select: return "Select"
        case .start: return "Start"
        }
    }

    var baseSize: CGSize {
        switch self {
        case .dpad: return CGSize(width: 126, height: 126)
        case .leftStick: return CGSize(width: 132, height: 132)
        case .rightStick: return CGSize(width: 124, height: 124)
        case .faceButtons: return CGSize(width: 146, height: 146)
        case .l1, .r1: return CGSize(width: 96, height: 40)
        case .l2, .r2: return CGSize(width: 108, height: 44)
        case .select, .start: return CGSize(width: 78, height: 32)
        }
    }
}

enum LayoutPreset: String, CaseIterable, Codable, Identifiable {
    case standard = "Default"
    case football = "Football / PES"
    case shooter = "Action / Shooter"

    var id: String { rawValue }
}

struct ControlLayoutItem: Codable, Equatable, Identifiable {
    var controlID: ControlID
    var relativeX: Double // 0..1 of canvas width
    var relativeY: Double // 0..1 of canvas height
    var scale: Double     // 0.6..1.8
    var opacity: Double   // 0.3..1.0
    var isVisible: Bool

    var id: ControlID { controlID }

    mutating func clamp() {
        relativeX = min(0.95, max(0.05, relativeX))
        relativeY = min(0.94, max(0.12, relativeY))
        scale = min(1.8, max(0.6, scale))
        opacity = min(1.0, max(0.3, opacity))
    }

    func clampedCopy() -> ControlLayoutItem {
        var copy = self
        copy.clamp()
        return copy
    }

    func clampedCenter(in size: CGSize) -> CGPoint {
        let halfW = min(size.width * 0.45, (controlID.baseSize.width * scale) * 0.5)
        let halfH = min(size.height * 0.45, (controlID.baseSize.height * scale) * 0.5)
        let minX = halfW + 8
        let maxX = max(minX, size.width - halfW - 8)
        let minY = max(halfH + 46, 56) // keep clear of top status HUD
        let maxY = max(minY, size.height - halfH - 6)
        let x = min(maxX, max(minX, relativeX * size.width))
        let y = min(maxY, max(minY, relativeY * size.height))
        return CGPoint(x: x, y: y)
    }

    func frame(in size: CGSize) -> CGRect {
        let w = controlID.baseSize.width * scale
        let h = controlID.baseSize.height * scale
        let center = clampedCenter(in: size)
        return CGRect(x: center.x - w * 0.5, y: center.y - h * 0.5, width: w, height: h)
    }
}

final class LayoutStore: ObservableObject {
    @Published var items: [ControlLayoutItem] {
        didSet {
            save()
        }
    }
    @Published var activePreset: LayoutPreset = .standard
    @Published var snapToGrid: Bool = true

    private let storageKey = "GamepadController.layout.v1"
    private let presetKey = "GamepadController.preset.v1"
    private var suppressSave = false

    init() {
        if let presetRaw = UserDefaults.standard.string(forKey: presetKey),
           let preset = LayoutPreset(rawValue: presetRaw) {
            self.activePreset = preset
        }
        if let data = UserDefaults.standard.data(forKey: storageKey),
           let decoded = try? JSONDecoder().decode([ControlLayoutItem].self, from: data),
           !decoded.isEmpty {
            self.items = Self.reconcile(decoded)
        } else {
            self.items = Self.presetItems(for: .standard)
        }
    }

    func item(for id: ControlID) -> ControlLayoutItem {
        items.first(where: { $0.controlID == id }) ?? Self.defaultItem(for: id)
    }

    func updateItem(_ id: ControlID, transform: (inout ControlLayoutItem) -> Void) {
        guard let idx = items.firstIndex(where: { $0.controlID == id }) else { return }
        var copy = items[idx]
        transform(&copy)
        copy.clamp()
        items[idx] = copy
    }

    func nudge(_ id: ControlID, dx: Double, dy: Double) {
        let step = snapToGrid ? 0.02 : 0.006
        updateItem(id) { item in
            item.relativeX += dx * step
            item.relativeY += dy * step
            if snapToGrid {
                item.relativeX = (item.relativeX / 0.02).rounded() * 0.02
                item.relativeY = (item.relativeY / 0.02).rounded() * 0.02
            }
        }
    }

    func applyPreset(_ preset: LayoutPreset) {
        suppressSave = true
        activePreset = preset
        items = Self.presetItems(for: preset)
        suppressSave = false
        save()
    }

    func resetCurrentPreset() {
        applyPreset(activePreset)
    }

    func save() {
        guard !suppressSave else { return }
        let clamped = items.map { $0.clampedCopy() }
        if let data = try? JSONEncoder().encode(clamped) {
            UserDefaults.standard.set(data, forKey: storageKey)
        }
        UserDefaults.standard.set(activePreset.rawValue, forKey: presetKey)
    }

    private static func reconcile(_ decoded: [ControlLayoutItem]) -> [ControlLayoutItem] {
        var map = Dictionary(uniqueKeysWithValues: decoded.map { ($0.controlID, $0.clampedCopy()) })
        for id in ControlID.allCases where map[id] == nil {
            map[id] = defaultItem(for: id)
        }
        return ControlID.allCases.compactMap { map[$0] }
    }

    private static func defaultItem(for id: ControlID) -> ControlLayoutItem {
        presetItems(for: .standard).first(where: { $0.controlID == id })!
    }

    static func presetItems(for preset: LayoutPreset) -> [ControlLayoutItem] {
        switch preset {
        case .standard:
            return [
                ControlLayoutItem(controlID: .l2, relativeX: 0.13, relativeY: 0.20, scale: 1.0, opacity: 0.88, isVisible: true),
                ControlLayoutItem(controlID: .l1, relativeX: 0.13, relativeY: 0.34, scale: 1.0, opacity: 0.88, isVisible: true),
                ControlLayoutItem(controlID: .r2, relativeX: 0.87, relativeY: 0.20, scale: 1.0, opacity: 0.88, isVisible: true),
                ControlLayoutItem(controlID: .r1, relativeX: 0.87, relativeY: 0.34, scale: 1.0, opacity: 0.88, isVisible: true),
                ControlLayoutItem(controlID: .dpad, relativeX: 0.14, relativeY: 0.68, scale: 1.0, opacity: 0.90, isVisible: true),
                ControlLayoutItem(controlID: .leftStick, relativeX: 0.32, relativeY: 0.72, scale: 0.96, opacity: 0.90, isVisible: true),
                ControlLayoutItem(controlID: .rightStick, relativeX: 0.68, relativeY: 0.72, scale: 0.94, opacity: 0.86, isVisible: true),
                ControlLayoutItem(controlID: .faceButtons, relativeX: 0.86, relativeY: 0.66, scale: 1.0, opacity: 0.92, isVisible: true),
                ControlLayoutItem(controlID: .select, relativeX: 0.43, relativeY: 0.24, scale: 0.95, opacity: 0.82, isVisible: true),
                ControlLayoutItem(controlID: .start, relativeX: 0.57, relativeY: 0.24, scale: 0.95, opacity: 0.82, isVisible: true),
            ]

        case .football:
            // Larger left stick + larger face buttons for pass/shoot/through/cross; right stick tucked.
            return [
                ControlLayoutItem(controlID: .l2, relativeX: 0.12, relativeY: 0.20, scale: 1.0, opacity: 0.82, isVisible: true),
                ControlLayoutItem(controlID: .l1, relativeX: 0.12, relativeY: 0.34, scale: 1.12, opacity: 0.92, isVisible: true),
                ControlLayoutItem(controlID: .r2, relativeX: 0.88, relativeY: 0.20, scale: 1.16, opacity: 0.94, isVisible: true),
                ControlLayoutItem(controlID: .r1, relativeX: 0.88, relativeY: 0.34, scale: 1.12, opacity: 0.92, isVisible: true),
                ControlLayoutItem(controlID: .dpad, relativeX: 0.10, relativeY: 0.48, scale: 0.72, opacity: 0.55, isVisible: false),
                ControlLayoutItem(controlID: .leftStick, relativeX: 0.18, relativeY: 0.70, scale: 1.24, opacity: 0.92, isVisible: true),
                ControlLayoutItem(controlID: .rightStick, relativeX: 0.68, relativeY: 0.80, scale: 0.78, opacity: 0.70, isVisible: true),
                ControlLayoutItem(controlID: .faceButtons, relativeX: 0.84, relativeY: 0.68, scale: 1.18, opacity: 0.95, isVisible: true),
                ControlLayoutItem(controlID: .select, relativeX: 0.43, relativeY: 0.22, scale: 0.90, opacity: 0.78, isVisible: true),
                ControlLayoutItem(controlID: .start, relativeX: 0.57, relativeY: 0.22, scale: 0.90, opacity: 0.78, isVisible: true),
            ]

        case .shooter:
            // Prominent dual sticks + triggers L2/R2 scaled up for ADS/fire.
            return [
                ControlLayoutItem(controlID: .l2, relativeX: 0.13, relativeY: 0.21, scale: 1.22, opacity: 0.95, isVisible: true),
                ControlLayoutItem(controlID: .l1, relativeX: 0.13, relativeY: 0.36, scale: 1.0, opacity: 0.88, isVisible: true),
                ControlLayoutItem(controlID: .r2, relativeX: 0.87, relativeY: 0.21, scale: 1.22, opacity: 0.95, isVisible: true),
                ControlLayoutItem(controlID: .r1, relativeX: 0.87, relativeY: 0.36, scale: 1.0, opacity: 0.88, isVisible: true),
                ControlLayoutItem(controlID: .dpad, relativeX: 0.33, relativeY: 0.82, scale: 0.72, opacity: 0.72, isVisible: true),
                ControlLayoutItem(controlID: .leftStick, relativeX: 0.16, relativeY: 0.70, scale: 1.16, opacity: 0.92, isVisible: true),
                ControlLayoutItem(controlID: .rightStick, relativeX: 0.74, relativeY: 0.74, scale: 1.18, opacity: 0.92, isVisible: true),
                ControlLayoutItem(controlID: .faceButtons, relativeX: 0.88, relativeY: 0.58, scale: 0.90, opacity: 0.88, isVisible: true),
                ControlLayoutItem(controlID: .select, relativeX: 0.43, relativeY: 0.22, scale: 0.90, opacity: 0.78, isVisible: true),
                ControlLayoutItem(controlID: .start, relativeX: 0.57, relativeY: 0.22, scale: 0.90, opacity: 0.78, isVisible: true),
            ]
        }
    }
}
