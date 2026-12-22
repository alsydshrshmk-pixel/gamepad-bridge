import Foundation
import UIKit

/// Non-blocking haptic feedback dispatcher on a dedicated serial queue.
final class HapticEngine {
    static let shared = HapticEngine()

    private let queue = DispatchQueue(label: "com.gamepadbridge.haptics", qos: .userInteractive)
    private var lightGenerator: UIImpactFeedbackGenerator?
    private var mediumGenerator: UIImpactFeedbackGenerator?
    private var selectionGenerator: UISelectionFeedbackGenerator?
    var isEnabled: Bool = true

    private init() {
        DispatchQueue.main.async { [weak self] in
            self?.lightGenerator = UIImpactFeedbackGenerator(style: .light)
            self?.mediumGenerator = UIImpactFeedbackGenerator(style: .medium)
            self?.selectionGenerator = UISelectionFeedbackGenerator()
            self?.lightGenerator?.prepare()
        }
    }

    func impact(_ style: UIImpactFeedbackGenerator.FeedbackStyle = .light) {
        guard isEnabled else { return }
        queue.async { [weak self] in
            DispatchQueue.main.async {
                guard let self = self, self.isEnabled else { return }
                let gen = (style == .medium || style == .heavy) ? self.mediumGenerator : self.lightGenerator
                gen?.impactOccurred(intensity: style == .light ? 0.65 : 0.9)
            }
        }
    }

    func selection() {
        guard isEnabled else { return }
        queue.async { [weak self] in
            DispatchQueue.main.async {
                guard let self = self, self.isEnabled else { return }
                self.selectionGenerator?.selectionChanged()
            }
        }
    }
}
