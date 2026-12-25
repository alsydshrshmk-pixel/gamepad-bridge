import CoreBluetooth
import Foundation

/// CoreBluetooth GATT Peripheral transport for streaming throttled 32-byte binary packets
/// to the Windows `bleak` client.
final class BLETransport: NSObject, GamepadTransport {
    let mode: TransportMode = .bluetooth

    var onStateChange: ((TransportConnectionState) -> Void)?
    var onRTTUpdate: ((Double) -> Void)?
    var onRumbleUpdate: ((UInt8, UInt8) -> Void)?
    var onSystemStatus: ((UInt8, Bool, Bool) -> Void)?

    private let queue = DispatchQueue(label: "com.gamepadbridge.ble", qos: .userInteractive)
    private let serviceUUID = CBUUID(string: GamepadProtocolConstants.bleServiceUUID)
    private let inputCharUUID = CBUUID(string: GamepadProtocolConstants.bleInputCharUUID)
    private let pingCharUUID = CBUUID(string: GamepadProtocolConstants.blePingCharUUID)

    private var peripheralManager: CBPeripheralManager?
    private var inputCharacteristic: CBMutableCharacteristic?
    private var pingCharacteristic: CBMutableCharacteristic?
    private var subscribedCentrals: [CBCentral] = []

    private let minIntervalNs: UInt64
    private var lastSentNs: UInt64 = 0
    private var pendingData: Data?
    private var isStopped = false

    init(maxSendHz: Double = 60.0) {
        let clampedHz = max(15.0, min(90.0, maxSendHz))
        self.minIntervalNs = UInt64((1_000_000_000.0 / clampedHz).rounded())
        super.init()
    }

    func connect() {
        isStopped = false
        onStateChange?(.connecting)
        peripheralManager = CBPeripheralManager(
            delegate: self,
            queue: queue,
            options: [CBPeripheralManagerOptionShowPowerAlertKey: true]
        )
    }

    func disconnect(sendNeutral: Bool) {
        if sendNeutral, !isStopped {
            let reset = GamepadPacket.neutral(sequence: 0, transport: .bluetooth, packetType: .reset)
            send(reset, useJSON: false, urgent: true)
        }
        isStopped = true
        pendingData = nil
        subscribedCentrals.removeAll()
        peripheralManager?.stopAdvertising()
        peripheralManager?.removeAllServices()
        peripheralManager?.delegate = nil
        peripheralManager = nil
    }

    func send(_ packet: GamepadPacket, useJSON: Bool, urgent: Bool) {
        guard !isStopped,
              let pm = peripheralManager,
              let inputChar = inputCharacteristic,
              !subscribedCentrals.isEmpty else { return }

        let nowNs = DispatchTime.now().uptimeNanoseconds
        if !urgent && nowNs - lastSentNs < minIntervalNs {
            pendingData = packet.encodeBinary()
            return
        }

        let payload = packet.encodeBinary()
        let ok = pm.updateValue(payload, for: inputChar, onSubscribedCentrals: nil)
        if ok {
            lastSentNs = nowNs
            pendingData = nil
        } else {
            pendingData = payload
        }
    }

    private func setupServiceAndAdvertise(on pm: CBPeripheralManager) {
        let inputChar = CBMutableCharacteristic(
            type: inputCharUUID,
            properties: [.notify, .read, .writeWithoutResponse],
            value: nil,
            permissions: [.readable, .writeable]
        )
        let pingChar = CBMutableCharacteristic(
            type: pingCharUUID,
            properties: [.read, .notify, .write],
            value: nil,
            permissions: [.readable, .writeable]
        )
        let service = CBMutableService(type: serviceUUID, primary: true)
        service.characteristics = [inputChar, pingChar]

        self.inputCharacteristic = inputChar
        self.pingCharacteristic = pingChar
        pm.removeAllServices()
        pm.add(service)
    }
}

extension BLETransport: CBPeripheralManagerDelegate {
    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        guard !isStopped else { return }
        switch peripheral.state {
        case .poweredOn:
            setupServiceAndAdvertise(on: peripheral)
        case .poweredOff:
            onStateChange?(.error("Bluetooth is turned off"))
        case .unauthorized:
            onStateChange?(.error("Bluetooth permission denied"))
        case .unsupported:
            onStateChange?(.error("BLE not supported on device"))
        default:
            onStateChange?(.connecting)
        }
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didAdd service: CBService, error: Error?) {
        guard !isStopped else { return }
        if let error = error {
            onStateChange?(.error(error.localizedDescription))
            return
        }
        peripheral.startAdvertising([
            CBAdvertisementDataServiceUUIDsKey: [serviceUUID],
            CBAdvertisementDataLocalNameKey: "GamepadController",
        ])
    }

    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: Error?) {
        guard !isStopped else { return }
        if let error = error {
            onStateChange?(.error(error.localizedDescription))
        } else if subscribedCentrals.isEmpty {
            onStateChange?(.advertising)
        }
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didSubscribeTo characteristic: CBCharacteristic) {
        guard !isStopped else { return }
        if !subscribedCentrals.contains(where: { $0.identifier == central.identifier }) {
            subscribedCentrals.append(central)
        }
        onStateChange?(.connected)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didUnsubscribeFrom characteristic: CBCharacteristic) {
        guard !isStopped else { return }
        subscribedCentrals.removeAll(where: { $0.identifier == central.identifier })
        onStateChange?(subscribedCentrals.isEmpty ? .advertising : .connected)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveRead request: CBATTRequest) {
        if request.characteristic.uuid == inputCharUUID || request.characteristic.uuid == pingCharUUID {
            request.value = GamepadPacket.neutral(sequence: 0, transport: .bluetooth, packetType: .pong).encodeBinary()
            peripheral.respond(to: request, withResult: .success)
        } else {
            peripheral.respond(to: request, withResult: .attributeNotFound)
        }
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        for req in requests {
            if let value = req.value,
               let decoded = GamepadPacket.decodeAny(value),
               decoded.packetType == .rumble {
                onRumbleUpdate?(decoded.leftTrigger, decoded.rightTrigger)
            }
            peripheral.respond(to: req, withResult: .success)
        }
    }

    func peripheralManagerIsReady(toUpdateSubscribers peripheral: CBPeripheralManager) {
        guard !isStopped,
              let inputChar = inputCharacteristic,
              let data = pendingData else { return }
        if peripheral.updateValue(data, for: inputChar, onSubscribedCentrals: nil) {
            lastSentNs = DispatchTime.now().uptimeNanoseconds
            pendingData = nil
        }
    }
}
