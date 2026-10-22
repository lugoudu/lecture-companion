import SwiftUI

struct ReviewView: View {
    let model: AppModel

    var body: some View {
        Group {
            if model.activeReviews.isEmpty {
                ContentUnavailableView {
                    Label("还没有待复习的内容", systemImage: "checklist")
                } description: {
                    Text("听课的时候点「标记疑问」，问题会和课堂原句一起保存在这里。")
                }
            } else {
                List {
                    ForEach(model.activeReviews) { item in
                        ReviewRow(model: model, item: item)
                            .listRowSeparator(.visible)
                    }
                }
                .listStyle(.inset)
            }
        }
        .navigationTitle("待复习")
        .navigationSubtitle("\(model.activeReviews.filter { !$0.done }.count) 条未掌握")
    }
}

private struct ReviewRow: View {
    let model: AppModel
    let item: ReviewItem

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Toggle("已掌握", isOn: Binding(
                get: { item.done },
                set: { model.setReviewDone(item, done: $0) }
            ))
            .labelsHidden()
            .toggleStyle(.checkbox)
            .disabled(model.isArchive)

            VStack(alignment: .leading, spacing: 6) {
                Text(item.title.isEmpty ? "未命名疑问" : item.title)
                    .font(.system(size: 14, weight: .medium))
                    .strikethrough(item.done)
                    .foregroundStyle(item.done ? AnyShapeStyle(.secondary) : AnyShapeStyle(.primary))
                if !item.context.isEmpty {
                    Text(item.context)
                        .font(.system(size: 12))
                        .foregroundStyle(.secondary)
                        .lineLimit(3)
                        .textSelection(.enabled)
                }
                HStack(spacing: 14) {
                    Button("追问") { model.startTutor(item) }
                        .disabled(model.isArchive)
                        .buttonStyle(.glass)
                    if let lineId = item.lineId {
                        Button("定位原句") { model.jump(to: lineId) }
                            .buttonStyle(.plain)
                            .font(.system(size: 11.5))
                            .foregroundStyle(.secondary)
                    }
                    if let messages = item.messages, !messages.isEmpty {
                        Text("\(messages.count) 条记录")
                            .font(.system(size: 11))
                            .foregroundStyle(.tertiary)
                    }
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 6)
    }
}
