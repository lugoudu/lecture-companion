import Foundation
import AppKit

func require(_ value: @autoclosure () -> Bool, _ message: String = "assertion failed") {
    precondition(value(), message)
}
func unwrap<T>(_ value: T?) throws -> T {
    guard let value else { throw BackendFailure(message: "missing test value") }
    return value
}
@main
struct IntegrationProbe {
    @MainActor static func main() async throws {
        _ = NSApplication.shared
        IntegrationProbe().testSameLineRevision()
        IntegrationProbe().testReportTargetIsolation()
        try IntegrationProbe().testSessionsListingDecoding()
        try IntegrationProbe().testRemoveRecordingFamily()
        try await IntegrationProbe().testDemoSessionIsolationSettingsAndSafeRestart()
        print("PASS: native settings, card ask, archive isolation, graceful restart")
    }

    /// LC-004：报告目标隔离——加载、增量、导航都不得把当前课堂与历史课堂的报告串在一起。
    @MainActor
    func testReportTargetIsolation() {
        let model = AppModel()
        require(model.reportTarget == .live, "默认报告目标是当前课堂")

        // 当前课堂增量写入 live 报告
        model.apply(StateDelta(sessionId: "s1", reset: false, state: BackendState(),
            lines: [], nextLine: 0, hasMore: false, revision: 1,
            report: ReportPayload(markdown: "当前课堂报告", status: "done")))
        require(model.report?.markdown == "当前课堂报告")

        // 历史快捷入口：目标切换且清空旧状态
        model.viewArchivedReport(file: "20261021-193609-987133")
        require(model.reportTarget == .archive("20261021-193609-987133"))
        require(model.report == nil, "进入历史目标必须清空当前课堂报告")

        // live 增量不得覆盖历史目标
        model.apply(StateDelta(sessionId: "s1", reset: false, state: BackendState(),
            lines: [], nextLine: 0, hasMore: false, revision: 2,
            report: ReportPayload(markdown: "新的当前课堂报告", status: "done")))
        require(model.report == nil, "live 增量不得写入历史报告目标")

        // 客户端字段：archived 标记、能力门禁、token 强制重推
        model.report = ReportPayload(markdown: "历史报告", status: "done")
        var payload = model.reportForWeb
        require(payload?.archived == true, "历史目标的 payload 必须带 archived")
        require(payload?.canGenerate == false, "后端未声明能力时历史目标不可生成")
        require((payload?.token ?? 0) > 0, "payload 必须携带递增 token")
        model.backToHistoryList()
        model.openReport()
        require(model.reportTarget == .live, "返回列表再进报告页必须回到当前课堂目标")
        model.report = ReportPayload(markdown: "当前报告", status: "done")
        payload = model.reportForWeb
        require(payload?.archived == false && payload?.canGenerate == true,
                "当前课堂目标可生成且不标 archived")
        print("PASS: native report target isolation (live/archive/增量/能力字段)")
    }
    @MainActor
    func testSameLineRevision() {
        let model = AppModel()
        model.apply(StateDelta(sessionId: "test", reset: true, state: BackendState(),
            lines: [TranscriptLine(id: 1, t: "00:01", text: "初稿")],
            nextLine: 1, hasMore: false, revision: 1))
        model.apply(StateDelta(sessionId: "test", reset: false, state: BackendState(),
            lines: [], updatedLines: [TranscriptLine(id: 1, t: "00:01", text: "校正")],
            nextLine: 1, hasMore: false, revision: 2))
        require(model.lines.count == 1 && model.lines[0].text == "校正")
        require(model.lines[0].t == "00:01")
        model.apply(StateDelta(sessionId: "new", reset: true, state: BackendState(),
            lines: [TranscriptLine(id: 1, t: "00:02", text: "新课堂")],
            nextLine: 1, hasMore: false, revision: 1))
        require(model.lines.count == 1 && model.lines[0].text == "新课堂")
        model.apply(StateDelta(sessionId: "new", reset: false, state: BackendState(),
            lines: [TranscriptLine(id: 3, t: "00:03", text: "第三段")],
            removedLines: [1], notes: [LessonNote(id: "n1", lineId: 3, text: "笔记")],
            nextLine: 3, hasMore: false, revision: 3))
        require(model.lines.map(\.id) == [3])
        require(model.notes.first?.text == "笔记")
        model.apply(StateDelta(sessionId: "new", reset: false, state: BackendState(),
            lines: [], nextLine: 3, hasMore: false, revision: 4,
            report: ReportPayload(markdown: "完整报告", status: "done")))
        require(model.report?.markdown == "完整报告")
        model.apply(StateDelta(sessionId: "new", reset: false, state: BackendState(),
            lines: [], nextLine: 3, hasMore: false, revision: 4))
        require(model.report?.markdown == "完整报告")
        model.apply(StateDelta(sessionId: "next", reset: true, state: BackendState(),
            lines: [], nextLine: 0, hasMore: false, revision: 0))
        require(model.report == nil)
        print("PASS: native report delta, unchanged preservation, session reset")
        print("PASS: native same-ID revision, removals, notes and session reset")
    }

