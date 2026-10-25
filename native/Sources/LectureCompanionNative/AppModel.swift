import Foundation
import Observation
import AppKit
import WebKit

/// 原生端唯一的状态存储：拥有后端进程、轮询任务和合并后的课堂状态。
@MainActor
@Observable
final class AppModel {

    enum Phase: Equatable {
        case idle
        case launching
        case ready
        case stopping
        case ended
        case failed(String)

        var label: String {
            switch self {
            case .idle: "未启动"
            case .launching: "正在准备课堂…"
            case .ready: "已准备好"
            case .stopping: "正在保存并退出…"
            case .ended: "课堂已关闭"
            case .failed(let m): m
            }
        }
    }

    // MARK: 对外状态

    private(set) var phase: Phase = .idle
    private(set) var state = BackendState()
    private(set) var lines: [TranscriptLine] = []
    private(set) var notes: [LessonNote] = []
    private(set) var cards: [ConceptCard] = []
    private(set) var reviews: [ReviewItem] = []

    private(set) var baseURL: URL?
    private(set) var dataDir: URL?
    private(set) var sessionID: String = ""
    private(set) var backendLog: [String] = []
    private(set) var lastError: String?
    private(set) var noteFile: String?
    private(set) var busy = false

    // MARK: 导航与历史

    enum Section: String, CaseIterable, Identifiable {
        case live, report, review, history
        var id: String { rawValue }
        var title: String {
            switch self {
            case .live: "听课"
            case .report: "课后报告"
            case .review: "待复习"
            case .history: "历史课堂"
            }
        }
        var symbol: String {
            switch self {
            case .live: "waveform"
            case .report: "doc.richtext"
            case .review: "checklist"
            case .history: "clock.arrow.circlepath"
            }
        }
    }

    /// 所有入口（包括 SwiftUI selection Binding）都在模型内收敛导航状态。
    /// history/report 可保留历史上下文；live/review 必须使用当前课堂。
    var section: Section = .live {
        didSet {
            archiveRequestSeq += 1
            loadingArchive = false
            if section == .live || section == .review { clearArchiveContext() }
            if section == .report { reportTarget = reportTargetForNav() }
        }
    }
    private var archiveRequestSeq = 0

    /// 常驻 WKWebView 的唯一可见性/交互判定，不逐页堆叠排除条件。
    var showsReading: Bool {
        (section == .live && !isArchive) || (section == .history && isArchive)
    }

    private func clearArchiveContext() {
        if archiveFile != nil || reportTarget != .live {
            report = nil
            reportTarget = .live
            reportRequestSeq += 1
            reportToken += 1
        }
        archive = nil
        archiveFile = nil
    }
    private(set) var sessions: [SessionRow] = []
    /// 全部在档课堂录音的字节合计；旧后端不返回时为 nil。
    private(set) var sessionsTotalBytes: Int?
    private(set) var loadingSessions = false
    private(set) var archive: SessionDetail?
    private(set) var archiveFile: String?
    private(set) var loadingArchive = false
    private var archiveCache: [String: SessionDetail] = [:]
    var tutorTarget: ReviewItem?
    /// 报告当前状态；探针与视图均直接读写，写入方负责先对齐 reportTarget。
    var report: ReportPayload?
    private(set) var generatingReport = false
    private var reportToken = 0
    /// 后端支持给历史课堂生成报告
    private(set) var reportArchiveSupported = false

    /// 报告页当前服务的目标：当前课堂或某个历史课堂文件。
    /// 加载、生成、增量写入都以它为准，避免把历史报告发到当前课堂（或反之）。
    enum ReportTarget: Equatable {
        case live
        case archive(String)

        var file: String? {
            if case .archive(let name) = self { return name }
            return nil
        }

        var isArchive: Bool {
            if case .archive = self { return true }
            return false
        }
    }

    private(set) var reportTarget: ReportTarget = .live
    /// 每次加载/生成递增；回调只允许持有最新序号的一方写入，杜绝 A→B→A 串写。
    private var reportRequestSeq = 0

