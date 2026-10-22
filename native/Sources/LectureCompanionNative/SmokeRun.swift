import AppKit

/// 开发期端到端自检：`LC_SMOKE=1` 时自动走
/// 开始 → 转写 → 暂停 → 继续 → 结束 → 退出，并把结果打到 stdout。
/// 仅用于本地验证，不参与正常启动路径。
@MainActor
enum SmokeRun {
    static var isEnabled: Bool { ProcessInfo.processInfo.environment["LC_SMOKE"] == "1" }

    private static var failures: [String] = []

    static func run(model: AppModel) {
        Task { @MainActor in
            var code: Int32 = 1
            defer { finish(model: model, code: code) }

            guard await wait("后端 ready", 15, { model.phase == .ready }) else { return }
            model.startLesson()
            guard await wait("进入 running", 10, { model.state.status == "running" }) else { return }
            guard await wait("至少 3 段转写", 12, { model.lines.count >= 3 }) else { return }
            log("转写 \(model.lines.count) 段，概念 \(model.cards.count) 个")

            // 真实点击网页里的「标记疑问」，验证 JS → 原生 → /review 全链路
            if let web = model.webView {
                web.evaluateJavaScript("document.querySelector('.line .mark-btn').click()") { _, error in
                    if let error { print("[smoke] click failed: \(error.localizedDescription)") }
                }
                _ = await wait("标记疑问生成复习项", 10, { model.activeReviews.count > 0 })
            } else {
                failures.append("阅读页未就绪")
            }

            model.togglePause()
            guard await wait("暂停生效", 8, { model.state.paused }) else { return }
            model.togglePause()
            guard await wait("继续生效", 8, { !model.state.paused }) else { return }

            model.finishLesson()
            guard await wait("课堂结束", 25, { model.state.status == "stopped" }) else { return }
            _ = await wait("笔记路径", 5, { !(model.noteFile ?? "").isEmpty })

            log("笔记：\(model.noteFile ?? "(空)")")

            model.loadSessions()
            _ = await wait("历史课堂列表", 8, { !model.sessions.isEmpty })
            if let first = model.sessions.first {
                model.renameSession(first, to: "冒烟课堂")
                _ = await wait("重命名生效", 5, { model.displayName(for: first) == "冒烟课堂" })
                model.deleteSession(first)
                _ = await wait("删除生效", 6, { !model.sessions.contains { $0.file == first.file } })
            }
            _ = await wait("结束操作收尾", 10, { !model.busy })
            let oldSession = model.sessionID
            model.startNewLesson()
            guard await wait("新课堂后端就绪", 20, {
                model.phase == .ready && model.sessionID != oldSession
            }) else { return }
            _ = await wait("上一操作收尾", 8, { !model.busy })
            model.startLesson()
            _ = await wait("新课堂可以开始", 15, { model.state.status == "running" })
            log("新课堂 session=\(model.sessionID.prefix(8))")

            log(failures.isEmpty ? "SMOKE OK" : "SMOKE FAILED: \(failures.joined(separator: "; "))")
            code = failures.isEmpty ? 0 : 1
        }
    }

    private static func wait(_ label: String, _ seconds: Double,
                             _ condition: @MainActor () -> Bool) async -> Bool {
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline {
            if condition() { return true }
            try? await Task.sleep(for: .milliseconds(150))
        }
        failures.append(label)
        log("超时：\(label)")
        return false
    }

    private static func finish(model: AppModel, code: Int32) {
        _ = model.prepareForQuit()
        Task { @MainActor in
            try? await Task.sleep(for: .seconds(4))
            exit(code)
        }
    }

    private static func log(_ text: String) {
        print("[smoke] \(text)")
    }
}
