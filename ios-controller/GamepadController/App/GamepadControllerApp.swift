import SwiftUI

@main
struct GamepadControllerApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    @StateObject private var settings = AppSettings()
    @StateObject private var layoutStore = LayoutStore()
    @StateObject private var transport = TransportManager()

    var body: some Scene {
        WindowGroup {
            RootGamepadView()
                .environmentObject(settings)
                .environmentObject(layoutStore)
                .environmentObject(transport)
                .preferredColorScheme(.dark)
                .onReceive(NotificationCenter.default.publisher(for: UIApplication.willTerminateNotification)) { _ in
                    transport.disconnect(sendNeutral: true)
                }
        }
    }
}
