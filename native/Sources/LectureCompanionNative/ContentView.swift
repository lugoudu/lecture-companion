import SwiftUI
import AppKit

struct ContentView: View {
    @Bindable var model: AppModel
    @Environment(\.openSettings) private var openSettings
    @State private var showLog = false
    @State private var historyExpanded = true

    var body: some View {
        NavigationSplitView {
            sidebar
                .navigationSplitViewColumnWidth(min: 180, ideal: 200, max: 240)
        } detail: {
            detail
                .toolbar { toolbarContent }
                .navigationTitle("课堂伴侣")
                .sheet(item: $model.tutorTarget) { review in
                    TutorSheet(model: model, review: review)
                }
                .sheet(isPresented: $showLog) {
                    LogSheet(lines: model.backendLog).frame(minWidth: 720, minHeight: 420)
                }
        }
        .alert("操作未完成", isPresented: Binding(
            get: { model.lastError != nil },
            set: { if !$0 { model.dismissError() } }
        )) {
            Button("好", role: .cancel) { model.dismissError() }
        } message: { Text(model.lastError ?? "") }
        .alert("提示", isPresented: Binding(
            get: { model.notice != nil },
            set: { if !$0 { model.dismissNotice() } }
        )) {
            Button("好", role: .cancel) { model.dismissNotice() }
        } message: { Text(model.notice ?? "") }
        .frame(minWidth: 980, minHeight: 620)
        .task {
            model.loadSessions()
            if ProcessInfo.processInfo.environment["LC_OPEN_SETTINGS"] == "1" {
                try? await Task.sleep(for: .seconds(2))
                openSettings()
                print("[settings] openSettings() called")
            }
        }
        .task {
            if model.section == .report { model.loadReport() }
        }
        .onChange(of: model.archiveFile) { _, _ in
            if model.section == .report { model.loadReport() }
        }
        .onChange(of: model.section) { _, section in
            if section == .history { model.loadSessions() }
            if section == .report { model.loadReport() }
        }
    }

    // MARK: 侧边栏

    private var sidebar: some View {
        List(selection: $model.section) {
            Section("课堂") {
                ForEach(AppModel.Section.allCases) { section in
                    Label {
                        Text(section.title).font(.system(size: 13.5))
                    } icon: {
                        Image(systemName: section.symbol)
                    }
                    .badge(badge(for: section))
                    .tag(section)
                }
            }

            Section("历史课堂", isExpanded: $historyExpanded) {
                if model.sessions.isEmpty {
                    Text(model.loadingSessions ? "正在读取…" : "还没有保存的课堂")
                        .font(.system(size: 11.5))
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(model.sessions.prefix(12)) { row in
                        Button {
                            model.openArchive(row)
                        } label: {
                            HStack(spacing: 8) {
                                Image(systemName: "doc.text")
                                    .font(.system(size: 11))
                                    .foregroundStyle(.secondary)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(model.displayName(for: row))
                                        .font(.system(size: 12))
                                        .lineLimit(1)
                                    Text("\(row.lines) 段 · \(row.reviews) 复习")
                                        .font(.system(size: 10))
                                        .foregroundStyle(.tertiary)
                                }
                                Spacer(minLength: 0)
                            }
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .listRowBackground(model.archiveFile == row.file
                                           ? Color.accentColor.opacity(0.12) : Color.clear)
                    }
                    if model.sessions.count > 12 {
                        Button("查看全部 \(model.sessions.count) 节") {
                            model.backToHistoryList()
                        }
                        .buttonStyle(.plain)
                        .font(.system(size: 11.5))
                        .foregroundStyle(.secondary)
                    }
                }
            }
            .onChange(of: historyExpanded) { _, expanded in
                if expanded { model.loadSessions() }
            }

        }
        .listStyle(.sidebar)

    }

    private func badge(for section: AppModel.Section) -> Int {
        switch section {
        case .live: model.state.started ? 1 : 0
        case .report: (model.report?.markdown.isEmpty == false) ? 1 : 0
        case .review: model.activeReviews.filter { !$0.done }.count
        case .history: model.sessions.count
        }
    }

    // MARK: 详情