    /// 当前目标是否具备生成能力（当前课堂总是可以）。
    var canGenerateCurrentReport: Bool {
        switch reportTarget {
        case .live: true
        case .archive: reportArchiveSupported
        }
    }
    var fontScale: Double = 1
    var followToken = 0
    var scrollTarget: Int?

    /// 从历史课堂"接着上"时，把上一节原文以只读前缀展示
    private(set) var carryOver: [TranscriptLine] = []

    // MARK: 内部

    private var backend: BackendProcess?
    private var client: BackendClient?

    /// 设置窗等 UI 只读取，不直接发请求以外的事。
    var apiClient: BackendClient? { client }
    private var pollTask: Task<Void, Never>?
    private var nextLine = 0
    private var revision = -1
    private var lineIDs = Set<Int>()
    private var stoppingForQuit = false
    private var restarting = false
    private var safeToExit = false
    private var generation = UUID()
    private var refreshing = false

    /// 阅读页引用（仅用于自检脚本注入点击；正常路径不需要）
    weak var webView: WKWebView?

    // MARK: 启动

    func launch() {
        guard backend == nil else { return }

        // 只用于核验：直接挂到已经跑着的后端，不再自己拉起进程
        if let attach = ProcessInfo.processInfo.environment["LC_BACKEND_URL"],
           let url = URL(string: attach) {
            baseURL = url
            client = BackendClient(baseURL: url)
            // attach 模式没有 .ready 事件，能力字段在此补拉，保证核验行为与真实流程一致。
            Task { @MainActor in
                if let settings = try? await client?.settings() {
                    reportArchiveSupported = settings.reportArchive
                }
            }
            if let file = ProcessInfo.processInfo.environment["LC_ARCHIVE"], !file.isEmpty {
                viewArchivedReport(file: file)
            }
            if let name = ProcessInfo.processInfo.environment["LC_SECTION"],
               let target = Section(rawValue: name) {
                section = target
            }
            phase = .ready
            startPolling()
            return
        }

        phase = .launching
        do {
            let root = try Self.resolveProjectRoot()
            let python = root.appending(path: ".venv/bin/python")
            let script = root.appending(path: "native_backend.py")
            guard FileManager.default.isExecutableFile(atPath: python.path) else {
                phase = .failed("找不到 Python 虚拟环境：\(python.path)")
                return
            }
            guard FileManager.default.fileExists(atPath: script.path) else {
                phase = .failed("找不到 native_backend.py：\(script.path)")
                return
            }

            // 默认走真实后端（读 config.json / 真实模型）；自检时才显式 LC_MODE=demo
            let env = ProcessInfo.processInfo.environment
            let demo = env["LC_MODE"] == "demo" || env["LC_SMOKE"] == "1" || env["LC_SNAPSHOT"] != nil
            let instance = UUID()
            generation = instance
            safeToExit = false
            let process = BackendProcess(pythonPath: python, scriptPath: script,
                                         workingDirectory: root, demo: demo) { [weak self] output in
                Task { @MainActor in
                    guard let self, self.generation == instance else { return }
                    self.handle(output)
                }
            }
            backend = process
            try process.launch()
            print("[native] launched backend pid=\(process.pid) root=\(root.path)")
            append(log: "启动后端 pid=\(process.pid)")
        } catch {
            phase = .failed(error.localizedDescription)
        }
    }

    private var logBudget = 6

