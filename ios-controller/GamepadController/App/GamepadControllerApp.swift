import SwiftUI

@main
struct GamepadControllerApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    @StateObject private var settings = AppSettings()
    @StateObject private var layoutStore = LayoutStore()
    @StateObject private var transport = TransportManager()
    @StateObject private var audioStream = AudioStreamService()

    var body: some Scene {
        WindowGroup {
            RootGamepadView()
                .environmentObject(settings)
                .environmentObject(layoutStore)
                .environmentObject(transport)
                .environmentObject(audioStream)
                .preferredColorScheme(.dark)
                .onReceive(NotificationCenter.default.publisher(for: UIApplication.willTerminateNotification)) { _ in
                    transport.disconnect(sendNeutral: true)
                    audioStream.stop()
                }
        }
    }
}
