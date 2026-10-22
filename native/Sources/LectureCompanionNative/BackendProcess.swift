import Foundation

/// 后端子进程的一次性输出事件。
enum BackendOutput: Sendable {
    case ready(ReadyEvent)
    case stopped(StoppedEvent)
    case failed(String)
    case exited(code: Int32, signal: Int32)
    case log(String)          // stderr 原文
    case raw(String)          // 无法识别的 stdout 行
}

/// 负责拉起 `native_backend.py`，并把 stdout 的逐行 JSON / stderr 的日志
/// 转成事件。所有可变状态只在 `ioQueue` 上读写。
final class BackendProcess: @unchecked Sendable {
    private let ioQueue = DispatchQueue(label: "lecture-companion.backend.io")
    private let process = Process()
    private let outPipe = Pipe()
    private let errPipe = Pipe()
    private var outBuffer = Data()
    private var errBuffer = Data()
    private var finished = false
    private var stdoutClosed = false
    private var exitStatus: (Int32, Int32)?

    private let handler: @Sendable (BackendOutput) -> Void

    private(set) var pythonPath: URL
    private(set) var scriptPath: URL
    private(set) var workingDirectory: URL

    init(pythonPath: URL, scriptPath: URL, workingDirectory: URL,
         demo: Bool = true,
         handler: @escaping @Sendable (BackendOutput) -> Void) {
        self.pythonPath = pythonPath
        self.scriptPath = scriptPath
        self.workingDirectory = workingDirectory
        self.handler = handler

        process.executableURL = pythonPath
        var args = ["-u", scriptPath.path, "--port", "0"]
        if demo { args.append("--demo") }
        args += ["--parent-pid", String(ProcessInfo.processInfo.processIdentifier)]
        process.arguments = args
        process.currentDirectoryURL = workingDirectory
        process.standardOutput = outPipe
        process.standardError = errPipe
        process.standardInput = FileHandle.nullDevice

        process.terminationHandler = { [weak self] proc in
            guard let self else { return }
            self.ioQueue.async {
                guard !self.finished else { return }
                self.exitStatus = (proc.terminationStatus, proc.terminationReason == .uncaughtSignal ? 1 : 0)
                self.reportExitIfDrained()
            }
        }
    }

    private func reportExitIfDrained() {
        guard stdoutClosed, let (code, signal) = exitStatus, !finished else { return }
        finished = true
        if !outBuffer.isEmpty, let tail = String(data: outBuffer, encoding: .utf8) {
            decode(line: tail)
            outBuffer.removeAll()
        }
        handler(.exited(code: code, signal: signal))
    }

    var isRunning: Bool { process.isRunning }
    var pid: Int32 { process.processIdentifier }

    func launch() throws {
        try process.run()
        startReading()
    }

    /// 兜底终止（正常退出应先走 POST /shutdown）。
    func terminate() {
        ioQueue.async {
            guard self.process.isRunning else { return }
            self.process.terminate()
        }
    }

    // MARK: - 读取管道

    private func startReading() {
        outPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            guard let self else { return }
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                self.ioQueue.async {
                    self.stdoutClosed = true
                    self.reportExitIfDrained()
                }
                return
            }
            self.ioQueue.async { self.consume(data, isErr: false) }
        }
        errPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            guard let self else { return }
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                return
            }
            self.ioQueue.async { self.consume(data, isErr: true) }
        }
    }

    /// 按行切分；半行留在缓冲里等下一次。必须在 ioQueue 上调用。
    private func consume(_ data: Data, isErr: Bool) {
        if isErr {
            errBuffer.append(data)
            while let idx = errBuffer.firstIndex(of: 0x0A) {
                let line = errBuffer[..<idx]
                errBuffer.removeSubrange(...idx)
                if let text = String(data: line, encoding: .utf8), !text.isEmpty {
                    handler(.log(text))
                }
            }
            // stderr 可能长期没有换行，避免无限增长
            if errBuffer.count > 64 * 1024 { errBuffer.removeAll(keepingCapacity: true) }
            return
        }

        outBuffer.append(data)
        while let idx = outBuffer.firstIndex(of: 0x0A) {
            let lineData = outBuffer[..<idx]
            outBuffer.removeSubrange(...idx)
            guard let text = String(data: lineData, encoding: .utf8) else { continue }
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { continue }
            decode(line: trimmed)
        }
    }

    private func decode(line: String) {
        guard let data = line.data(using: .utf8) else { return }
        let decoder = JSONDecoder()
        guard let envelope = try? decoder.decode(BackendEvent.self, from: data) else {
            handler(.raw(line))
            return
        }
        switch envelope.event {
        case "ready":
            if let event = try? decoder.decode(ReadyEvent.self, from: data) {
                handler(.ready(event))
            } else {
                handler(.raw(line))
            }
        case "stopped":
            if let event = try? decoder.decode(StoppedEvent.self, from: data) {
                handler(.stopped(event))
            }
        case "startup_error", "error":
            handler(.failed(envelope.message ?? line))
        default:
            handler(.raw(line))
        }
    }
}