    /// 录音整理域：sessions 响应对旧后端（缺 recordings_bytes/recordings_count/total_bytes）
    /// 与新后端都必须解码成功——Optional 字段缺失时得 nil，绝不能让整个历史列表解码失败。
    /// 多课堂合并域：cards/report 是新字段，旧后端缺失时按默认值（0 / "idle"）解码。
    func testSessionsListingDecoding() throws {
        let legacy = #"{"ok":true,"api_version":1,"sessions":[{"file":"20261021-193609","started_at":"2026-10-21 19:36","lines":3,"reviews":0,"session_id":"abc"}]}"#
        let legacyResponse = try JSONDecoder().decode(SessionsResponse.self, from: Data(legacy.utf8))
        require(legacyResponse.sessions.count == 1)
        require(legacyResponse.sessions[0].recordingsBytes == nil && legacyResponse.sessions[0].recordingsCount == nil,
                "旧后端缺 key 必须解码为 nil")
        require(legacyResponse.totalBytes == nil)
        require(legacyResponse.sessions[0].cards == 0 && legacyResponse.sessions[0].report == "idle",
                "旧后端缺 cards/report 必须落到默认值，不得解码失败")
        let fresh = #"{"ok":true,"api_version":1,"sessions":[{"file":"20261021-193609","started_at":"2026-10-21 19:36","lines":3,"reviews":0,"cards":38,"report":"done","session_id":"abc","recordings_count":2,"recordings_bytes":40038444}],"total_bytes":40038444}"#
        let freshResponse = try JSONDecoder().decode(SessionsResponse.self, from: Data(fresh.utf8))
        require(freshResponse.sessions[0].recordingsBytes == 40038444)
        require(freshResponse.sessions[0].recordingsCount == 2)
        require(freshResponse.sessions[0].cards == 38)
        require(freshResponse.sessions[0].report == "done")
        require(freshResponse.totalBytes == 40038444)
        require(DiskUsageFormat.text(40038444).contains("MB"), "字节要格式化成文件占用文案")
        print("PASS: sessions listing decoding (legacy & fresh payloads)")
    }

