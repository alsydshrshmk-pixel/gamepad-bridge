import AVFAudio
import Combine
import Darwin
import Foundation

final class AudioStreamService: ObservableObject {
    static let defaultPort: UInt16 = 5008

    @Published private(set) var status = "Off"

    private let stateLock = NSLock()
    private let receiveQueue = DispatchQueue(
        label: "com.gamepadbridge.audio.receive",
        qos: .userInitiated
    )
    private let audioQueue = DispatchQueue(label: "com.gamepadbridge.audio.playback", qos: .userInitiated)

    private var socketFD: Int32 = -1
    private var generation: UInt64 = 0
    private var host: String?

    private var audioGeneration: UInt64 = 0
    private var jitterPreset: AudioJitterPreset = .balanced
    private var packets: [UInt32: Data] = [:]
    private var expectedSequence: UInt32?
    private var bufferTimer: DispatchSourceTimer?
    private var engine: AVAudioEngine?
    private var player: AVAudioPlayerNode?
    private var audioFormat: AVAudioFormat?
    private var audioSessionActive = false
    private var playbackStarted = false

    func start(host: String, preset: AudioJitterPreset) {
        let trimmedHost = host.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedHost.isEmpty else {
            setStatus("Enter the PC IP address to stream audio.")
            return
        }
        var addressCheck = in_addr()
        guard inet_pton(AF_INET, trimmedHost, &addressCheck) == 1 else {
            setStatus("Invalid PC IP address: \(trimmedHost)")
            return
        }

        stateLock.lock()
        if socketFD >= 0, self.host == trimmedHost {
            let currentGeneration = generation
            stateLock.unlock()
            audioQueue.async {
                self.resetPlayback(generation: currentGeneration, preset: preset)
            }
            return
        }
        stopSocketLocked()

        let fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard fd >= 0 else {
            stateLock.unlock()
            audioQueue.async { self.stopPlayback() }
            setStatus("Audio socket error: \(String(cString: strerror(errno)))")
            return
        }

        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
        var timeout = timeval(tv_sec: 0, tv_usec: 200_000)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))

        var local = sockaddr_in()
        local.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        local.sin_family = sa_family_t(AF_INET)
        local.sin_port = Self.defaultPort.bigEndian
        local.sin_addr = in_addr(s_addr: in_addr_t(0))
        let bindResult = withUnsafePointer(to: &local) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindResult == 0 else {
            let message = String(cString: strerror(errno))
            close(fd)
            stateLock.unlock()
            audioQueue.async { self.stopPlayback() }
            setStatus("Could not listen for audio on UDP \(Self.defaultPort): \(message)")
            return
        }

        generation &+= 1
        let currentGeneration = generation
        socketFD = fd
        self.host = trimmedHost
        let didSendStart = sendControl(Data("GPA1ON".utf8), fd: fd, host: trimmedHost)
        stateLock.unlock()

        audioQueue.async {
            self.resetPlayback(generation: currentGeneration, preset: preset)
        }
        receiveQueue.async { [weak self] in
            self?.receiveLoop(fd: fd, generation: currentGeneration)
        }
        if didSendStart {
            setStatus("Waiting for PC audio on UDP \(Self.defaultPort)…")
        }

        DispatchQueue.main.asyncAfter(deadline: .now() + 3.0) { [weak self] in
            guard let self = self, self.status.hasPrefix("Waiting for PC audio") else { return }
            self.setStatus("No PC audio reply; enable audio streaming in the PC server.")
        }
    }

    func stop() {
        stateLock.lock()
        let wasRunning = socketFD >= 0
        stopSocketLocked()
        stateLock.unlock()
        guard wasRunning else { return }

        audioQueue.async {
            self.stopPlayback()
        }
        setStatus("Off")
    }

    private func stopSocketLocked() {
        guard socketFD >= 0 else { return }
        if let host = host {
            sendControl(Data("GPA1OFF".utf8), fd: socketFD, host: host)
        }
        generation &+= 1
        shutdown(socketFD, Int32(SHUT_RDWR))
        close(socketFD)
        socketFD = -1
        host = nil
    }

    @discardableResult
    private func sendControl(_ data: Data, fd: Int32, host: String) -> Bool {
        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = Self.defaultPort.bigEndian
        guard inet_pton(AF_INET, host, &address.sin_addr) == 1 else {
            setStatus("Invalid PC IP address: \(host)")
            return false
        }

        return data.withUnsafeBytes { bytes in
            guard let baseAddress = bytes.baseAddress else { return false }
            let sent = withUnsafePointer(to: &address) { pointer in
                pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    sendto(
                        fd,
                        baseAddress,
                        bytes.count,
                        0,
                        $0,
                        socklen_t(MemoryLayout<sockaddr_in>.size)
                    )
                }
            }
            if sent != bytes.count {
                let message = String(cString: strerror(errno))
                setStatus("Audio control send failed: \(message)")
                return false
            }
            return true
        }
    }

    private func receiveLoop(fd: Int32, generation: UInt64) {
        var buffer = [UInt8](repeating: 0, count: 2048)
        while isCurrent(fd: fd, generation: generation) {
            var source = sockaddr_in()
            var sourceLength = socklen_t(MemoryLayout<sockaddr_in>.size)
            let count = withUnsafeMutablePointer(to: &source) { sourcePointer in
                sourcePointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { sourceAddress in
                    buffer.withUnsafeMutableBytes { bytes in
                        recvfrom(
                            fd,
                            bytes.baseAddress,
                            bytes.count,
                            0,
                            sourceAddress,
                            &sourceLength
                        )
                    }
                }
            }
            guard count > 0 else {
                if !isCurrent(fd: fd, generation: generation) { break }
                if errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR {
                    setStatus("Audio receive error: \(String(cString: strerror(errno)))")
                    break
                }
                continue
            }

            let data = Data(buffer.prefix(count))
            if data == Data("GPA1OK".utf8) {
                setStatus("Receiving PC audio")
            } else if data.starts(with: Data("GPA1ER".utf8)) {
                let message = String(decoding: data.dropFirst(6), as: UTF8.self)
                setStatus("PC audio capture failed: \(message)")
            } else if data.count > 8, data.prefix(4) == Data("GPA1".utf8) {
                let sequence = (UInt32(data[4]) << 24)
                    | (UInt32(data[5]) << 16)
                    | (UInt32(data[6]) << 8)
                    | UInt32(data[7])
                let pcm = Data(data.dropFirst(8))
                audioQueue.async {
                    self.enqueue(pcm, sequence: sequence, generation: generation)
                }
            }
        }
    }

    private func isCurrent(fd: Int32, generation: UInt64) -> Bool {
        stateLock.lock()
        defer { stateLock.unlock() }
        return socketFD == fd && self.generation == generation
    }

    private func resetPlayback(generation: UInt64, preset: AudioJitterPreset) {
        stopPlayback()
        audioGeneration = generation
        jitterPreset = preset
    }

    private func enqueue(_ pcm: Data, sequence: UInt32, generation: UInt64) {
        guard generation == audioGeneration, pcm.count == 240 * MemoryLayout<Int16>.size else {
            return
        }
        if let expected = expectedSequence,
           Int32(bitPattern: sequence &- expected) < 0 {
            return
        }
        packets[sequence] = pcm
        guard !playbackStarted, packets.count >= jitterPreset.packetCount else { return }
        expectedSequence = packets.keys.min { Int32(bitPattern: $0 &- $1) < 0 }
        do {
            try startPlayback()
            playbackStarted = true
            for _ in 0..<jitterPreset.packetCount {
                scheduleNextPacket()
            }
            player?.play()
            let timer = DispatchSource.makeTimerSource(queue: audioQueue)
            timer.schedule(
                deadline: .now() + .milliseconds(10),
                repeating: .milliseconds(10),
                leeway: .milliseconds(2)
            )
            timer.setEventHandler { [weak self] in self?.scheduleNextPacket() }
            bufferTimer = timer
            timer.resume()
        } catch {
            setStatus("Audio playback failed: \(error.localizedDescription)")
            stopPlayback()
        }
    }

    private func startPlayback() throws {
        guard let format = AVAudioFormat(
            commonFormat: .pcmFormatInt16,
            sampleRate: 24_000,
            channels: 1,
            interleaved: false
        ) else {
            throw AudioStreamError.invalidAudioFormat
        }
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playback, mode: .default, options: [.mixWithOthers])
        try session.setActive(true)
        audioSessionActive = true

        let engine = AVAudioEngine()
        let player = AVAudioPlayerNode()
        engine.attach(player)
        engine.connect(player, to: engine.mainMixerNode, format: format)
        self.audioFormat = format
        self.player = player
        self.engine = engine
        try engine.start()
    }

    private func scheduleNextPacket() {
        guard playbackStarted, let player = player, let format = audioFormat else { return }
        guard let expected = expectedSequence else { return }
        let payload: Data
        if let pcm = packets.removeValue(forKey: expected) {
            payload = pcm
            expectedSequence = expected &+ 1
        } else if !packets.isEmpty {
            payload = Data(repeating: 0, count: 240 * MemoryLayout<Int16>.size)
            expectedSequence = expected &+ 1
        } else {
            return
        }
        guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 240),
              let channel = buffer.int16ChannelData?[0] else {
            return
        }
        buffer.frameLength = 240
        for index in 0..<240 {
            let low = UInt16(payload[index * 2])
            let high = UInt16(payload[index * 2 + 1]) << 8
            channel[index] = Int16(bitPattern: low | high)
        }
        player.scheduleBuffer(buffer)
    }

    private func stopPlayback() {
        let hadAudioSession = audioSessionActive
        bufferTimer?.cancel()
        bufferTimer = nil
        player?.stop()
        engine?.stop()
        player = nil
        engine = nil
        audioFormat = nil
        packets.removeAll(keepingCapacity: false)
        expectedSequence = nil
        playbackStarted = false
        if hadAudioSession {
            do {
                try AVAudioSession.sharedInstance().setActive(
                    false,
                    options: .notifyOthersOnDeactivation
                )
                audioSessionActive = false
            } catch {
                NSLog("Audio session deactivation failed: %@", error.localizedDescription)
            }
        }
    }

    private func setStatus(_ value: String) {
        DispatchQueue.main.async {
            self.status = value
        }
    }
}

private enum AudioStreamError: LocalizedError {
    case invalidAudioFormat

    var errorDescription: String? {
        "The device does not support the required 24 kHz mono PCM format."
    }
}
