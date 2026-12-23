import CoreHaptics
import Foundation
import UIKit

/// Non-blocking haptic feedback + realistic CoreHaptics dual-motor Xbox 360 Rumble engine.
///
/// - `largeMotor` (0..255): low-frequency, heavy sustained rumble (sharpness ~0.18)
/// - `smallMotor` (0..255): high-frequency, crisp buzzy rumble (sharpness ~0.88)
final class HapticEngine {
    static let shared = HapticEngine()

    private let queue = DispatchQueue(label: "com.gamepadbridge.haptics", qos: .userInteractive)
    private var lightGenerator: UIImpactFeedbackGenerator?
    private var mediumGenerator: UIImpactFeedbackGenerator?
    private var heavyGenerator: UIImpactFeedbackGenerator?
    private var selectionGenerator: UISelectionFeedbackGenerator?

    private var hapticEngine: CHHapticEngine?
    private var rumblePlayer: CHHapticAdvancedPatternPlayer?
    private var supportsHaptics = false
    private var isRumbleActive = false
    private var currentLarge: UInt8 = 0
    private var currentSmall: UInt8 = 0
    private var lastFallbackPulseNs: UInt64 = 0

    var isEnabled: Bool = true
    var rumbleEnabled: Bool = true {
        didSet {
            if !rumbleEnabled {
                stopRumble()
            }
        }
    }
    var rumbleIntensity: Double = 1.0

    private init() {
        supportsHaptics = CHHapticEngine.capabilitiesForHardware().supportsHaptics
        DispatchQueue.main.async { [weak self] in
            self?.lightGenerator = UIImpactFeedbackGenerator(style: .light)
            self?.mediumGenerator = UIImpactFeedbackGenerator(style: .medium)
            self?.heavyGenerator = UIImpactFeedbackGenerator(style: .heavy)
            self?.selectionGenerator = UISelectionFeedbackGenerator()
            self?.lightGenerator?.prepare()
        }
        queue.async { [weak self] in
            self?.setupCoreHaptics()
        }
    }

    private func setupCoreHaptics() {
        guard supportsHaptics else { return }
        do {
            let engine = try CHHapticEngine()
            engine.playsHapticsOnly = true
            engine.isAutoShutdownEnabled = false
            engine.resetHandler = { [weak self] in
                self?.queue.async {
                    self?.rumblePlayer = nil
                    self?.isRumbleActive = false
                    try? self?.hapticEngine?.start()
                }
            }
            engine.stoppedHandler = { [weak self] _ in
                self?.queue.async {
                    self?.rumblePlayer = nil
                    self?.isRumbleActive = false
                }
            }
            try engine.start()
            hapticEngine = engine
        } catch {
            supportsHaptics = false
        }
    }

    func prepare() {
        guard supportsHaptics else { return }
        queue.async { [weak self] in
            guard let self = self else { return }
            if self.hapticEngine == nil {
                self.setupCoreHaptics()
            } else {
                try? self.hapticEngine?.start()
            }
        }
    }