    private func handle(_ output: BackendOutput) {
        switch output {
        case .ready(let event):
            guard let url = URL(string: event.baseUrl) else {
                phase = .failed("后端返回了无效地址：\(event.baseUrl)")
                return
            }
            baseURL = url
            dataDir = URL(filePath: event.dataDir)
            client = BackendClient(baseURL: url)
            sessionID = event.sessionId
            Task { @MainActor in
                if let settings = try? await client?.settings() {
                    reportArchiveSupported = settings.reportArchive
                }
            }
            nextLine = 0
            revision = -1
            lineIDs.removeAll()
            lines.removeAll(); cards.removeAll(); reviews.removeAll(); notes.removeAll()
            phase = .ready
            print("[native] ready \(event.baseUrl) session=\(event.sessionId)")
            append(log: "ready \(event.baseUrl) demo=\(event.demo) v\(event.backendVersion)")
            startPolling()

            // 开发自检：LC_AUTOSTART=1 时自动开始课堂，免去手工点击。
            if ProcessInfo.processInfo.environment["LC_AUTOSTART"] == "1" {
                Task { @MainActor in
                    try? await Task.sleep(for: .milliseconds(600))
                    self.startLesson()
                }
            }

        case .stopped(let event):
            append(log: "stopped safe_to_exit=\(event.safeToExit)")
            pollTask?.cancel(); pollTask = nil
            safeToExit = event.safeToExit
            if event.safeToExit { phase = .ended }

        case .failed(let message):
            print("[native] backend failed: \(message)")
            phase = .failed(message)
            lastError = "课堂服务暂时不可用：" + message
            append(log: "后端错误：\(message)")

        case .exited(let code, let signal):
            pollTask?.cancel(); pollTask = nil
            if phase != .ended { phase = .failed("后端进程退出（code \(code)\(signal != 0 ? ", signal" : "")）") }
            if case .failed(let message) = phase { lastError = message }
            append(log: "后端进程已退出 code=\(code)")
            if stoppingForQuit {
                let allowed = safeToExit && code == 0
                stoppingForQuit = false
                if !allowed { lastError = "后端异常退出，请检查课堂记录是否完整。" }
                NSApp.reply(toApplicationShouldTerminate: allowed)
            }
            completeRestartIfNeeded(exitCode: code)

        case .log(let line):
            if logBudget > 0 { logBudget -= 1; print("[native] stderr: \(line.prefix(140))") }
            append(log: line)

        case .raw(let line):
            print("[native] unparsed stdout: \(line.prefix(160))")
            append(log: "stdout: \(line)")
        }
    }

    private func append(log line: String) {
        backendLog.append(line)
        if backendLog.count > 400 { backendLog.removeFirst(backendLog.count - 400) }
    }

    // MARK: 轮询与合并

