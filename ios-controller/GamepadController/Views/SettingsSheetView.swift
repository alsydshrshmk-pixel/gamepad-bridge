import SwiftUI

struct SettingsSheetView: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var transport: TransportManager
    @ObservedObject var audioStream: AudioStreamService
    let onApplyAndReconnect: () -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var portText: String = ""
    @State private var detectedUSB: String?

    var body: some View {
        NavigationView {
            Form {
                Section("Transport Mode") {
                    Picker("Active Transport", selection: $settings.transportMode) {
                        ForEach(TransportMode.allCases) { mode in
                            Label(mode.displayName, systemImage: mode.symbolName)
                                .tag(mode)
                        }
                    }
                    .pickerStyle(.segmented)
                }

                if settings.transportMode == .wifiUDP {
                    Section("Wi-Fi UDP Settings") {
                        Button {
                            commitPort()
                            transport.autoFindPC(port: settings.udpPort, usbOnly: false)
                        } label: {
                            HStack {
                                Image(systemName: "magnifyingglass.circle.fill")
                                    .foregroundColor(.cyan)
                                Text(transport.isScanning ? "Searching for PC…" : "Auto-Find PC on Wi-Fi")
                                    .fontWeight(.semibold)
                                Spacer()
                                if transport.isScanning { ProgressView() }
                            }
                        }

                        if !transport.discoveredServers.isEmpty {
                            ForEach(transport.discoveredServers) { srv in
                                Button {
                                    settings.wifiHostIP = srv.ip
                                    settings.udpPort = srv.port
                                    portText = String(srv.port)
                                    settings.useBroadcastDiscovery = false
                                    HapticEngine.shared.selection()
                                } label: {
                                    HStack {
                                        Image(systemName: srv.isUSB ? "cable.connector" : "desktopcomputer")
                                            .foregroundColor(.green)
                                        VStack(alignment: .leading) {
                                            Text(srv.name).foregroundColor(.primary)
                                            Text("\(srv.ip):\(srv.port)")
                                                .font(.caption.monospaced())
                                                .foregroundColor(.secondary)
                                        }
                                        Spacer()
                                        if settings.wifiHostIP == srv.ip {
                                            Image(systemName: "checkmark.circle.fill").foregroundColor(.green)
                                        }
                                    }
                                }
                            }
                        }

                        HStack {
                            Text("PC IP Address")
                            Spacer()
                            TextField("192.168.1.100", text: $settings.wifiHostIP)
                                .keyboardType(.decimalPad)
                                .multilineTextAlignment(.trailing)
                                .foregroundColor(.cyan)
                        }
                        HStack {
                            Text("UDP Port")
                            Spacer()
                            TextField("5005", text: $portText)
                                .keyboardType(.numberPad)
                                .multilineTextAlignment(.trailing)
                                .foregroundColor(.cyan)
                        }
                        Text("Make sure GamepadServer.exe is running and click 'Open Firewall Port' in its window if your PC does not reply.")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                } else if settings.transportMode == .usbWired {
                    Section("USB Wired (Personal Hotspot over USB)") {
                        HStack {
                            Text("Detected iPhone USB IP")
                            Spacer()
                            Text(detectedUSB ?? "Not active")
                                .font(.system(.caption, design: .monospaced))
                                .foregroundColor(detectedUSB == nil ? .orange : .green)
                        }

                        Button {
                            commitPort()
                            transport.autoFindPC(port: settings.udpPort, usbOnly: true)
                        } label: {
                            HStack {
                                Image(systemName: "cable.connector")
                                    .foregroundColor(.cyan)
                                Text(transport.isScanning ? "Scanning USB Subnet…" : "Auto-Find PC on USB")
                                    .fontWeight(.semibold)
                                Spacer()
                                if transport.isScanning { ProgressView() }
                            }
                        }

                        if !transport.discoveredServers.isEmpty {
                            ForEach(transport.discoveredServers) { srv in
                                Button {
                                    settings.usbGatewayOverride = srv.ip
                                    settings.udpPort = srv.port
                                    portText = String(srv.port)
                                    HapticEngine.shared.selection()
                                } label: {
                                    HStack {
                                        Image(systemName: "checkmark.circle.fill").foregroundColor(.green)
                                        Text("\(srv.name) (\(srv.ip))")
                                            .font(.callout.monospaced())
                                            .foregroundColor(.primary)
                                    }
                                }
                            }
                        }

                        HStack {
                            Text("Target PC IP Override")
                            Spacer()
                            TextField("Auto (\(settings.resolvedUSBTargetHost))", text: $settings.usbGatewayOverride)
                                .keyboardType(.decimalPad)
                                .multilineTextAlignment(.trailing)
                                .foregroundColor(.cyan)
                        }
                        HStack {
                            Text("UDP Port")
                            Spacer()
                            TextField("5005", text: $portText)
                                .keyboardType(.numberPad)
                                .multilineTextAlignment(.trailing)
                                .foregroundColor(.cyan)
                        }
                        Text("1) Plug iPhone into PC via USB.\n2) Enable Settings → Personal Hotspot → Allow Others to Join.\n3) Tap 'Auto-Find PC on USB' above.")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                } else {
                    Section("Bluetooth (CoreBluetooth BLE GATT)") {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text("Max Packet Rate")
                                Spacer()
                                Text(String(format: "%.0f Hz", settings.bleMaxHz))
                                    .font(.system(.body, design: .monospaced))
                                    .foregroundColor(.cyan)
                            }
                            Slider(value: $settings.bleMaxHz, in: 15...90, step: 5)
                                .tint(.cyan)
                        }
                        Text("Pick 'Bluetooth (BLE)' in GamepadServer.exe on Windows, click Start Server, and keep this iPhone app open in the foreground.")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                }

                Section("Controls & Feedback") {
                    Toggle("PlayStation Labels (× ○ □ △)", isOn: $settings.usePlayStationLabels)
                    Toggle("Button Tap Haptics", isOn: $settings.hapticsEnabled)
                        .onChange(of: settings.hapticsEnabled) { enabled in
                            HapticEngine.shared.isEnabled = enabled
                        }
                    Toggle("Game Rumble (CoreHaptics)", isOn: $settings.rumbleEnabled)
                        .onChange(of: settings.rumbleEnabled) { enabled in
                            HapticEngine.shared.rumbleEnabled = enabled
                        }
                    if settings.rumbleEnabled {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text("Rumble Strength")
                                Spacer()
                                Text(String(format: "%.0f%%", settings.rumbleIntensity * 100))
                                    .font(.system(.body, design: .monospaced))
                                    .foregroundColor(.cyan)
                            }
                            Slider(value: $settings.rumbleIntensity, in: 0.2...1.5, step: 0.05)
                                .tint(.cyan)
                                .onChange(of: settings.rumbleIntensity) { val in
                                    HapticEngine.shared.rumbleIntensity = val
                                }
                        }
                        Button {
                            HapticEngine.shared.testRumble()
                        } label: {
                            Label("Test Rumble Vibration", systemImage: "iphone.radiowaves.left.and.right")
                        }
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("Local Stick Deadzone")
                            Spacer()
                            Text(String(format: "%.0f%%", settings.localDeadzone * 100))
                                .font(.system(.body, design: .monospaced))
                        }
                        Slider(value: $settings.localDeadzone, in: 0.0...0.25, step: 0.01)
                            .tint(.cyan)
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("Touchpad Sensitivity")
                            Spacer()
                            Text(String(format: "%.1fx", settings.touchpadSensitivity))
                                .font(.system(.body, design: .monospaced))
                                .foregroundColor(.cyan)
                        }
                        Slider(value: $settings.touchpadSensitivity, in: 0.3...2.5, step: 0.1)
                            .tint(.cyan)
                    }
                }

                Section("PC Audio Stream") {
                    Toggle("Stream PC Audio", isOn: $settings.streamPCAudio)
                    Text(audioStream.status)
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Picker("Jitter Buffer", selection: $settings.audioJitterPreset) {
                        ForEach(AudioJitterPreset.allCases) { preset in
                            Text(preset.title).tag(preset)
                        }
                    }
                    .disabled(!settings.streamPCAudio)
                    Text("Enable audio streaming in the Windows server. Audio uses separate UDP port 5008.")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }

                Section("Diagnostics") {
                    Toggle("JSON Debug Packets (UDP only)", isOn: $settings.jsonDebugEnabled)
                    if let err = transport.lastError {
                        Text("Status: \(err)")
                            .font(.caption)
                            .foregroundColor(.orange)
                    }
                }
            }
            .navigationTitle("Controller Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Apply & Connect") {
                        commitPort()
                        onApplyAndReconnect()
                        dismiss()
                    }
                }
            }
            .onAppear {
                portText = String(settings.udpPort)
                detectedUSB = NetworkInfoHelper.detectedUSBTetherGateway()
                HapticEngine.shared.isEnabled = settings.hapticsEnabled
                HapticEngine.shared.rumbleEnabled = settings.rumbleEnabled
                HapticEngine.shared.rumbleIntensity = settings.rumbleIntensity
            }
        }
        .preferredColorScheme(.dark)
    }

    private func commitPort() {
        if let parsed = UInt16(portText.trimmingCharacters(in: .whitespaces)), parsed > 0 {
            settings.udpPort = parsed
        }
    }
}