    func impact(_ style: UIImpactFeedbackGenerator.FeedbackStyle = .light) {
        guard isEnabled else { return }
        queue.async { [weak self] in
            DispatchQueue.main.async {
                guard let self = self, self.isEnabled else { return }
                let gen: UIImpactFeedbackGenerator?
                switch style {
                case .heavy: gen = self.heavyGenerator
                case .medium: gen = self.mediumGenerator
                default: gen = self.lightGenerator
                }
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

    /// Apply real-time Xbox 360 dual-motor rumble command (0..255 each).
    func updateRumble(large: UInt8, small: UInt8) {
        queue.async { [weak self] in
            guard let self = self else { return }
            guard self.rumbleEnabled, (large > 0 || small > 0) else {
                self.stopRumbleLocked()
                return
            }
            self.currentLarge = large
            self.currentSmall = small

            let lNorm = Float(large) / 255.0
            let sNorm = Float(small) / 255.0
            let gain = Float(max(0.2, min(1.5, self.rumbleIntensity)))

            // Combine both motors into a single dynamic intensity & weighted sharpness.
            let combinedRaw = min(1.0, max(lNorm, sNorm * 0.92) * 0.85 + (lNorm + sNorm) * 0.25)
            let intensity = min(1.0, max(0.05, combinedRaw * gain))
            let weightSum = max(0.001, lNorm + sNorm)
            let sharpness = min(0.95, max(0.15, (lNorm * 0.18 + sNorm * 0.88) / weightSum))

            if self.supportsHaptics {
                self.driveCoreHapticsLocked(intensity: intensity, sharpness: sharpness)
            } else {
                self.driveFallbackPulseLocked(intensity: intensity)
            }
        }
    }

    func stopRumble() {
        queue.async { [weak self] in
            self?.stopRumbleLocked()
        }
    }

    /// Short punchy dual-motor test pulse for verifying vibration in Settings.
    func testRumble() {
        updateRumble(large: 230, small: 180)
        queue.asyncAfter(deadline: .now() + 0.35) { [weak self] in
            self?.stopRumbleLocked()
        }
    }

    private func driveCoreHapticsLocked(intensity: Float, sharpness: Float) {
        if hapticEngine == nil {
            setupCoreHaptics()
        }
        guard let engine = hapticEngine else {
            driveFallbackPulseLocked(intensity: intensity)
            return
        }

        if isRumbleActive, let player = rumblePlayer {
            let intParam = CHHapticDynamicParameter(
                parameterID: .hapticIntensityControl,
                value: intensity,
                relativeTime: 0
            )
            // hapticSharpnessControl is additive relative to the event's base sharpness (0.5).
            let shpParam = CHHapticDynamicParameter(
                parameterID: .hapticSharpnessControl,
                value: max(-0.5, min(0.5, sharpness - 0.5)),
                relativeTime: 0
            )
            do {
                try player.sendParameters([intParam, shpParam], atTime: 0)
                return
            } catch {
                rumblePlayer = nil
                isRumbleActive = false
            }
        }

        do {
            try engine.start()
            // Always start base continuous event at intensity=1.0, sharpness=0.5 so subsequent
            // multiplicative intensityControl & additive sharpnessControl span the full range.
            let event = CHHapticEvent(
                eventType: .hapticContinuous,
                parameters: [
                    CHHapticEventParameter(parameterID: .hapticIntensity, value: 1.0),
                    CHHapticEventParameter(parameterID: .hapticSharpness, value: 0.5),
                ],
                relativeTime: 0,
                duration: 30.0
            )
            let pattern = try CHHapticPattern(events: [event], parameters: [])
            let player = try engine.makeAdvancedPlayer(with: pattern)
            player.loopEnabled = true
            let initInt = CHHapticDynamicParameter(
                parameterID: .hapticIntensityControl,
                value: intensity,
                relativeTime: 0
            )
            let initShp = CHHapticDynamicParameter(
                parameterID: .hapticSharpnessControl,
                value: max(-0.5, min(0.5, sharpness - 0.5)),
                relativeTime: 0
            )
            try player.sendParameters([initInt, initShp], atTime: 0)
            try player.start(atTime: 0)
            rumblePlayer = player
            isRumbleActive = true
        } catch {
            isRumbleActive = false
            driveFallbackPulseLocked(intensity: intensity)
        }
    }

    private func stopRumbleLocked() {
        currentLarge = 0
        currentSmall = 0
        if let player = rumblePlayer {
            try? player.stop(atTime: 0)
            rumblePlayer = nil
        }
        isRumbleActive = false
    }

    private func driveFallbackPulseLocked(intensity: Float) {
        let nowNs = DispatchTime.now().uptimeNanoseconds
        guard nowNs - lastFallbackPulseNs >= 70_000_000 else { return }
        lastFallbackPulseNs = nowNs
        DispatchQueue.main.async { [weak self] in
            let gen = intensity > 0.6 ? self?.heavyGenerator : self?.mediumGenerator
            gen?.impactOccurred(intensity: CGFloat(intensity))
        }
    }
}