    private func startPolling() {
        pollTask?.cancel()
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.refreshOnce()
                let interval: Duration = self.state.status == "running" ? .milliseconds(800)
                    : self.state.status == "idle" ? .milliseconds(1500) : .milliseconds(1200)
                try? await Task.sleep(for: interval)
            }
        }
    }

    private func refreshOnce() async {
        guard let client, !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        let instance = generation
        do {
            var more = true
            while more, !Task.isCancelled {
                let delta = try await client.state(sessionId: sessionID.isEmpty ? nil : sessionID,
                                                   afterLine: nextLine,
                                                   revision: revision)
                guard instance == generation, !Task.isCancelled else { return }
                apply(delta)
                more = delta.hasMore
            }
        } catch {
            // 后端可能正在退出；不打断 UI，只记录。
            if case .ready = phase {
                append(log: "状态刷新失败：" + error.localizedDescription)
            }
        }
    }

    func apply(_ delta: StateDelta) {
        if delta.reset || delta.sessionId != sessionID {
            sessionID = delta.sessionId
            if !isArchive { report = nil }
            lines.removeAll(); cards.removeAll(); reviews.removeAll(); notes.removeAll()
            lineIDs.removeAll()
            nextLine = 0
            revision = -1
        }
        let removed = Set(delta.removedLines ?? [])
        lines.removeAll { removed.contains($0.id) }
        lineIDs.subtract(removed)
        if let notes = delta.notes { self.notes = notes }
        for line in delta.lines where !lineIDs.contains(line.id) {
            lineIDs.insert(line.id)
            lines.append(line)
        }
        for update in delta.updatedLines ?? [] {
            if let index = lines.firstIndex(where: { $0.id == update.id }) { lines[index] = update }
        }
        lines.sort { $0.id < $1.id }
        if let cards = delta.cards { self.cards = cards }
        if let reviews = delta.reviews { self.reviews = reviews }
        // 报告页若在展示历史课堂，当前课堂的增量不得覆盖它。
        if !isArchive, reportTarget == .live, let report = delta.report { self.report = report }
        nextLine = delta.nextLine
        revision = delta.revision
        state = delta.state
        if !delta.state.noteFile.isEmpty { noteFile = delta.state.noteFile }
    }

    /// 旧后端退出后按需拉起新后端；退出码为 0 即视为已安全保存。
    private func completeRestartIfNeeded(exitCode: Int32) {
        guard restarting else { return }
        restarting = false
        guard exitCode == 0 else {
            lastError = "旧课堂异常退出，已取消新课堂。"
            return
        }
        backend = nil; client = nil; baseURL = nil
        archive = nil; archiveFile = nil; tutorTarget = nil
        report = nil; reportTarget = .live; reportRequestSeq += 1
        scrollTarget = nil
        safeToExit = false
        phase = .idle
        launch()
    }

    // MARK: 命令

    func startLesson() {
        run { client in
            let response = try await client.start()
            _ = response
        }
    }

    func togglePause() {
        run { [state] client in
            if state.paused { _ = try await client.resume() } else { _ = try await client.pause() }
        }
    }

    func finishLesson() {
        run { client in
            let job = try await client.finish()
            let result = try await Self.awaitJob(job.jobId, client: client)
            if let text = result.result?.stringValue, !text.isEmpty {
                self.noteFile = text
            }
        }
    }

    private func run(_ work: @escaping @MainActor (BackendClient) async throws -> Void) {
        guard let client, !busy else { return }
        busy = true
        Task { [weak self] in
            guard let self else { return }
            do {
                try await work(client)
                self.lastError = nil
            } catch {
                self.lastError = error.localizedDescription
            }
            self.busy = false
            await self.refreshOnce()
        }
    }

    // MARK: 退出

    /// 返回 false 表示需要等待后端收尾（异步回复 NSApp）。
    func prepareForQuit() -> Bool {
        guard autoShutdownOnQuit else { return true }
        guard let backend, backend.isRunning else { return true }
        stoppingForQuit = true
        restarting = false
        beginShutdown()
        return false
    }

    private func beginShutdown() {
        guard phase != .stopping else { return }
        guard let client else {
            lastError = "后端尚未就绪，请稍后重试。"
            restarting = false
            if stoppingForQuit {
                stoppingForQuit = false
                NSApp.reply(toApplicationShouldTerminate: false)
            }
            return
        }
        phase = .stopping
        let instance = generation
        Task {
            do {
                print("[native] shutdown request")
                let job = try await client.shutdown()
                _ = try await Self.awaitJob(job.jobId, client: client)
                print("[native] shutdown job done")
                // Only the stopped event followed by process exit releases the app.
            } catch {
                print("[native] shutdown failed: \(error.localizedDescription) running=\(backend?.isRunning ?? false)")
                // The HTTP listener closes just before the stopped/exit events arrive.
                try? await Task.sleep(for: .seconds(1))
                if backend?.isRunning != true {
                    completeRestartIfNeeded(exitCode: 0)
                    return
                }
                guard generation == instance, !safeToExit else { return }
                lastError = "保存退出失败：" + error.localizedDescription + "。请重试退出。"
                phase = .failed(lastError!)
                restarting = false
                if stoppingForQuit {
                    stoppingForQuit = false
                    NSApp.reply(toApplicationShouldTerminate: false)
                }
            }
        }
    }

    func dismissError() { lastError = nil }

    /// 测试时可关掉自动收尾，让后端留在原地观察。
    var autoShutdownOnQuit = true

    // MARK: 当前展示的数据（历史课堂优先）

    var displayNotes: [LessonNote] { archive?.notes ?? (isArchive ? [] : notes) }
    var displayRecordings: [LessonRecording] { archive?.recordings ?? [] }
    var displayLines: [TranscriptLine] { archive?.lines ?? lines }
    var displayCards: [ConceptCard] { archive?.cards ?? cards }
    var activeReviews: [ReviewItem] { archive?.reviews ?? reviews }
    var displayKey: String { archive.map { "archive-\($0.sessionId)" } ?? "live-\(sessionID)" }
    var isArchive: Bool { archive != nil }

    func openArchive(_ row: SessionRow) {
        section = .history
        clearArchiveContext()
        let requestSeq = archiveRequestSeq
        // 已读过的课堂直接出，二次打开无等待
        if let cached = archiveCache[row.file] {
            archive = cached
            archiveFile = row.file
            section = .history
            return
        }
        guard let client else { return }
        loadingArchive = true
        Task { @MainActor in
            defer { if requestSeq == archiveRequestSeq { loadingArchive = false } }
            do {
                let detail = try await client.session(file: row.file)
                guard requestSeq == archiveRequestSeq else { return }
                archiveCache[row.file] = detail
                archive = detail
                archiveFile = row.file
                section = .history
            } catch {
                guard requestSeq == archiveRequestSeq else { return }
                lastError = error.localizedDescription
            }
        }
    }

    /// 一节课结束（/finish）后，同一后端进程不能再 /start（返回 409 lesson_finished）。
    /// 新课堂 = 结束旧进程 + 拉起新进程，端口会重新分配。
    /// 从历史课堂接着上：保留上一节原文作为只读前缀，另起一节课继续录音。
    func continueFromArchive() {
        guard !busy, phase == .ready, let archive else { return }
        carryOver = archive.lines
        closeArchive()
        relaunch()
    }

    var lessonFinished: Bool { state.status == "stopped" }

    func startNewLesson() {
        carryOver = []
        archive = nil
        archiveFile = nil
        section = .live
        report = nil; reportTarget = .live; reportRequestSeq += 1
        scrollTarget = nil

        // Graceful shutdown drains accepted report jobs before the next lesson.
        relaunch()
    }

    /// 从历史详情返回列表：只关闭当前查看，不切换分区。
    func backToHistoryList() {
        clearArchiveContext()
        section = .history
    }

    /// 回到听课主页只切换展示，不启动、结束或重建后端课堂。
    func closeArchive() {
        section = .live
    }

    // MARK: 历史课堂的名称与删除
    // 名称存在课堂 JSON 之外的旁挂文件里，不修改后端落盘的课堂记录。

    private(set) var sessionTitles: [String: String] = [:]

    private var metaURL: URL? { dataDir?.appending(path: ".session_meta.json") }

    private func loadTitles() {
        guard let url = metaURL, let data = try? Data(contentsOf: url),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: String]
        else { sessionTitles = [:]; return }
        sessionTitles = object
    }

    private func saveTitles() {
        guard let url = metaURL else { return }
        guard let data = try? JSONSerialization.data(withJSONObject: sessionTitles,
                                                     options: [.prettyPrinted, .sortedKeys]) else { return }
        try? data.write(to: url, options: .atomic)
    }

    func displayName(for row: SessionRow) -> String {
        sessionTitles[row.file] ?? row.startedAt
    }

    func renameSession(_ row: SessionRow, to newTitle: String) {
        let trimmed = newTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { sessionTitles.removeValue(forKey: row.file) }
        else { sessionTitles[row.file] = trimmed }
        saveTitles()
    }

    /// 删除一节历史课堂。默认只删课堂记录 JSON（与既有行为一致）；
    /// media 为 true 时追加删除 recordings/ 下 lecture-<ts>* 录音家族。
    func deleteSession(_ row: SessionRow, media: Bool = false) {
        guard let dir = dataDir?.appending(path: "sessions") else { return }
        // 二次确认后彻底删除，不进废纸篓
        try? FileManager.default.removeItem(at: dir.appending(path: row.file + ".json"))
        if media {
            Self.removeRecordingFamily(ts: row.file, dataDir: dataDir)
        }
        archiveCache.removeValue(forKey: row.file)
        sessionTitles.removeValue(forKey: row.file)
        saveTitles()
        if archiveFile == row.file { backToHistoryList() }
        sessions.removeAll { $0.file == row.file }
        loadSessions()
    }

    /// 删除 recordings/ 下 lecture-<ts>* 开头的录音文件（含分段）。
    /// ts 只允许数字与连字符（与后端 sessions 文件名规则一致），逐文件存在性检查；
    /// 返回删除的文件数。静态方法便于探针用临时目录验证。
    @discardableResult
    nonisolated static func removeRecordingFamily(ts: String, dataDir: URL?) -> Int {
        let allowed = CharacterSet(charactersIn: "0123456789-")
        guard !ts.isEmpty, ts.unicodeScalars.allSatisfy({ allowed.contains($0) }),
              let dir = dataDir?.appending(path: "recordings") else { return 0 }
        let manager = FileManager.default
        guard let names = try? manager.contentsOfDirectory(atPath: dir.path) else { return 0 }
        let prefix = "lecture-" + ts
        var removed = 0
        for name in names where name.hasPrefix(prefix) {
            let target = dir.appending(path: name)
            if manager.fileExists(atPath: target.path) {
                try? manager.removeItem(at: target)
                removed += 1
            }
        }
        return removed
    }

    func loadSessions() {
        guard let client, !loadingSessions else { return }
        loadingSessions = true
        Task { @MainActor in
            defer { loadingSessions = false }
            do {
                let listing = try await client.sessions()
                sessions = listing.rows
                sessionsTotalBytes = listing.totalBytes
                loadTitles()
            }
            catch { lastError = error.localizedDescription }
        }
    }

    /// 把多节历史课堂合并为一节全新课堂：后端生成新会话文件、源课堂不动。
    /// 成功后刷新列表并直接打开新会话的归档阅读。
    func mergeSessions(_ files: [String]) {
        guard let client, !busy else { return }
        busy = true
        Task { @MainActor in
            defer { busy = false }
            do {
                let merged = try await client.mergeSessions(files)
                let listing = try await client.sessions()
                sessions = listing.rows
                sessionsTotalBytes = listing.totalBytes
                loadTitles()
                if let row = sessions.first(where: { $0.file == merged.file }) {
                    archiveCache.removeValue(forKey: merged.file)
                    openArchive(row)
                } else {
                    lastError = "合并已完成，但在历史列表中找不到新课堂。"
                }
            } catch {
                lastError = error.localizedDescription
            }
        }
    }

    func setReviewDone(_ item: ReviewItem, done: Bool) {
        guard !isArchive, let client else { return }
        Task { @MainActor in
            do {
                _ = try await client.reviewUpdate(id: item.id, done: done)
                await self.refreshOnce()
                if let target = tutorTarget, target.id == item.id {
                    tutorTarget = reviews.first { $0.id == item.id } ?? tutorTarget
                }
            } catch { lastError = error.localizedDescription }
        }
    }

    func startTutor(_ item: ReviewItem) { if !isArchive { tutorTarget = item } }

    func jump(to lineId: Int) {
        section = isArchive ? .history : .live
        scrollTarget = lineId
    }

    func ask(_ question: String) {
        guard !isArchive, let client, let target = tutorTarget, !question.isEmpty else { return }
        Task { @MainActor in
            do {
                let job = try await client.ask(reviewId: target.id, question: question)
                _ = try await Self.awaitJob(job.jobId, client: client)
                await self.refreshOnce()
                tutorTarget = reviews.first { $0.id == target.id } ?? tutorTarget
            } catch { lastError = error.localizedDescription }
        }
    }

    func exportReport() {
        guard let report, !report.markdown.isEmpty else { return }
        let panel = NSSavePanel()
        let stamp = (archive?.startedAt ?? state.startedAt).prefix(10)
        panel.nameFieldStringValue = "课堂报告-\(stamp).md"
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            do { try report.markdown.write(to: url, atomically: true, encoding: .utf8) }
            catch { lastError = "报告导出失败：" + error.localizedDescription }
        }
    }

    func exportNotes() {
        guard let client else { return }
        Task { @MainActor in
            do {
                let markdown = try await client.notesMarkdown(file: archiveFile)
                let panel = NSSavePanel()
                panel.nameFieldStringValue = "课堂笔记.md"
                panel.canCreateDirectories = true
                if panel.runModal() == .OK, let url = panel.url {
                    try markdown.write(to: url, atomically: true, encoding: .utf8)
                }
            } catch { lastError = error.localizedDescription }
        }
    }

    // MARK: 课后报告

    /// 报告页地址；与阅读页同源。
    var reportURL: URL? {
        guard let baseURL else { return nil }
        return URL(string: baseURL.absoluteString + "/reading/report.html")
    }

    /// 要推给网页的报告状态；生成中优先显示 running。
    /// archived/canGenerate/token 是给网页的客户端字段：能力判断、按钮显隐与强制重推都依赖它们。
    var reportForWeb: ReportPayload? {
        var p = report ?? ReportPayload()
        p.archived = reportTarget.isArchive
        p.canGenerate = canGenerateCurrentReport
        if generatingReport { p.status = "running" }
        p.token = reportToken
        return p
    }

    /// 报告目标跟随导航上下文：正在看历史课堂就报告那节课，否则报告当前课堂。
    private func reportTargetForNav() -> ReportTarget {
        if let file = archiveFile { return .archive(file) }
        return .live
    }

    /// 直接查看某节历史课堂的报告（不加载整节课正文）。
    func viewArchivedReport(file: String) {
        clearArchiveContext()
        archiveFile = file
        reportTarget = .archive(file)
        section = .report
        loadReport()
    }

    /// 从听课/历史页跳到课后报告。
    func openReport() {
        section = .report
        loadReport()
    }

    func loadReport() {
        let target = reportTargetForNav()
        reportTarget = target
        reportRequestSeq += 1
        // 清空即状态变化：token 递增保证桥接层把重置推给网页，不留 running 残影。
        reportToken += 1
        report = nil
        guard let client else {
            // 没有后端也要清掉陈旧状态，避免角标与白屏残留旧报告。
            return
        }
        let seq = reportRequestSeq
        print("[report] load start target=\(target) seq=\(seq)")
        Task { @MainActor in
            do {
                let loaded = try await client.report(file: target.file)
                guard seq == reportRequestSeq, reportTarget == target else { return }
                reportToken += 1
                report = loaded
                print("[report] loaded target=\(target) status=\(loaded?.status ?? "nil") chars=\(loaded?.markdown.count ?? 0)")
            } catch {
                guard seq == reportRequestSeq, reportTarget == target else { return }
                let text = error.localizedDescription
                // 旧后端没有 /report 接口时对当前课堂返回 404：显示未生成即可；
                // 历史目标 404 是课堂记录不存在，必须如实报错，不能降级成 idle。
                if text.contains("404"), case .live = target {
                    report = ReportPayload(status: "idle")
                } else if text.contains("404") {
                    report = ReportPayload(status: "error", error: "课堂记录不存在。")
                } else {
                    report = ReportPayload(status: "error", error: text)
                }
                print("[report] load failed target=\(target): \(text)")
            }
        }
    }

    func generateReport() {
        guard let client, !generatingReport else { return }
        let target = reportTargetForNav()
        guard target.isArchive ? reportArchiveSupported : true else {
            lastError = "当前后端不支持为历史课堂生成报告，请先更新后端。"
            return
        }
        reportTarget = target
        reportRequestSeq += 1
        let seq = reportRequestSeq
        generatingReport = true
        Task { @MainActor in
            defer { generatingReport = false }
            do {
                let job = try await client.generateReport(file: target.file)
                _ = try await Self.awaitJob(job.jobId, client: client)
                let loaded = try await client.report(file: target.file)
                guard seq == reportRequestSeq, reportTarget == target else { return }
                reportToken += 1
                report = loaded
            } catch {
                guard seq == reportRequestSeq, reportTarget == target else { return }
                var failed = report ?? ReportPayload()
                failed.status = "error"
                failed.error = error.localizedDescription
                reportToken += 1
                report = failed
            }
        }
    }

    func handleReportIntent(_ name: String, _ value: String?) {
        switch name {
        case "generateReport": generateReport()
        case "leaveReport": section = isArchive ? .history : .live
        case "jumpToTime":
            if let t = value, let line = displayLines.first(where: { $0.t == t }) {
                scrollTarget = line.id
                section = isArchive ? .history : .live
            }
        default: append(log: "报告页意图未处理：\(name)")
        }
    }

    /// 阅读页地址（后端就绪后才有）
    var readingURL: URL? {
        guard let baseURL else { return nil }
        return URL(string: baseURL.absoluteString + "/reading/")
    }

    /// 网页发来的意图：目前只接「标记疑问」，其余记录日志待后续阶段。
    func handleEdit(_ data: Data) async -> String? {
        guard !isArchive, !lessonFinished, let client else { return "课堂已结束，历史记录仅供查看。" }
        do {
            guard let payload = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let name = payload["name"] as? String else { return "操作无效" }
            let routes = ["editLine": "line/update", "mergeLines": "line/merge", "undoLine": "line/undo",
                          "addNote": "note", "updateNote": "note/update", "deleteNote": "note/delete"]
            guard let path = routes[name] else { return "操作无效" }
            var body: [String: Any] = ["session_id": sessionID]
            for (source, target) in [("lineId", "line_id"), ("lineIds", "line_ids"), ("text", "text"), ("id", "id")] {
                if let value = payload[source] { body[target] = value }
            }
            let encoded = try JSONSerialization.data(withJSONObject: body)
            try await client.edit(path: path, data: encoded)
            await refreshOnce()
            return nil
        } catch { return error.localizedDescription }
    }

    func handle(intent name: String, lineId: Int?, cardId: Int?) {
        guard !isArchive else { return }
        switch name {
        case "ask":
            guard let card = cards.first(where: { $0.id == cardId }), let lineId = card.lineId else { return }
            run { client in
                let response = try await client.review(lineId: lineId)
                self.tutorTarget = response.review
            }
        case "mark":
            mark(lineId: lineId)
        default:
            append(log: "网页意图未处理：\(name)")
        }
    }

    func mark(lineId: Int?) {
        guard !isArchive else { return }
        run { client in
            _ = try await client.review(lineId: lineId)
        }
    }

    /// 供阅读页/正文使用的正在识别文本。
    var partial: String { state.partial }

    /// 手动重连：结束当前后端进程并重新拉起（会换端口）。
    func relaunch() {
        print("[native] relaunch busy=\(busy) restarting=\(restarting) running=\(backend?.isRunning ?? false)")
        guard !busy, !restarting, !stoppingForQuit else { return }
        if backend?.isRunning == true {
            restarting = true
            beginShutdown()
        } else {
            backend = nil; client = nil; baseURL = nil
            launch()
        }
    }

    // MARK: 工具

    static func awaitJob(_ id: String, client: BackendClient) async throws -> JobStatus {
        let deadline = Date().addingTimeInterval(600)
        while Date() < deadline {
            try await Task.sleep(for: .milliseconds(700))
            let job = try await client.job(id: id)
            if job.status == "done" { return job }
            if job.status == "error" { throw BackendFailure(message: job.error ?? "任务失败") }
        }
        throw BackendFailure(message: "任务超时")
    }

    static func resolveProjectRoot() throws -> URL {
        if let env = ProcessInfo.processInfo.environment["LC_ROOT"], !env.isEmpty {
            return URL(filePath: env)
        }
        // 安装到 ~/Applications 后，向上探测找不到项目；构建时把路径写进 Info.plist。
        if let baked = Bundle.main.object(forInfoDictionaryKey: "LCProjectRoot") as? String,
           FileManager.default.fileExists(atPath: URL(filePath: baked).appending(path: "native_backend.py").path) {
            return URL(filePath: baked)
        }
        var url = Bundle.main.bundleURL
        for _ in 0..<6 {
            if FileManager.default.fileExists(atPath: url.appending(path: "native_backend.py").path) {
                return url
            }
            url.deleteLastPathComponent()
        }
        throw BackendFailure(message: "找不到项目根目录（native_backend.py）")
    }
}
