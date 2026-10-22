import SwiftUI

/// 设置窗（⌘,）。macOS 语义：改动立即生效，没有「保存」按钮。
@MainActor
@Observable
final class SettingsStore {
    enum TestState: Equatable {
        case idle, running, ok(String), failed(String)
    }

    var loading = false
    var provider = "glm"
    var baseUrl = ""
    var model = ""
    var apiKey = ""
    var llmEnabled = false
    var saveMedia = true
    var savingMedia = false
    var hasKey = false
    var cloudDisabled = false
    var testState: TestState = .idle
    var providerProfiles: [String: ProviderProfile] = [:]

    private var client: BackendClient?
    private var applyTask: Task<Void, Never>?

    func load(_ client: BackendClient?) async {
        guard let client, !loading else { return }
        self.client = client
        loading = true
        defer { loading = false }
        do {
            let payload = try await client.settings()
            providerProfiles = payload.profiles
            cloudDisabled = payload.cloudDisabled
            llmEnabled = payload.llmEnabled
            saveMedia = payload.saveMedia
            select(provider: payload.provider)
        } catch {
            testState = .failed(error.localizedDescription)
            print("[settings] load failed: \(error.localizedDescription)")
        }
    }

    /// 切换服务商时载入该档已保存的地址/模型（不覆盖用户正在编辑的另一档）
    func select(provider name: String) {
        guard let profile = providerProfiles[name] else { return }
        provider = name
        baseUrl = profile.baseUrl
        model = profile.model
        hasKey = profile.hasKey
        apiKey = ""
        testState = .idle
    }

    /// 字段变化后延迟合并写，避免每敲一个字符打一次后端
    func scheduleApply() {
        applyTask?.cancel()
        applyTask = Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(500))
            guard !Task.isCancelled else { return }
            await apply()
        }
    }

    func setSaveMedia(_ on: Bool) {
        guard let client, !savingMedia else { return }
        savingMedia = true
        Task {
            defer { savingMedia = false }
            do {
                try await client.saveRecording(on)
                saveMedia = (try await client.settings()).saveMedia
            } catch { testState = .failed(error.localizedDescription) }
        }
    }

    func apply(key: String? = nil) async {
        guard let client else { return }
        do {
            try await client.saveSettings(provider: provider,
                                          baseUrl: baseUrl,
                                          model: model,
                                          apiKey: key ?? apiKey,
                                          on: llmEnabled)
            if key != nil { apiKey = "" }
            let fresh = try await client.settings()
            providerProfiles = fresh.profiles
            hasKey = fresh.profiles[provider]?.hasKey ?? hasKey
        } catch {
            testState = .failed(error.localizedDescription)
        }
    }

    func test() {
        guard let client else { return }
        testState = .running
        Task { @MainActor in
            do {
                let job = try await client.testSettings(provider: provider, baseUrl: baseUrl,
                                                        model: model, apiKey: apiKey)
                let result = try await AppModel.awaitJob(job.jobId, client: client)
                let text = result.result?.stringValue ?? "连接正常"
                testState = .ok(text.isEmpty ? "连接正常" : text)
            } catch {
                testState = .failed(error.localizedDescription)
            }
        }
    }
}

struct SettingsView: View {
    let model: AppModel
    @State private var store = SettingsStore()

    var body: some View {
        Form {
            Section {
                Picker("服务商", selection: Binding(
                    get: { store.provider },
                    set: { store.select(provider: $0); store.scheduleApply() }
                )) {
                    Text("GLM").tag("glm")
                    Text("DeepSeek").tag("deepseek")
                }
                .pickerStyle(.menu)

                LabeledContent("接口地址") {
                    TextField("", text: $store.baseUrl)
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 300)
                        .onSubmit { Task { await store.apply() } }
                        .onChange(of: store.baseUrl) { _, _ in store.scheduleApply() }
                }
                LabeledContent("模型名称") {
                    TextField("", text: $store.model)
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 300)
                        .onSubmit { Task { await store.apply() } }
                        .onChange(of: store.model) { _, _ in store.scheduleApply() }
                }
                LabeledContent("API Key") {
                    SecureField(store.hasKey ? "已配置，留空保留原密钥" : "填写密钥",
                                text: $store.apiKey)
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 300)
                        .onSubmit { Task { await store.apply(key: store.apiKey) } }
                }
                if store.hasKey {
                    Text("已保存密钥。留空表示继续使用，输入新值才会覆盖。")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                }
            } header: {
                Text("AI 服务商")
            } footer: {
                Text("密钥只保存在这台电脑的配置中，不会回填到界面，也不会写进日志。")
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
            }

            Section("课堂") {
                Toggle("自动解释课堂难点", isOn: Binding(
                    get: { store.llmEnabled },
                    set: { store.llmEnabled = $0; store.scheduleApply() }
                ))
                Toggle("保存录音与转写稿", isOn: Binding(
                    get: { store.saveMedia },
                    set: { store.setSaveMedia($0) }
                ))
                .disabled(store.savingMedia)
            }

            Section {
                HStack(spacing: 10) {
                    Button("测试连接") { store.test() }
                        .disabled(store.testState == .running || store.cloudDisabled)
                    testStatus
                }
            } footer: {
                if store.cloudDisabled {
                    Text("当前是演示模式或已禁用云调用，无法测试连接。")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                }
            }
        }
        .formStyle(.grouped)
        .frame(width: 560, height: 560)
        .task {
            await store.load(model.apiClient)
            print("[settings] loaded provider=\(store.provider) model=\(store.model) hasKey=\(store.hasKey)")
        }
    }

    @ViewBuilder
    private var testStatus: some View {
        switch store.testState {
        case .idle:
            EmptyView()
        case .running:
            HStack(spacing: 6) {
                ProgressView().controlSize(.small)
                Text("正在连接…").font(.system(size: 11)).foregroundStyle(.secondary)
            }
        case .ok(let message):
            Label(message, systemImage: "checkmark.circle.fill")
                .font(.system(size: 11))
                .foregroundStyle(.green)
                .lineLimit(1)
        case .failed(let message):
            Label(message, systemImage: "exclamationmark.triangle.fill")
                .font(.system(size: 11))
                .foregroundStyle(.orange)
                .lineLimit(2)
        }
    }
}
