import SwiftUI

struct SettingsSheetView: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var transport: TransportManager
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
                        HStack {
                            Text("PC IP Address")
                            Spacer()
                            TextField("192.168.1.100", text: $settings.wifiHostIP)
                                .keyboardType(.decimalPad)
                                .multilineTextAlignment(.trailing)
                                .foregroundColor(.cyan)
                                .disabled(settings.useBroadcastDiscovery)
                        }
                        HStack {
                            Text("UDP Port")
                            Spacer()
                            TextField("5005", text: $portText)
                                .keyboardType(.numberPad)
                                .multilineTextAlignment(.trailing)
                                .foregroundColor(.cyan)
                        }
                        Toggle("Broadcast UDP (255.255.255.255)", isOn: $settings.useBroadcastDiscovery)

                        HStack {
                            Button {
                                transport.startMDNSDiscovery()
                            } label: {
                                Label(
                                    transport.isScanningMDNS ? "Scanning LAN…" : "Discover via Bonjour / mDNS",
                                    systemImage: "bonjour"
                                )
                            }
                            if transport.isScanningMDNS {
                                Spacer()
                                ProgressView()
                            }
                        }

                        if !transport.discoveredHosts.isEmpty {
                            ForEach(transport.discoveredHosts, id: \.self) { host in
                                Button("Found: \(host)") {
                                    settings.wifiHostIP = host
                                    settings.useBroadcastDiscovery = false
                                }
                            }
                        }
                    }
                } else if settings.transportMode == .usbWired {
                    Section("USB Wired (Tethering / Bridge)") {
                        HStack {
                            Text("Detected iPhone USB IP")
                            Spacer()
                            Text(detectedUSB ?? "Not active")
                                .font(.system(.caption, design: .monospaced))
                                .foregroundColor(detectedUSB == nil ? .secondary : .green)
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
                        Text("Tip: Enable Personal Hotspot over USB and run pc-server/usb_bridge_helper.py on Windows to confirm the PC's 172.20.10.x IP (or bridge TCP->UDP via iproxy).")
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
                        Text("iOS acts as a BLE GATT Peripheral and advertises as 'GamepadController'. Run GamepadServer.exe --transport ble on Windows 10/11. Note: iOS stops BLE advertising when backgrounded.")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                }

                Section("Controls & Feedback") {
                    Toggle("PlayStation Labels (× ○ □ △)", isOn: $settings.usePlayStationLabels)
                    Toggle("Haptic Feedback", isOn: $settings.hapticsEnabled)
                        .onChange(of: settings.hapticsEnabled) { enabled in
                            HapticEngine.shared.isEnabled = enabled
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
                }

                Section("Diagnostics") {
                    Toggle("JSON Debug Packets (UDP only)", isOn: $settings.jsonDebugEnabled)
                    if let err = transport.lastError {
                        Text("Last error: \(err)")
                            .font(.caption)
                            .foregroundColor(.red)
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
                    Button("Apply & Reconnect") {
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
