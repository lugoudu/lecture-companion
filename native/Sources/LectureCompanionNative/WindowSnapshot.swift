import AppKit
import SwiftUI
import WebKit

/// 开发期自检：`LC_SNAPSHOT=/path/shot.png` 时，窗口出现若干秒后
/// 在进程内用 `cacheDisplay` 把窗口渲染成 PNG 再退出。
/// 注意：这拍不到工具栏按钮与 WKWebView 的合成层（系统级效果由窗口服务器绘制），
/// 只用于检查布局；真实截图仍需屏幕录制权限。
@MainActor
enum WindowSnapshot {
    static func scheduleIfRequested(model: AppModel) {
        guard let path = ProcessInfo.processInfo.environment["LC_SNAPSHOT"], !path.isEmpty else { return }
        let delay = Double(ProcessInfo.processInfo.environment["LC_SNAPSHOT_DELAY"] ?? "4") ?? 4
        Task { @MainActor in
            try? await Task.sleep(for: .seconds(delay))
            capture(to: path, model: model)
            try? model.backendLog.joined(separator: "\n")
                .write(toFile: path + ".log", atomically: true, encoding: .utf8)
            NSApp.terminate(nil)
        }
    }

    private static func capture(to path: String, model: AppModel) {
        guard let window = NSApp.windows.first(where: { $0.isVisible && $0.contentView != nil }),
              let frameView = window.contentView?.superview ?? window.contentView else {
            print("[snapshot] 没有可用的窗口")
            return
        }

        if let toolbar = window.toolbar {
            print("[snapshot] toolbar items=\(toolbar.items.count)")
            for item in toolbar.items {
                print("  - label=\(item.label) frame=\(item.view?.frame ?? .zero)")
            }
        }
        print("[snapshot] lines=\(model.displayLines.count) cards=\(model.displayCards.count) phase=\(model.phase)")
        for line in model.displayLines.suffix(3) {
            print("[snapshot] line \(line.id) \(line.t): \(line.text.prefix(60))")
        }

        if let web = model.webView {
            print("[snapshot] web frame=\(web.frame)")
            web.evaluateJavaScript("document.body.innerText.length") { value, _ in
                print("[snapshot] web text length=\(value ?? "nil")")
            }
            web.evaluateJavaScript("window.innerWidth + \"x\" + window.innerHeight") { value, _ in
                print("[snapshot] web css size=\(value ?? "nil")")
            }
        } else {
            print("[snapshot] webView = nil")
        }

        let bounds = frameView.bounds
        guard bounds.width > 1, bounds.height > 1,
              let rep = frameView.bitmapImageRepForCachingDisplay(in: bounds) else {
            print("[snapshot] 无法创建位图")
            return
        }
        frameView.cacheDisplay(in: bounds, to: rep)
        guard let data = rep.representation(using: .png, properties: [:]) else {
            print("[snapshot] PNG 编码失败")
            return
        }
        do {
            try data.write(to: URL(filePath: path))
            print("[snapshot] wrote \(path) \(Int(bounds.width))x\(Int(bounds.height))")
        } catch {
            print("[snapshot] 写入失败：\(error)")
        }
    }
}