    /// 录音整理域：removeRecordingFamily 只删 lecture-<ts>* 家族，逐文件存在性检查，
    /// 不动其它课、转写稿，非法 ts 一律不删。
    func testRemoveRecordingFamily() throws {
        let tmp = FileManager.default.temporaryDirectory
            .appending(path: "lc-probe-\(UUID().uuidString)")
        let recordings = tmp.appending(path: "recordings")
        try FileManager.default.createDirectory(at: recordings, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let ts = "20261021-193609-987133"
        for name in ["lecture-\(ts)-part001.wav", "lecture-\(ts)-part002.wav",
                     "transcript-\(ts).md",
                     "lecture-20261020-150532-055240-part001.wav"] {
            try Data([0x00]).write(to: recordings.appending(path: name))
        }
        let removed = AppModel.removeRecordingFamily(ts: ts, dataDir: tmp)
        require(removed == 2, "应只删除该课的两段 wav")
        let left = try FileManager.default.contentsOfDirectory(atPath: recordings.path).sorted()
        require(left == ["lecture-20261020-150532-055240-part001.wav", "transcript-\(ts).md"],
                "转写稿与其它课必须保留")
        require(AppModel.removeRecordingFamily(ts: "../sessions/x", dataDir: tmp) == 0,
                "非法 ts 不得删除任何文件")
        require(AppModel.removeRecordingFamily(ts: "", dataDir: tmp) == 0)
        require(AppModel.removeRecordingFamily(ts: ts, dataDir: nil) == 0)
        print("PASS: removeRecordingFamily scoped deletion")
    }

    @MainActor
    func waitUntil(_ condition: () -> Bool, seconds: Double = 15) async throws {
        let deadline = Date().addingTimeInterval(seconds)
        while !condition() {
            if Date() > deadline { throw BackendFailure(message: "test condition timed out") }
            try await Task.sleep(for: .milliseconds(100))
        }
    }

    @MainActor
    func testDemoSessionIsolationSettingsAndSafeRestart() async throws {
        guard ProcessInfo.processInfo.environment["LC_MODE"] == "demo",
              ProcessInfo.processInfo.environment["LC_ROOT"] != nil else {
            throw BackendFailure(message: "Run with LC_MODE=demo and LC_ROOT pointing to the project")
        }
        let model = AppModel()
        model.launch()
        try await waitUntil { model.phase == .ready }
        let client = try unwrap(model.apiClient)
        do {
            let settings = SettingsStore()
            await settings.load(client)
            settings.setSaveMedia(false)
            try await waitUntil { !settings.savingMedia }
            require(!settings.saveMedia)
            let saved = try await client.settings()
            require(!saved.saveMedia)
            settings.setSaveMedia(true) // demo rejects recording; UI must not pretend success
            try await waitUntil { !settings.savingMedia }
            require(!settings.saveMedia)
            if case .failed = settings.testState {} else { preconditionFailure("save rejection must be visible") }

            model.startLesson()
            try await waitUntil { model.lines.count >= 3 && !model.busy }
            let card = try unwrap(model.cards.first(where: { $0.lineId != nil }))
            model.handle(intent: "ask", lineId: nil, cardId: card.id)
            try await waitUntil { model.tutorTarget != nil && !model.busy }
            require(model.tutorTarget?.lineId == card.lineId)
            model.tutorTarget = nil
            let editData = try JSONSerialization.data(withJSONObject: ["name":"editLine", "lineId":1, "text":"手动校正后的课堂原文"])
            let editError = await model.handleEdit(editData)
            require(editError == nil)
            try await waitUntil { model.lines.first?.text == "手动校正后的课堂原文" }
            require(model.lines.first?.locked == true)
            _ = try await client.pause()
            try await waitUntil { model.state.paused }
            let noteData = try JSONSerialization.data(withJSONObject: ["name":"addNote", "lineId":1, "text":"理解补充"])
            let noteError = await model.handleEdit(noteData)
            require(noteError == nil)
            try await waitUntil { model.notes.count == 1 }
            let mergeData = try JSONSerialization.data(withJSONObject: ["name":"mergeLines", "lineIds":[1,2]])
            let mergeError = await model.handleEdit(mergeData)
            require(mergeError == nil)
            try await waitUntil { model.lines.map(\.id) == [1,3] }
            print("PASS: native edit, note and merge API round trips")
            model.finishLesson()
            try await waitUntil { model.lessonFinished && !model.busy }
            model.loadSessions()
            try await waitUntil { !model.sessions.isEmpty && !model.loadingSessions }
            let row = try unwrap(model.sessions.first)
            let navigationSession = model.sessionID
            let navigationLines = model.lines
            // 未缓存的请求挂起时返回主页；晚到结果不得抢回 history。
            model.openArchive(row)
            require(model.loadingArchive)
            model.closeArchive()
            try await Task.sleep(for: .milliseconds(500))
            require(model.section == .live && !model.isArchive && !model.loadingArchive)
            require(model.showsReading && model.archiveFile == nil)

            model.openArchive(row)
            try await waitUntil { model.isArchive }
            require(model.section == .history && model.showsReading)
            for target in [AppModel.Section.review, .report, .live] {
                model.openArchive(row)
                require(model.isArchive && model.showsReading)
                model.section = target // 与侧边栏 selection 完全相同的路径
                switch target {
                case .review, .live:
                    require(!model.isArchive && model.archiveFile == nil)
                    require(model.reportTarget == .live)
                    require(model.showsReading == (target == .live))
                case .report:
                    require(model.isArchive && !model.showsReading)
                    require(model.reportTarget == .archive(row.file))
                    model.openReport()
                    try await waitUntil { model.report != nil }
                    require(model.reportForWeb?.archived == true)
                    model.handleReportIntent("leaveReport", nil)
                    require(model.section == .history && model.isArchive && model.showsReading)
                case .history: preconditionFailure("unexpected target")
                }
                model.closeArchive() // 非 live 工具栏与历史详情共用 home 动作
                require(model.section == .live && !model.isArchive && model.showsReading)
            }
            // 原始叠加路径及来回跳转；每次只允许目标板块可见。
            model.openArchive(row)
            model.section = .review
            model.section = .history
            require(!model.isArchive && !model.showsReading)
            model.openReport()
            require(model.reportTarget == .live && !model.showsReading)
            model.closeArchive()
            model.closeArchive() // 重复 home 也不得改变课堂
            require(model.sessionID == navigationSession)
            require(model.lines.map(\.text) == navigationLines.map(\.text))
            require(model.lessonFinished, "导航不得启动或重建后端课堂")
            print("PASS: navigation invariant (archive → review/report/live, overlay regression, home, stale load)")
            model.openArchive(row)
            require(model.isArchive && model.showsReading)
            require(model.displayNotes.first?.text == "理解补充")
            let count = model.reviews.count
            model.mark(lineId: 2)
            model.handle(intent: "ask", lineId: nil, cardId: card.id)
            try await Task.sleep(for: .milliseconds(300))
            require(model.reviews.count == count)
            require(model.tutorTarget == nil)
            model.jump(to: 1)
            require(model.isArchive)

            let oldSession = model.sessionID
            model.closeArchive()
            model.startNewLesson()
            try await waitUntil { model.phase == .ready && model.sessionID != oldSession }
            require(model.lines.isEmpty)
            require(model.lastError == nil)
            let nextClient = try unwrap(model.apiClient)
            _ = try await nextClient.shutdown(summarize: false)
            try await waitUntil { model.phase == .ended }
        } catch {
            _ = try? await model.apiClient?.shutdown(summarize: false)
            throw error
        }
    }
}
