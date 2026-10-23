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
        try await IntegrationProbe().testDemoSessionIsolationSettingsAndSafeRestart()
        print("PASS: native settings, card ask, archive isolation, graceful restart")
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
            model.openArchive(try unwrap(model.sessions.first))
            try await waitUntil { model.isArchive }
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
