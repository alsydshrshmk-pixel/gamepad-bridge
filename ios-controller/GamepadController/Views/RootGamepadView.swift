import SwiftUI

struct RootGamepadView: View {
    @EnvironmentObject var settings: AppSettings
    @EnvironmentObject var layoutStore: LayoutStore
    @EnvironmentObject var transport: TransportManager
    @EnvironmentObject var audioStream: AudioStreamService
    @Environment(\.scenePhase) private var scenePhase

    @State private var controllerState = ControllerState()
    @State private var isEditingLayout = false
    @State private var showSettings = false
    @State private var selectedControl: ControlID = .leftStick
    @State private var resetToken = 0

    var body: some View {
        ZStack {
            // Dark gaming HUD ambient background
            LinearGradient(
                colors: [HUDTheme.backgroundTop, HUDTheme.backgroundBottom],
                startPoint: .top,
                endPoint: .bottom
            )
            .ignoresSafeArea()

            // Subtle ambient radial glows behind left & right thumb zones
            HStack {
                Circle()
                    .fill(HUDTheme.accentCyan.opacity(0.09))
                    .frame(width: 340, height: 340)
                    .blur(radius: 90)
                    .offset(x: -60, y: 40)
                Spacer()
                Circle()
                    .fill(HUDTheme.accentIndigo.opacity(0.11))
                    .frame(width: 340, height: 340)
                    .blur(radius: 90)
                    .offset(x: 60, y: 40)
            }
            .ignoresSafeArea()

            // Main safe-area-aware controller canvas
            ControllerCanvasView(
                layoutStore: layoutStore,
                controllerState: controllerState,
                usePlayStationLabels: settings.usePlayStationLabels,
                isEditing: isEditingLayout,
                selectedControl: $selectedControl,
                resetToken: resetToken,
                onStateChange: { newState, urgent in
                    controllerState = newState
                    transport.sendState(newState, urgent: urgent)
                }
            )
            .ignoresSafeArea(.keyboard)

            // Compact top status bar
            VStack {
                TopStatusBarView(
                    transport: transport,
                    isEditingLayout: isEditingLayout,
                    onReconnect: {
                        resetInputsAndNotify()
                        transport.connect(using: settings)
                        HapticEngine.shared.selection()
                    },
                    onToggleEdit: {
                        withAnimation(.spring(response: 0.28, dampingFraction: 0.85)) {
                            resetInputsAndNotify()
                            isEditingLayout.toggle()
                        }
                        HapticEngine.shared.selection()
                    },
                    onOpenSettings: {
                        resetInputsAndNotify()
                        showSettings = true
                    }
                )
                .padding(.top, 8)
                Spacer()
            }

            // Floating inspector bar during Edit Layout mode
            if isEditingLayout {
                VStack {
                    Spacer()
                    EditLayoutInspectorView(
                        layoutStore: layoutStore,
                        selectedControl: $selectedControl,
                        onSaveDone: {
                            layoutStore.save()
                            withAnimation(.spring(response: 0.28, dampingFraction: 0.85)) {
                                isEditingLayout = false
                            }
                            HapticEngine.shared.impact(.light)
                        }
                    )
                    .padding(.horizontal, 16)
                    .padding(.bottom, 10)
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .statusBarHidden(true)
        .persistentSystemOverlays(.hidden)
        .sheet(isPresented: $showSettings) {
            SettingsSheetView(
                settings: settings,
                transport: transport,
                audioStream: audioStream,
                onApplyAndReconnect: {
                    resetInputsAndNotify()
                    transport.connect(using: settings)
                }
            )
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true
            HapticEngine.shared.isEnabled = settings.hapticsEnabled
            HapticEngine.shared.rumbleEnabled = settings.rumbleEnabled
            HapticEngine.shared.rumbleIntensity = settings.rumbleIntensity
            HapticEngine.shared.prepare()
            transport.connect(using: settings)
            syncAudioStream()
        }
        .onDisappear {
            audioStream.stop()
            HapticEngine.shared.stopRumble()
            resetInputsAndNotify()
            UIApplication.shared.isIdleTimerDisabled = false
        }
        .onChange(of: scenePhase) { newPhase in
            if newPhase != .active {
                HapticEngine.shared.stopRumble()
                resetInputsAndNotify()
                transport.disconnect(sendNeutral: true)
                audioStream.stop()
            } else {
                UIApplication.shared.isIdleTimerDisabled = true
                HapticEngine.shared.prepare()
                transport.connect(using: settings)
                syncAudioStream()
            }
        }
        .onChange(of: settings.streamPCAudio) { _ in syncAudioStream() }
        .onChange(of: settings.audioJitterPreset) { _ in syncAudioStream() }
        .onChange(of: settings.wifiHostIP) { _ in syncAudioStream() }
        .onChange(of: settings.usbGatewayOverride) { _ in syncAudioStream() }
        .onChange(of: settings.transportMode) { _ in syncAudioStream() }
        .onChange(of: transport.connectionState) { state in
            if !state.isActive {
                HapticEngine.shared.stopRumble()
                resetInputsAndNotify()
            }
        }
    }

    private func resetInputsAndNotify() {
        resetToken &+= 1
        if !controllerState.isNeutral {
            controllerState.reset()
        }
        HapticEngine.shared.stopRumble()
        transport.sendNeutralReset()
    }

    private func syncAudioStream() {
        guard settings.streamPCAudio, scenePhase == .active else {
            audioStream.stop()
            return
        }
        audioStream.start(
            host: settings.resolvedAudioTargetHost,
            preset: settings.audioJitterPreset
        )
    }
}
