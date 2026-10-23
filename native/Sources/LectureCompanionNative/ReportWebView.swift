import SwiftUI
import WebKit

/// 课后报告页：只做渲染，状态由原生推送。
struct ReportWebView: NSViewRepresentable {
    let url: URL?
    let payload: ReportPayload?
    let fontScale: Double
    let onIntent: @MainActor (String, String?) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onIntent: onIntent) }

    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.userContentController.add(context.coordinator, name: "lc")
        let view = WKWebView(frame: .zero, configuration: config)
        context.coordinator.webView = view
        return view
    }

    func updateNSView(_ view: WKWebView, context: Context) {
        context.coordinator.onIntent = onIntent
        context.coordinator.sync(view: view, url: url, payload: payload, fontScale: fontScale)
    }

    static func dismantleNSView(_ view: WKWebView, coordinator: Coordinator) {
        view.configuration.userContentController.removeScriptMessageHandler(forName: "lc")
    }

    @MainActor
    final class Coordinator: NSObject, WKScriptMessageHandler, @unchecked Sendable {
        weak var webView: WKWebView?
        var onIntent: @MainActor (String, String?) -> Void

        private var latestPayload: ReportPayload?
        private var latestScale: Double = 1
        private var loadedURL: URL?
        private var pageReady = false
        private var pushedJSON = ""
        private var pushedScale: Double = 0

        init(onIntent: @escaping @MainActor (String, String?) -> Void) { self.onIntent = onIntent }

        func sync(view: WKWebView, url: URL?, payload: ReportPayload?, fontScale: Double) {
            latestPayload = payload
            latestScale = fontScale
            guard let url else { return }
            if loadedURL != url {
                loadedURL = url
                pageReady = false
                pushedJSON = ""
                view.load(URLRequest(url: url))
                return
            }
            guard pageReady else { return }

            if pushedScale != fontScale {
                pushedScale = fontScale
                view.evaluateJavaScript("window.LC.setFontScale(\(fontScale))")
            }

            let json = Self.encode(payload)
            if json != pushedJSON {
                pushedJSON = json
                view.evaluateJavaScript("window.LC.setReport(\(json))") { _, error in
                    if let error { print("[report] js error: \(error.localizedDescription)") }
                }
            }
        }

        private static func encode(_ payload: ReportPayload?) -> String {
            guard let payload, let data = try? JSONEncoder().encode(payload),
                  let text = String(data: data, encoding: .utf8) else {
                return "{\"status\":\"idle\"}"
            }
            return text
        }

        nonisolated func userContentController(_ controller: WKUserContentController,
                                               didReceive message: WKScriptMessage) {
            MainActor.assumeIsolated {
                guard let body = message.body as? [String: Any],
                      let type = body["type"] as? String else { return }
                if type == "ready" {
                    self.pageReady = true
                    self.pushedJSON = ""
                    if let view = self.webView {
                        self.sync(view: view, url: self.loadedURL, payload: self.latestPayload, fontScale: self.latestScale)
                    }
                } else if type == "intent" {
                    self.onIntent(body["name"] as? String ?? "", body["t"] as? String)
                }
            }
        }
    }
}
