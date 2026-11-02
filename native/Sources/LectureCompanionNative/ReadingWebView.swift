import SwiftUI
import WebKit

/// WKWebView 承载阅读页。网页只做渲染，状态由原生推送；
/// 网页里的「标记疑问 / 追问 / 定位」通过 `lc` 消息通道回到原生。
struct ReadingWebView: NSViewRepresentable {
    let url: URL?
    let lines: [TranscriptLine]
    let cards: [ConceptCard]
    let sessionID: String
    let status: BackendState
    let fontScale: Double
    let scrollTarget: ScrollRequest?
    let prefix: [TranscriptLine]
    var readOnly: Bool = false
    let onIntent: @MainActor (String, Int?, Int?) -> Void
    var notes: [LessonNote] = []
    var recordings: [LessonRecording] = []
    /// 行内「已标记疑问」状态：带未完成复习项的行 id
    var marks: [Int] = []
    var onEdit: (@MainActor (Data) async -> String?)? = nil
    var onWebViewReady: ((WKWebView) -> Void)? = nil

    func makeCoordinator() -> Coordinator {
        Coordinator(onIntent: onIntent)
    }

    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.userContentController.add(context.coordinator, name: "lc")
        config.defaultWebpagePreferences.allowsContentJavaScript = true

        let view = WKWebView(frame: .zero, configuration: config)
        view.allowsBackForwardNavigationGestures = false
        context.coordinator.webView = view
        onWebViewReady?(view)
        return view
    }

    func updateNSView(_ view: WKWebView, context: Context) {
        context.coordinator.onIntent = onIntent
        context.coordinator.onEdit = onEdit
        context.coordinator.sync(view: view,
                                 url: url,
                                 sessionID: sessionID,
                                 lines: lines,
                                 cards: cards,
                                 status: status,
                                 fontScale: fontScale,
                                 scrollTarget: scrollTarget,
                                 prefix: prefix, readOnly: readOnly, notes: notes, recordings: recordings, marks: marks)
    }

    static func dismantleNSView(_ view: WKWebView, coordinator: Coordinator) {
        view.configuration.userContentController.removeScriptMessageHandler(forName: "lc")
    }

    @MainActor
    final class Coordinator: NSObject, WKScriptMessageHandler, @unchecked Sendable {
        weak var webView: WKWebView?
        var onIntent: @MainActor (String, Int?, Int?) -> Void

        var onEdit: (@MainActor (Data) async -> String?)?
        private var loadedURL: URL?
        private var pushedSession = ""
        private var pushedLineCount = 0
        private var pushedLines: [Int: TranscriptLine] = [:]
        private var pushedCards: [ConceptCard] = []
        private var pushedMarks: [Int] = []
        private var pushedFontScale: Double = 0
        private var pushedScrollTarget: ScrollRequest?
        private var pushedPrefix: [TranscriptLine] = []
        /// 已推送到页面的行文本，用来发现第二遍修订
        private var pushedText: [Int: String] = [:]
        private var pageReady = false

        init(onIntent: @escaping @MainActor (String, Int?, Int?) -> Void) {
            self.onIntent = onIntent
        }

        func sync(view: WKWebView, url: URL?, sessionID: String,
                  lines: [TranscriptLine], cards: [ConceptCard],
                  status: BackendState, fontScale: Double, scrollTarget: ScrollRequest?,
                  prefix: [TranscriptLine], readOnly: Bool, notes: [LessonNote] = [], recordings: [LessonRecording] = [], marks: [Int] = []) {
            guard let url else { return }
            if loadedURL != url {
                loadedURL = url
                view.load(URLRequest(url: url))
                pageReady = false
                pushedFontScale = 0
                pushedSession = ""
                pushedLineCount = 0
                pushedLines = [:]
                pushedCards = []
                pushedMarks = []
                return
            }
            guard pageReady, !sessionID.isEmpty else { return }

            if pushedFontScale != fontScale {
                pushedFontScale = fontScale
                eval(view, "window.LC.setFontScale(\(fontScale))")
            }

            // 会话切换：网页侧清空后再全量推
            if pushedSession != sessionID {
                pushedSession = sessionID
                pushedLineCount = 0
                pushedLines = [:]
                pushedCards = []
                pushedMarks = []
                pushedPrefix = []
                pushedScrollTarget = nil
                eval(view, "window.LC.resetSession(\(readOnly))")
            }

            let visibleIDs = Set(lines.map(\.id))
            let removed = pushedLines.keys.filter { !visibleIDs.contains($0) }
            if !removed.isEmpty, let json = encode(removed) {
                eval(view, "window.LC.removeLines(\(json))")
                for id in removed { pushedLines.removeValue(forKey: id) }
            }
            if let json = encode(notes) { eval(view, "window.LC.setNotes(\(json))") }
            if let json = encode(recordings) { eval(view, "window.LC.setRecordings(\(json))") }
            let fresh = lines.filter { pushedLines[$0.id] != $0 }
            if !fresh.isEmpty {
                for line in fresh { pushedLines[line.id] = line }
                pushedLineCount = lines.count
                if let json = encode(fresh) {
                    eval(view, "window.LC.appendLines(\(json))")
                }
            }
            if pushedPrefix != prefix {
                pushedPrefix = prefix
                if let json = encode(prefix) {
                    eval(view, "window.LC.setPrefixLines(\(json))")
                }
            }
            if pushedCards != cards {
                pushedCards = cards
                if let json = encode(cards) {
                    eval(view, "window.LC.setCards(\(json))")
                }
            }
            if pushedMarks != marks {
                pushedMarks = marks
                if let json = encode(marks) {
                    eval(view, "window.LC.setMarks(\(json))")
                }
            }

            if !readOnly { eval(view, "window.LC.setState(\(statusJSON(status)))") }

            // nonce 保证同一行的重复定位也能各自触发一次滚动。
            if let target = scrollTarget, target != pushedScrollTarget {
                pushedScrollTarget = target
                eval(view, "window.LC.scrollToLine(\(target.lineId))")
            }
        }

        private func eval(_ view: WKWebView, _ script: String) {
            view.evaluateJavaScript(script) { _, error in
                if let error { print("[web] js error: \(error.localizedDescription)") }
            }
        }

        private func encode<T: Encodable>(_ value: T) -> String? {
            let encoder = JSONEncoder()
            guard let data = try? encoder.encode(value) else { return nil }
            return String(data: data, encoding: .utf8)
        }

        private func statusJSON(_ state: BackendState) -> String {
            let payload: [String: Any] = [
                "status": state.status,
                "elapsed": state.elapsed,
                "started": state.started,
                "paused": state.paused,
                "partial": state.partial,
            ]
            guard let data = try? JSONSerialization.data(withJSONObject: payload) else { return "{}" }
            return String(data: data, encoding: .utf8) ?? "{}"
        }

        // MARK: 网页 → 原生

        nonisolated func userContentController(_ userContentController: WKUserContentController,
                                               didReceive message: WKScriptMessage) {
            // 回调本来就在主线程；用 assumeIsolated 明确隔离域，避免跨 actor 报错。
            MainActor.assumeIsolated {
                guard let body = message.body as? [String: Any],
                      let type = body["type"] as? String else { return }
                switch type {
                case "ready":
                    self.pageReady = true
                    self.forceResync()
                case "error":
                    print("[web] page error: \(body["message"] as? String ?? "")")
                case "intent":
                    let name = body["name"] as? String ?? ""
                    let lineId = body["lineId"] as? Int
                    let cardId = body["cardId"] as? Int
                    if ["editLine", "mergeLines", "undoLine", "addNote", "updateNote", "deleteNote"].contains(name),
                       let onEdit = self.onEdit,
                       let data = try? JSONSerialization.data(withJSONObject: body) {
                        let requestID = body["requestId"] as? String ?? ""
                        let origin = self.pushedSession
                        Task { @MainActor in
                            let error = await onEdit(data)
                            guard self.pushedSession == origin, let view = self.webView,
                                  let json = self.encode(["requestId": requestID, "error": error ?? ""]) else { return }
                            self.eval(view, "window.LC.actionResult(\(json))")
                        }
                    } else { self.onIntent(name, lineId, cardId) }
                default:
                    break
                }
            }
        }

        private func forceResync() {
            pushedSession = ""
            pushedLineCount = 0
            pushedLines = [:]
            pushedCards = []
            pushedMarks = []
        }
    }
}
