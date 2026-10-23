import SwiftUI
import AppKit

@main
struct LectureCompanionApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var model = AppModel()

    init() { setvbuf(stdout, nil, _IONBF, 0) }

    var body: some Scene {
        WindowGroup {
            ContentView(model: model)
                .preferredColorScheme(.light)
                .onAppear {
                    delegate.model = model
                    WindowSnapshot.scheduleIfRequested(model: model)
                    if SmokeRun.isEnabled { SmokeRun.run(model: model) }
                    if let probe = ProcessInfo.processInfo.environment["LC_SETTINGS_PROBE"],
                       let url = URL(string: probe) {
                        Task { await Self.probeSettings(url) }
                    }
                }
                .task { model.launch() }
        }
        .defaultSize(width: 1080, height: 760)
        .windowToolbarStyle(.unified)
        .commands {
            CommandGroup(after: .appInfo) {
                Button("重新连接后端") { model.relaunch() }
                    .keyboardShortcut("r", modifiers: [.command, .shift])
                Button("导出笔记…") { model.exportNotes() }
                    .keyboardShortcut("e", modifiers: [.command])
                Button("课后报告") { model.openReport() }
                    .keyboardShortcut("r", modifiers: [.command])
            }
        }

        Settings {
            SettingsView(model: model)
                .preferredColorScheme(.light)
        }
    }
}

extension LectureCompanionApp {
    /// 只在排查设置接口时使用：把 App 客户端的三条调用逐一打出来。
    @MainActor
    static func probeSettings(_ url: URL) async {
        let client = BackendClient(baseURL: url)
        do {
            let s = try await client.settings()
            print("[probe] GET settings ok provider=\(s.provider) profiles=\(s.profiles.keys.sorted())")
            do {
                try await client.saveSettings(provider: s.provider,
                                              baseUrl: s.profiles[s.provider]?.baseUrl ?? "",
                                              model: s.profiles[s.provider]?.model ?? "",
                                              apiKey: "", on: s.llmEnabled)
                print("[probe] POST settings ok")
            } catch { print("[probe] POST settings FAIL: \(error.localizedDescription)") }
            do {
                let job = try await client.testSettings(provider: s.provider,
                                                        baseUrl: s.profiles[s.provider]?.baseUrl ?? "",
                                                        model: s.profiles[s.provider]?.model ?? "",
                                                        apiKey: "")
                print("[probe] POST test ok job=\(job.jobId.prefix(8))")
                do {
                    let r = try await AppModel.awaitJob(job.jobId, client: client)
                    print("[probe] job done result=\(r.result?.stringValue ?? "nil")")
                } catch { print("[probe] job FAIL: \(error.localizedDescription)") }
            } catch { print("[probe] POST test FAIL: \(error.localizedDescription)") }
        } catch {
            print("[probe] GET settings FAIL: \(error.localizedDescription)")
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var model: AppModel?

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let model else { return .terminateNow }
        return model.prepareForQuit() ? .terminateNow : .terminateLater
    }
}