    /// 阅读区常驻在视图树里（仅隐藏），避免每次切页销毁重建 WKWebView——
    /// 那正是点历史条目时"卡一下"的原因：重新拉起 WebKit 进程并重新加载页面。
    /// 报告页显示时阅读区同样只隐藏，保住常驻实例。
    private var showsReading: Bool {
        model.showsReading
    }

    @ViewBuilder
    private var detail: some View {
        ZStack {
            readingPane
                .opacity(showsReading ? 1 : 0)
                .allowsHitTesting(showsReading)

            // 报告页盖在阅读区之上；此前它从未挂载，报告分区因此整片空白。
            if model.section == .report {
                reportPane
            }

            if model.section == .review {
                ReviewView(model: model)
            }
            if model.section == .history && !model.isArchive {
                HistoryView(model: model)
            }
        }
    }

    @ViewBuilder
    private var reportPane: some View {
        if let url = model.reportURL {
            ReportWebView(url: url,
                          payload: model.reportForWeb,
                          fontScale: model.fontScale,
                          onIntent: { name, value in
                              model.handleReportIntent(name, value)
                          })
        } else {
            ContentUnavailableView {
                Label("正在连接后端…", systemImage: "bolt.horizontal.circle")
            } description: {
                Text(model.phase.label)
            }
        }
    }

