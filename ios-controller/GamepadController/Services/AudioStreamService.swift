import AVFAudio
import Combine
import Darwin
import Foundation

final class AudioStreamService: ObservableObject {
    static let defaultPort: UInt16 = 5008
    private static let sampleRate = 48_000.0
    private static let channelCount: AVAudioChannelCount = 2
    fileprivate static let packetFrames = 240
    fileprivate static let packetBytes = packetFrames * Int(channelCount) * MemoryLayout<Int16>.size
    private static let packetIntervalMilliseconds = 5

    @Published private(set) var status = "Off"

    private let stateLock = NSLock()
    private let receiveQueue = DispatchQueue(
        label: "com.gamepadbridge.audio.receive",
        qos: .userInitiated
    )
    private let audioQueue = DispatchQueue(
        label: "com.gamepadbridge.audio.playback",
        qos: .userInitiated
    )

    private var socketFD: Int32 = -1
    private var generation: UInt64 = 0
    private var host: String?

    private var audioGeneration: UInt64 = 0
    private var jitterPreset: AudioJitterPreset = .balanced
    private var packets: [UInt32: Data] = [:]
    private var expectedSequence: UInt32?
    private var missingSequenceSince: UInt64?
    private var bufferTimer: DispatchSourceTimer?
    private var engine: AVAudioEngine?
    private var sourceNode: AVAudioSourceNode?
    private var ringBuffer: StereoAudioRingBuffer?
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
            } else if data.count == Self.packetBytes + 8,
                      data.prefix(4) == Data("GPA1".utf8) {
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
        guard generation == audioGeneration, pcm.count == Self.packetBytes else {
            return
        }
        if let expected = expectedSequence {
            let distance = Int32(bitPattern: sequence &- expected)
            guard distance >= 0 else {
                return
            }
            if distance > Int32(max(jitterPreset.packetCount * 4, 64)) {
                let now = DispatchTime.now().uptimeNanoseconds
                guard packets.isEmpty,
                      let missingSince = missingSequenceSince,
                      now - missingSince >= jitterWindowNanoseconds else {
                    return
                }
                expectedSequence = sequence
                missingSequenceSince = nil
            }
        }
        guard packets[sequence] != nil || packets.count < 256 else { return }
        packets[sequence] = pcm

        if playbackStarted {
            drainContiguousPackets()
            return
        }

        guard packets.count >= jitterPreset.packetCount,
              let startSequence = contiguousStartSequence() else {
            return
        }
        packets = packets.filter { Int32(bitPattern: $0.key &- startSequence) >= 0 }
        expectedSequence = startSequence
        let maxBufferedFrames = max(jitterPreset.packetCount * 3, 24) * Self.packetFrames
        ringBuffer = StereoAudioRingBuffer(
            capacity: Int(Self.sampleRate),
            maxBufferedFrames: maxBufferedFrames
        )
        drainContiguousPackets()

        do {
            try startPlayback()
            playbackStarted = true
            let timer = DispatchSource.makeTimerSource(queue: audioQueue)
            timer.schedule(
                deadline: .now() + .milliseconds(10),
                repeating: .milliseconds(10),
                leeway: .milliseconds(2)
            )
            timer.setEventHandler { [weak self] in self?.checkMissingPacketTimeout() }
            bufferTimer = timer
            timer.resume()
        } catch {
            setStatus("Audio playback failed: \(error.localizedDescription)")
            stopPlayback()
        }
    }

    private var jitterWindowNanoseconds: UInt64 {
        UInt64(jitterPreset.packetCount * Self.packetIntervalMilliseconds) * 1_000_000
    }

    private func contiguousStartSequence() -> UInt32? {
        let sequences = packets.keys.sorted {
            Int32(bitPattern: $0 &- $1) < 0
        }
        for candidate in sequences {
            let isContiguous = (0..<jitterPreset.packetCount).allSatisfy { offset in
                packets[candidate &+ UInt32(offset)] != nil
            }
            if isContiguous {
                return candidate
            }
        }
        return nil
    }

    private func startPlayback() throws {
        guard let ring = ringBuffer else {
            throw AudioStreamError.invalidAudioFormat
        }
        guard let format = AVAudioFormat(
            commonFormat: .pcmFormatFloat32,
            sampleRate: Self.sampleRate,
            channels: Self.channelCount,
            interleaved: false
        ) else {
            throw AudioStreamError.invalidAudioFormat
        }
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playback, mode: .default, options: [.mixWithOthers])
        try? session.setPreferredSampleRate(Self.sampleRate)
        try session.setActive(true)
        audioSessionActive = true

        let engine = AVAudioEngine()
        let source = AVAudioSourceNode(format: format) { _, _, frameCount, audioBufferList in
            let buffers = UnsafeMutableAudioBufferListPointer(audioBufferList)
            guard buffers.count == 2,
                  let left = buffers[0].mData?.assumingMemoryBound(to: Float.self),
                  let right = buffers[1].mData?.assumingMemoryBound(to: Float.self) else {
                return kAudio_ParamError
            }
            ring.render(left: left, right: right, frameCount: Int(frameCount))
            return noErr
        }
        engine.attach(source)
        engine.connect(source, to: engine.mainMixerNode, format: format)
        sourceNode = source
        self.engine = engine
        try engine.start()
    }

    private func drainContiguousPackets() {
        guard let ring = ringBuffer, var expected = expectedSequence else { return }
        var drainedAny = false
        while let pcm = packets.removeValue(forKey: expected) {
            ring.write(pcm: pcm)
            expected = expected &+ 1
            drainedAny = true
        }
        expectedSequence = expected
        if drainedAny {
            missingSequenceSince = nil
        } else if !packets.isEmpty, missingSequenceSince == nil {
            missingSequenceSince = DispatchTime.now().uptimeNanoseconds
        }
    }

    private func checkMissingPacketTimeout() {
        guard playbackStarted,
              let expected = expectedSequence,
              !packets.isEmpty else {
            missingSequenceSince = nil
            return
        }
        let now = DispatchTime.now().uptimeNanoseconds
        guard let missingSince = missingSequenceSince else {
            missingSequenceSince = now
            return
        }
        guard now - missingSince >= jitterWindowNanoseconds,
              let nextSequence = packets.keys.min(by: {
                  Int32(bitPattern: $0 &- expected) < Int32(bitPattern: $1 &- expected)
              }) else {
            return
        }
        expectedSequence = nextSequence
        missingSequenceSince = nil
        drainContiguousPackets()
    }

    private func stopPlayback() {
        let hadAudioSession = audioSessionActive
        bufferTimer?.cancel()
        bufferTimer = nil
        engine?.stop()
        sourceNode = nil
        ringBuffer = nil
        engine = nil
        packets.removeAll(keepingCapacity: false)
        expectedSequence = nil
        missingSequenceSince = nil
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
        "The device does not support the required 48 kHz stereo PCM format."
    }
}

