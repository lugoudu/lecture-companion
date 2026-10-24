import SwiftUI

struct HistoryView: View {
    let model: AppModel

    @State private var selection: String?
    @State private var renaming: SessionRow?
    @State private var draft = ""
    @State private var deleting: SessionRow?
    @State private var deleteMediaToo = false

    private var selected: SessionRow? {
        model.sessions.first { $0.file == selection }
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
                if selection == row.file { selection = nil }
                deleting = nil
            }
            Button("取消", role: .cancel) { deleting = nil }
        } message: { row in
            Text(deleteMessage(for: row))
        }
    }

    /// 删除确认文案按事实枚举清单：默认只删课堂记录 JSON，录音/笔记/转写稿保留；
    /// 大小来自后端 recordings_bytes，旧后端缺字段时如实标注“大小未知”。
    private func deleteMessage(for row: SessionRow) -> String {
        let mediaLabel: String
        if let bytes = row.recordingsBytes, bytes > 0 {
            mediaLabel = "录音 " + DiskUsageFormat.text(bytes)
        } else {
            mediaLabel = "录音（大小未知）"
        }
        if deleteMediaToo {
            return "将删除：课堂记录 JSON、\(mediaLabel)。\n将保留：笔记、转写稿。删除后无法恢复。"
        }
        return "将删除：课堂记录 JSON。\n将保留：\(mediaLabel)、笔记、转写稿。"
    }

    private func rowView(_ row: SessionRow) -> some View {
        HStack(spacing: 12) {
            Image(systemName: "doc.text").foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(model.displayName(for: row)).font(.system(size: 13))
                Text("\(row.lines) 段转写 · \(row.reviews) 条复习")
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
}