    @ViewBuilder
    private var readingPane: some View {
        VStack(spacing: 0) {
            if model.isArchive {
                archiveBanner
                Divider()
            }
            if model.loadingArchive {
                ProgressView("正在打开课堂…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let url = model.readingURL {
                ReadingWebView(url: url,
                               lines: model.displayLines,
                               cards: model.displayCards,
                               sessionID: model.displayKey,
                               status: model.state,
                               fontScale: model.fontScale,
                               scrollTarget: model.scrollTarget,
                               prefix: model.isArchive ? [] : model.carryOver,
                               readOnly: model.isArchive,
                               onIntent: { name, lineId, cardId in
                                   model.handle(intent: name, lineId: lineId, cardId: cardId)
                               },
                               notes: model.displayNotes,
                               recordings: model.displayRecordings,
                               marks: model.displayMarks,
                               onEdit: { await model.handleEdit($0) },
                               onWebViewReady: { model.webView = $0 })
            } else {
                if case .failed(let message) = model.phase {
                    ContentUnavailableView {
                        Label("暂时无法启动课堂", systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(message)
                    } actions: {
                        Button("重试") { model.relaunch() }
                    }
                } else {
                    ProgressView("正在准备课堂…")
                        .controlSize(.small)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
        }
    }

    private var archiveBanner: some View {
        HStack(spacing: 8) {
            Image(systemName: "clock.arrow.circlepath").foregroundStyle(.secondary)
            Text("正在查看历史课堂 · 只读").font(.system(size: 11.5)).foregroundStyle(.secondary)
            Spacer()
            Button("课后报告") { model.openReport() }
                .buttonStyle(.glass)
            Button("接着上这节课") { model.continueFromArchive() }
                .disabled(model.busy || model.phase != .ready)
                .buttonStyle(.glassProminent)
            Button("返回历史课堂") { model.backToHistoryList() }
                .buttonStyle(.glass)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 8)
    }

    // MARK: 工具栏

    @ToolbarContentBuilder
    private var toolbarContent: some ToolbarContent {
        if model.section == .live {
            ToolbarItem(placement: .navigation) { statusCapsule }

            if model.lessonFinished {
                ToolbarItem(placement: .primaryAction) {
                    Button("课后报告", systemImage: "doc.richtext") { model.openReport() }
                        .help("查看这节课的课后报告")
                }
                ToolbarItem(placement: .primaryAction) {
                    Button("新课堂", systemImage: "plus.circle") { model.startNewLesson() }
                        .help("结束本节并启动新的后端进程开始下一节课")
                        .disabled(model.busy || model.phase != .ready)
                }
            } else {
            ToolbarItem(placement: .primaryAction) {
                Button { model.startLesson() } label: { icon("record.circle") }
                    .labelStyle(.iconOnly)
                    .help("开始上课")
                    .disabled(!canStart)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { model.togglePause() } label: {
                    icon(model.state.paused ? "play.fill" : "pause.fill")
                }
                .labelStyle(.iconOnly)
                .help(model.state.paused ? "继续录音" : "暂停录音")
                .disabled(!canPause)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { model.finishLesson() } label: { icon("stop.fill") }
                        .labelStyle(.iconOnly)
                    .help("结束课堂")
                    .disabled(!canFinish)
            }
            }
        }

        if model.section != .live {
            ToolbarItem(placement: .navigation) {
                Button("回到听课", systemImage: "house") { model.closeArchive() }
                    .help("回到听课主页")
            }
        }

        if model.isArchive {
            ToolbarItem(placement: .navigation) {
                Button("历史课堂", systemImage: "chevron.left") { model.backToHistoryList() }
                    .help("返回历史课堂列表")
            }
        }

        ToolbarSpacer(.fixed)

        if model.section == .report {
            ToolbarItemGroup(placement: .primaryAction) {
                Button("重新生成", systemImage: "arrow.triangle.2.circlepath") { model.generateReport() }
                    .disabled(model.generatingReport || !model.canGenerateCurrentReport)
                Button("导出", systemImage: "square.and.arrow.down") { model.exportReport() }
                    .disabled((model.report?.markdown.isEmpty ?? true))
            }
        }

        ToolbarItem(placement: .primaryAction) {
            Menu {
                Button("导出笔记…") { model.exportNotes() }
                if model.archiveFile != nil || model.section == .history {
                    Button("打开录音文件所在文件夹") { model.revealRecordings() }
                        .help(model.archiveFile != nil ? "在 Finder 中选中这节课的录音文件" : "打开录音文件夹")
                }
                Divider()
                Picker("正文字号", selection: $model.fontScale) {
                    Text("标准").tag(1.0)
                    Text("较大").tag(1.15)
                    Text("大").tag(1.3)
                }
                Button("设置…") { openSettings() }
                    .keyboardShortcut(",", modifiers: [.command])
                Button("后端日志…") { showLog = true }
            } label: {
                Image(systemName: "ellipsis")
            }
            .menuIndicator(.hidden)
            .labelStyle(.iconOnly)
            .help("更多")
        }
    }

    /// 工具栏由系统统一控制按钮尺寸和玻璃背景。
    private func icon(_ name: String) -> some View {
        Image(systemName: name)
    }

    private var statusCapsule: some View {
        HStack(spacing: 8) {
            Circle().fill(dotColor).frame(width: 7, height: 7)
                .shadow(color: dotColor.opacity(0.45), radius: 3)
            Text(statusLabel).font(.system(size: 12, weight: .medium))
            Text(model.state.elapsed)
                .font(.system(size: 12).monospacedDigit())
                .foregroundStyle(.secondary)
        }
        .padding(.horizontal, 4)
    }

    // MARK: 派生

    private var canStart: Bool {
        guard case .ready = model.phase else { return false }
        return !model.state.started && !model.busy
    }
    private var canPause: Bool {
        guard case .ready = model.phase else { return false }
        return model.state.status == "running" || model.state.status == "paused"
    }
    private var canFinish: Bool {
        guard case .ready = model.phase else { return false }
        return !["stopped", "finishing"].contains(model.state.status) && model.state.started
    }

    private var statusLabel: String {
        switch model.state.status {
        case "idle": "未开始"
        case "starting": "正在准备"
        case "running": "录音中"
        case "paused": "已暂停"
        case "stopped": "已结束"
        case "finishing": "正在收尾"
        case "error": "识别异常"
        default: model.phase.label
        }
    }

    private var subtitle: String {
        if model.isArchive { return model.archive?.startedAt ?? "历史课堂" }
        return model.baseURL?.absoluteString ?? model.phase.label
    }

    private var dotColor: Color {
        switch model.state.status {
        case "running": .green
        case "paused": .orange
        case "error": .red
        default: .secondary
        }
    }
}

struct LogSheet: View {
    let lines: [String]
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("后端日志").font(.headline)
                Spacer()
                Button("关闭") { dismiss() }
            }
            .padding(14)
            Divider()
            ScrollView {
                Text(lines.joined(separator: "\n"))
                    .font(.system(size: 11, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
            }
        }
    }
}