private final class StereoAudioRingBuffer {
    private let lock = NSLock()
    private let fadeFrames = 48
    private let maxBufferedFrames: Int
    private var left: [Float]
    private var right: [Float]
    private var readIndex = 0
    private var writeIndex = 0
    private var frameCount = 0
    private var lastLeft: Float = 0
    private var lastRight: Float = 0
    private var fadeOutRemaining = 0
    private var fadeInRemaining = 0

    init(capacity: Int, maxBufferedFrames: Int) {
        let frameCapacity = max(capacity, 1)
        self.maxBufferedFrames = min(max(maxBufferedFrames, 1), frameCapacity)
        left = Array(repeating: 0, count: frameCapacity)
        right = Array(repeating: 0, count: frameCapacity)
    }

    func write(pcm: Data) {
        guard pcm.count == AudioStreamService.packetBytes else { return }
        pcm.withUnsafeBytes { rawBuffer in
            guard let bytes = rawBuffer.bindMemory(to: UInt8.self).baseAddress else { return }
            lock.lock()
            defer { lock.unlock() }
            for frame in 0..<AudioStreamService.packetFrames {
                let offset = frame * 4
                let leftBits = UInt16(bytes[offset]) | (UInt16(bytes[offset + 1]) << 8)
                let rightBits = UInt16(bytes[offset + 2]) | (UInt16(bytes[offset + 3]) << 8)
                let leftSample = Float(Int16(bitPattern: leftBits)) / 32768
                let rightSample = Float(Int16(bitPattern: rightBits)) / 32768
                append(left: leftSample, right: rightSample)
            }
        }
    }

    func render(
        left leftOutput: UnsafeMutablePointer<Float>,
        right rightOutput: UnsafeMutablePointer<Float>,
        frameCount frames: Int
    ) {
        lock.lock()
        defer { lock.unlock() }
        for frame in 0..<frames {
            if frameCount > 0 {
                let leftSample = left[readIndex]
                let rightSample = right[readIndex]
                readIndex = (readIndex + 1) % left.count
                frameCount -= 1
                lastLeft = leftSample
                lastRight = rightSample
                fadeOutRemaining = fadeFrames
                leftOutput[frame] = leftSample
                rightOutput[frame] = rightSample
            } else if fadeOutRemaining > 0 {
                let gain = Float(fadeOutRemaining) / Float(fadeFrames)
                leftOutput[frame] = lastLeft * gain
                rightOutput[frame] = lastRight * gain
                fadeOutRemaining -= 1
                fadeInRemaining = fadeFrames
            } else {
                leftOutput[frame] = 0
                rightOutput[frame] = 0
                fadeInRemaining = fadeFrames
            }
        }
    }

    private func append(left leftSample: Float, right rightSample: Float) {
        var outputLeft = leftSample
        var outputRight = rightSample
        if fadeInRemaining > 0 {
            let gain = 1 - Float(fadeInRemaining) / Float(fadeFrames)
            outputLeft *= gain
            outputRight *= gain
            fadeInRemaining -= 1
        }
        if frameCount >= maxBufferedFrames {
            readIndex = (readIndex + 1) % left.count
            frameCount -= 1
        }
        left[writeIndex] = outputLeft
        right[writeIndex] = outputRight
        writeIndex = (writeIndex + 1) % left.count
        frameCount += 1
    }
}