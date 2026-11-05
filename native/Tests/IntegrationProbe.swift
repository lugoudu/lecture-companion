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
        try IntegrationProbe().testReportProgressDecoding()
        try IntegrationProbe().testSessionsListingDecoding()
        try IntegrationProbe().testRemoveRecordingFamily()
        try IntegrationProbe().testRecordingFamilyURLs()
        try IntegrationProbe().testDeleteSessionFilesFailure()
        try await IntegrationProbe().testDemoSessionIsolationSettingsAndSafeRestart()
        print("PASS: native settings, card ask, archive isolation, graceful restart")
    }

    /// LC-004：报告目标隔离——加载、增量、导航都不得把当前课堂与历史课堂的报告串在一起。
    /// LC-007：归档正文异步补齐期间，jumpToTime 必须被守卫拦下，不得拿当前课堂转写冒充。
    @MainActor
    func testReportTargetIsolation() {
        let model = AppModel()
        require(model.reportTarget == .live, "默认报告目标是当前课堂")

        // 当前课堂增量写入 live 报告（带一行原文，供 jumpToTime 守卫断言使用）
        model.apply(StateDelta(sessionId: "s1", reset: false, state: BackendState(),
            lines: [TranscriptLine(id: 1, t: "00:01", text: "当前课堂原文")],
            nextLine: 1, hasMore: false, revision: 1,
            report: ReportPayload(markdown: "当前课堂报告", status: "done")))
        require(model.report?.markdown == "当前课堂报告")
        require(model.lines.count == 1)

        // 历史快捷入口：目标切换且清空旧状态
        model.viewArchivedReport(file: "20261021-193609-987133")
        require(model.reportTarget == .archive("20261021-193609-987133"))
        require(model.report == nil, "进入历史目标必须清空当前课堂报告")
        // 归档正文未加载（本测试无 client，archive 保持 nil）：
        // jumpToTime 必须被忽略，绝不能在“当前课堂”的转写里找目标并跳走。
        model.handleReportIntent("jumpToTime", "00:01")
        require(model.scrollTarget == nil, "归档未加载时 jumpToTime 必须被忽略")
        require(model.section == .report, "归档未加载时不得跳去阅读页")

        // live 增量不得覆盖历史目标
        model.apply(StateDelta(sessionId: "s1", reset: false, state: BackendState(),
            lines: [], nextLine: 0, hasMore: false, revision: 2,
            report: ReportPayload(markdown: "新的当前课堂报告", status: "done")))
        require(model.report == nil, "live 增量不得写入历史报告目标")

        // 客户端字段：archived 标记、能力门禁、token 强制重推、分段进度
        model.report = ReportPayload(markdown: "历史报告", status: "done")
        var payload = model.reportForWeb
        require(payload?.archived == true, "历史目标的 payload 必须带 archived")
        require(payload?.canGenerate == false, "后端未声明能力时历史目标不可生成")
        require((payload?.token ?? 0) > 0, "payload 必须携带递增 token")
        model.reportProgress = ReportProgress(done: 2, total: 5)
        payload = model.reportForWeb
        require(payload?.progress?.done == 2 && payload?.progress?.total == 5,
                "reportForWeb 必须携带轮询读到的分段进度")
        model.reportProgress = nil
        require(model.reportForWeb?.progress == nil, "清空后不得残留进度")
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

    /// ②分段进度：jobs 带可选 progress（旧后端缺失时 nil），ReportPayload.progress
    /// 是客户端字段——服务端载荷缺失时为 nil，编码 nil 时必须整键省略。
    func testReportProgressDecoding() throws {
        let withProgress = #"{"job_id":"a","status":"running","progress":{"done":2,"total":5}}"#
        let job = try JSONDecoder().decode(JobStatus.self, from: Data(withProgress.utf8))
        require(job.progress?.done == 2 && job.progress?.total == 5, "jobs.progress 必须解码")
        let legacy = #"{"job_id":"a","status":"running"}"#
        let legacyJob = try JSONDecoder().decode(JobStatus.self, from: Data(legacy.utf8))
        require(legacyJob.progress == nil, "旧后端缺 progress 必须解码为 nil")
        let serverJson = #"{"markdown":"m","status":"error","generated_at":"t","model":"demo"}"#
        let payload = try JSONDecoder().decode(ReportPayload.self, from: Data(serverJson.utf8))
        require(payload.progress == nil, "服务端载荷无 progress 时必须为 nil")
        var clientPayload = payload
        clientPayload.progress = ReportProgress(done: 1, total: 3)
        let encoded = try JSONEncoder().encode(clientPayload)
        let text = String(data: encoded, encoding: .utf8) ?? ""
        let roundTrip = try JSONDecoder().decode(ReportPayload.self, from: encoded)
        require(roundTrip.progress?.done == 1 && roundTrip.progress?.total == 3,
                "进度必须随推送编码往返：\(text)")
        let bare = try JSONEncoder().encode(payload)
        require(String(data: bare, encoding: .utf8)!.contains("progress") == false,
                "progress 为 nil 时编码必须整键省略")
        print("PASS: report progress decoding (jobs optional / client field / nil omitted)")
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
    /// 不动其它课、转写稿，非法 ts 一律不删；单文件删除失败要如实返回错误。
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
        require(removed.removed == 2, "应只删除该课的两段 wav")
        require(removed.error == nil, "正常删除不得报错")
        let left = try FileManager.default.contentsOfDirectory(atPath: recordings.path).sorted()
        require(left == ["lecture-20261020-150532-055240-part001.wav", "transcript-\(ts).md"],
                "转写稿与其它课必须保留")
        let blocked = AppModel.removeRecordingFamily(ts: "../sessions/x", dataDir: tmp)
        require(blocked.removed == 0 && blocked.error == nil, "非法 ts 不得删除任何文件")
        require(AppModel.removeRecordingFamily(ts: "", dataDir: tmp).removed == 0)
        require(AppModel.removeRecordingFamily(ts: ts, dataDir: nil).removed == 0)
        print("PASS: removeRecordingFamily scoped deletion")
    }

    /// 三点菜单「打开录音文件所在文件夹」：recordingFamilyURLs 与后端 _recording_usage
    /// 同口径——只枚举 lecture-<ts>.wav 与 lecture-<ts>-part*.wav；同前缀他课、非 WAV、
    /// 匹配名目录、指向目录外的符号链接一律不选；目录读取失败抛错而非当作"无录音"。
    func testRecordingFamilyURLs() throws {
        let tmp = FileManager.default.temporaryDirectory
            .appending(path: "lc-probe-reveal-\(UUID().uuidString)")
        let recordings = tmp.appending(path: "recordings")
        let outside = tmp.appending(path: "outside")
        try FileManager.default.createDirectory(at: recordings, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: outside, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let ts = "20261104-185112-682216"
        for name in ["lecture-\(ts).wav", "lecture-\(ts)-part001.wav",
                     "lecture-\(ts)-part002.wav",
                     "lecture-\(ts)9.wav",                    // 同前缀他课（时间戳更长）
                     "lecture-\(ts)-part003.md",               // 同前缀但非 WAV
                     "lecture-\(ts).wav.bak",                  // 主文件名 + 备份后缀
                     "transcript-\(ts).md",
                     "lecture-20261020-150532-055240.wav"] {
            try Data([0x00]).write(to: recordings.appending(path: name))
        }
        // 匹配名但是目录：不选
        try FileManager.default.createDirectory(at: recordings.appending(path: "lecture-\(ts)-part004.wav"),
                                                withIntermediateDirectories: false)
        // 符号链接：指向目录内正常文件（选）与指向目录外（不选）
        try FileManager.default.createSymbolicLink(
            at: recordings.appending(path: "lecture-\(ts)-part005.wav"),
            withDestinationURL: recordings.appending(path: "lecture-\(ts)-part002.wav"))
        let external = outside.appending(path: "target.wav")
        try Data([0x00]).write(to: external)
        try FileManager.default.createSymbolicLink(
            at: recordings.appending(path: "lecture-\(ts)-part006.wav"),
            withDestinationURL: external)
        let urls = try AppModel.recordingFamilyURLs(ts: ts, dir: recordings)
        // ASCII 序 "-"(0x2D) < "."(0x2E)，故 -part* 分段排在主文件之前；选中集合一致即可。
        require(urls.map(\.lastPathComponent) ==
                ["lecture-\(ts)-part001.wav", "lecture-\(ts)-part002.wav",
                 "lecture-\(ts)-part005.wav", "lecture-\(ts).wav"],
                "只选该课 WAV 家族（含指向目录内的链接），排除他课/非WAV/备份/目录/外链：\(urls.map(\.lastPathComponent))")
        let blocked = try AppModel.recordingFamilyURLs(ts: "../sessions/x", dir: recordings)
        require(blocked.isEmpty, "非法 ts 不得枚举任何文件")
        let emptyTs = try AppModel.recordingFamilyURLs(ts: "", dir: recordings)
        require(emptyTs.isEmpty, "空 ts 拒绝")
        do {
            _ = try AppModel.recordingFamilyURLs(ts: ts, dir: tmp.appending(path: "absent"))
            require(false, "目录不存在必须抛错，不得当作无录音")
        } catch {}
        print("PASS: recordingFamilyURLs scoped enumeration for Finder reveal")
    }

    /// LC-007：删除失败必须如实上报（不吞错误、不假装成功），且“后端报告有录音
    /// 却一个都删不到”不得静默；非法文件名一律拒绝。
    func testDeleteSessionFilesFailure() throws {
        let tmp = FileManager.default.temporaryDirectory
            .appending(path: "lc-probe-del-\(UUID().uuidString)")
        let sessions = tmp.appending(path: "sessions")
        try FileManager.default.createDirectory(at: sessions, withIntermediateDirectories: true)
        defer {
            try? FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: sessions.path)
            try? FileManager.default.removeItem(at: tmp)
        }
        let ts = "20261020-150532-055240"
        let json = sessions.appending(path: ts + ".json")
        try Data(#"{"lines":[]}"#.utf8).write(to: json)
        // 只读 sessions 目录：removeItem 必然失败
        try FileManager.default.setAttributes([.posixPermissions: 0o555], ofItemAtPath: sessions.path)
        let blocked = AppModel.deleteSessionFiles(ts: ts, dataDir: tmp, media: false, recordingsBytes: nil)
        require(!blocked.jsonDeleted, "删除失败不得声称记录已删")
        require(blocked.problem?.contains("课堂记录删除失败") == true,
                "删除失败必须返回问题说明：\(blocked.problem ?? "nil")")
        require(FileManager.default.fileExists(atPath: json.path), "失败时文件必须还在")
        // 恢复可写后正常删除
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: sessions.path)
        let ok = AppModel.deleteSessionFiles(ts: ts, dataDir: tmp, media: false, recordingsBytes: nil)
        require(ok.jsonDeleted && ok.problem == nil, "正常删除必须成功且无问题")
        require(!FileManager.default.fileExists(atPath: json.path))
        // 后端报告有录音但目录里没有匹配文件：media 路径必须提示，不得假装成功
        let ts2 = "20261020-160000-111111"
        try Data(#"{"lines":[]}"#.utf8).write(to: sessions.appending(path: ts2 + ".json"))
        let mediaProblem = AppModel.deleteSessionFiles(ts: ts2, dataDir: tmp, media: true,
                                                       recordingsBytes: 40_038_444)
        require(mediaProblem.jsonDeleted, "JSON 删除与录音提示相互独立：JSON 已删即已删")
        require(mediaProblem.problem?.contains("录音未能删除") == true,
                "有录音却删不到必须提示：\(mediaProblem.problem ?? "nil")")
        // 非法文件名一律拒绝
        let illegal = AppModel.deleteSessionFiles(ts: "../escape", dataDir: tmp, media: false,
                                                  recordingsBytes: nil)
        require(!illegal.jsonDeleted && illegal.problem?.contains("拒绝删除") == true,
                "非法文件名必须拒绝删除：\(illegal.problem ?? "nil")")
        print("PASS: deleteSessionFiles reports failures honestly")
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
            let oldArchiveT = model.displayLines.first?.t
            let count = model.reviews.count
            model.mark(lineId: 2)
            model.handle(intent: "ask", lineId: nil, cardId: card.id)
            try await Task.sleep(for: .milliseconds(300))
            require(model.reviews.count == count)
            require(model.tutorTarget == nil)
            model.jump(to: 1)
            require(model.isArchive)
            // 同一行连续两次定位：nonce 必须递增，阅读层才能每次都重新滚动。
            let firstScroll = model.scrollTarget
            model.jump(to: 1)
            require(model.scrollTarget?.lineId == 1 && model.scrollTarget != firstScroll,
                    "同一行重复定位必须生成新的滚动指令")

            // —— 同一后端内的 LC-007 回归：超时分支文案、viewArchivedReport
            //    补齐归档上下文、重复定位 nonce、删除历史课堂与过期列表防护。
            //    （demo 后端每个进程独占临时数据目录，重启后旧课堂不在新目录里，
            //    跨进程双课堂断言在这里不可行；跨课守卫由 testReportTargetIsolation 覆盖。）

            // 超时分支：真实 demo 报告任务 + 零超时 → 立即命中超时文案
            // （不等待、不轮询；后台任务不受影响，仍会完成）。
            let reportJob = try await client.generateReport()
            do {
                _ = try await AppModel.awaitJob(reportJob.jobId, client: client, timeout: 0)
                preconditionFailure("零超时必须直接抛出超时错误")
            } catch let failure as BackendFailure {
                require(failure.message.contains("仍在后台处理"),
                        "超时文案必须说明任务仍在后台：\(failure.message)")
            }
            // 同一任务随后应正常完成：超时只是放弃等待，不是任务失败。
            // （必须等完再删课堂——报告收尾会 persist_session 重建 JSON。）
            _ = try await AppModel.awaitJob(reportJob.jobId, client: client)

            // viewArchivedReport：归档上下文补齐后，报告时间戳跳转必须留在历史阅读页
            // （旧实现 archive 为 nil，会跳回当前课堂阅读页）。
            model.viewArchivedReport(file: row.file)
            try await waitUntil { model.isArchive && !model.loadingArchive }
            require(model.reportTarget == .archive(row.file))
            require(model.reportForWeb?.archived == true)
            model.handleReportIntent("jumpToTime", oldArchiveT)
            require(model.section == .history && model.isArchive && model.scrollTarget != nil,
                    "归档上下文内报告时间戳必须跳到归档阅读页")
            model.handleReportIntent("leaveReport", nil)
            require(model.section == .history && model.isArchive && model.showsReading,
                    "归档报告页离开后必须回到归档阅读页")

            // 删除历史课堂：本地移除后强制刷新；此前在飞的 listing 不得把已删行写回。
            model.loadSessions() // 故意留一条在飞列表请求
            model.deleteSession(row, media: false)
            try await waitUntil { !model.loadingSessions }
            try await Task.sleep(for: .milliseconds(400))
            require(!model.sessions.contains { $0.file == row.file },
                    "已删除的课堂不得出现在历史列表")
            require(model.lastError == nil)

            // 优雅重启路径保持原有覆盖：新课堂 = 结束旧进程 + 拉起新进程。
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
