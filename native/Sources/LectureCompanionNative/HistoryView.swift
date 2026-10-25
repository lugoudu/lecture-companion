import SwiftUI

struct HistoryView: View {
    let model: AppModel

    @State private var selection: Set<String> = []
    @State private var renaming: SessionRow?
    @State private var draft = ""
    @State private var deleting: SessionRow?
    @State private var deleteMediaToo = false
    @State private var merging = false

    /// 按列表顺序排列的所选课堂。
    private var selectedRows: [SessionRow] {
        model.sessions.filter { selection.contains($0.file) }
    }

    /// 重命名/删除仍按“只选了一节”处理。
    private var selected: SessionRow? {
        guard selection.count == 1 else { return nil }
        return selectedRows.first
    }

    private var subtitle: String {
        var text = "最近 \(model.sessions.count) 节"
        if let total = model.sessionsTotalBytes, total > 0 {
            text += " · 录音合计 " + DiskUsageFormat.text(total)
        }
        return text
    }

    var body: some View {
        Group {
            if model.loadingSessions && model.sessions.isEmpty {
                ProgressView("正在读取历史课堂…")
            } else if model.sessions.isEmpty {
                ContentUnavailableView {
                    Label("还没有历史课堂", systemImage: "clock.arrow.circlepath")
                } description: {
                    Text("结束一节课并保存后，会出现在这里。")
                }
            } else {
                List(model.sessions, selection: $selection) { row in
                    rowView(row).tag(row.file)
                }
                .listStyle(.inset)
            }
        }
        .navigationTitle("历史课堂")
        .navigationSubtitle(subtitle)
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                Button("合并为一节课", systemImage: "arrow.triangle.merge") {
                    merging = true
                }
                .disabled(selection.count < 2)

                Button("重命名", systemImage: "pencil") {
                    if let row = selected {
                        draft = model.sessionTitles[row.file] ?? ""
                        renaming = row
                    }
                }
                .disabled(selected == nil)

                Button("删除", systemImage: "trash") {
                    deleteMediaToo = false
                    deleting = selected
                }
                .disabled(selected == nil)
            }
        }
        .alert("重命名课堂", isPresented: Binding(
            get: { renaming != nil },
            set: { if !$0 { renaming = nil } }
        )) {
            TextField("课堂名称", text: $draft)
            Button("取消", role: .cancel) { renaming = nil }
            Button("保存") {
                if let row = renaming { model.renameSession(row, to: draft) }
                renaming = nil
            }
        } message: {
            Text("留空则恢复按时间显示。名称只影响列表展示，不改动课堂记录本身。")
        }
        .confirmationDialog("永久删除这节课堂？", isPresented: Binding(
            get: { deleting != nil },
            set: { if !$0 { deleting = nil } }
        ), presenting: deleting) { row in
            Toggle("同时删除录音", isOn: $deleteMediaToo)
            Button(deleteMediaToo ? "删除（含录音）" : "删除", role: .destructive) {
                model.deleteSession(row, media: deleteMediaToo)
                selection.remove(row.file)
                deleting = nil
            }
            Button("取消", role: .cancel) { deleting = nil }
        } message: { row in
            Text(deleteMessage(for: row))
        }
        .confirmationDialog("合并所选课堂？", isPresented: Binding(
            get: { merging },
            set: { if !$0 { merging = false } }
        )) {
            Button("合并 \(selection.count) 节课堂", role: .destructive) {
                let files = selectedRows.map(\.file)
                merging = false
                if files.count >= 2 {
                    selection = []
                    model.mergeSessions(files)
                }
            }
            Button("取消", role: .cancel) { merging = false }
        } message: {
            Text(mergeMessage)
        }
    }

    /// 合并确认：逐节列出名称与体量，并说明源课堂保持不变。
    private var mergeMessage: String {
        let items = selectedRows.map { row in
            var line = "· " + model.displayName(for: row) + "：" + String(row.lines) + " 段转写"
            if row.cards > 0 { line += "、" + String(row.cards) + " 张卡片" }
            return line
        }.joined(separator: "\n")
        return items + "\n\n将按上课时间先后拼成一节全新课堂；所选原始课堂全部保留，录音回放取决于原录音文件仍在。"
    }

    /// 删除确认文案按事实枚举清单：默认只删课堂记录 JSON（内含课后报告、
    /// 复习记录与追问对话，一并删除），录音/笔记/转写稿保留；
    /// 大小来自后端 recordings_bytes，旧后端缺字段时如实标注“大小未知”。
    private func deleteMessage(for row: SessionRow) -> String {
        let mediaLabel: String
        if let bytes = row.recordingsBytes, bytes > 0 {
            mediaLabel = "录音 " + DiskUsageFormat.text(bytes)
        } else {
            mediaLabel = "录音（大小未知）"
        }
        if deleteMediaToo {
            return "将删除：课堂记录 JSON（含课后报告、复习记录与追问对话）、\(mediaLabel)。\n将保留：笔记、转写稿。删除后无法恢复。"
        }
        return "将删除：课堂记录 JSON（含课后报告、复习记录与追问对话）。\n将保留：\(mediaLabel)、笔记、转写稿。"
    }

    private func rowView(_ row: SessionRow) -> some View {
        HStack(spacing: 12) {
            Image(systemName: "doc.text").foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(model.displayName(for: row)).font(.system(size: 13))
                Text(rowDetail(row))
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
            }
            Spacer()
            if let bytes = row.recordingsBytes, bytes > 0 {
                Text(DiskUsageFormat.text(bytes))
                    .font(.system(size: 11))
                    .foregroundStyle(.tertiary)
            }
            Image(systemName: "chevron.right")
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(.tertiary)
        }
        .padding(.vertical, 4)
        .contentShape(Rectangle())
        .onTapGesture(count: 2) { model.openArchive(row) }
        .contextMenu {
            Button("打开") { model.openArchive(row) }
            Divider()
            Button("重命名…") {
                draft = model.sessionTitles[row.file] ?? ""
                renaming = row
            }
            Button("删除…", role: .destructive) {
                deleteMediaToo = false
                deleting = row
            }
        }
    }

    /// 行副标题：段数/卡片/复习之外，报告状态只在有意义时标注（旧后端缺字段显示 idle 分支）。
    private func rowDetail(_ row: SessionRow) -> String {
        var text = "\(row.lines) 段转写 · \(row.cards) 张卡片 · \(row.reviews) 条复习"
        switch row.report {
        case "done": text += " · 报告已生成"
        case "running": text += " · 报告生成中"
        case "error": text += " · 报告失败"
        default: break
        }
        return text
    }
}
