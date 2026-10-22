import SwiftUI

struct TutorSheet: View {
    let model: AppModel
    let review: ReviewItem

    @State private var draft = ""
    @Environment(\.dismiss) private var dismiss

    private var current: ReviewItem {
        model.activeReviews.first { $0.id == review.id } ?? review
    }

    private var messages: [ReviewMessage] { current.messages ?? [] }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(current.title.isEmpty ? "这里还没懂" : current.title)
                        .font(.system(size: 15, weight: .semibold))
                    if !current.context.isEmpty {
                        Text(current.context)
                            .font(.system(size: 11.5))
                            .foregroundStyle(.secondary)
                            .lineLimit(2)
                    }
                }
                Spacer()
                Button("关闭") { dismiss() }
                    .keyboardShortcut(.cancelAction)
            }
            .padding(16)

            Divider()

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    if messages.isEmpty {
                        Text("从这个问题开始，问到理解为止。")
                            .font(.system(size: 12))
                            .foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .center)
                            .padding(.top, 40)
                    }
                    ForEach(messages) { message in
                        VStack(alignment: .leading, spacing: 5) {
                            Text(message.role == "user" ? "你的问题" : "助教解释")
                                .font(.system(size: 10, weight: .medium))
                                .foregroundStyle(.secondary)
                            Text(message.content)
                                .font(.system(size: 13))
                                .lineSpacing(4)
                                .textSelection(.enabled)
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(message.role == "user"
                                            ? AnyShapeStyle(Color(nsColor: .controlBackgroundColor))
                                            : AnyShapeStyle(.clear),
                                            in: RoundedRectangle(cornerRadius: 10))
                        }
                    }
                }
                .padding(16)
            }

            Divider()

            VStack(spacing: 10) {
                HStack(spacing: 8) {
                    ForEach(quickQuestions, id: \.self) { question in
                        Button(question) {
                            draft = question
                            model.ask(question)
                        }
                        .buttonStyle(.glass)
                        .controlSize(.small)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)

                HStack(spacing: 8) {
                    TextField("哪里卡住了？用自己的话问…", text: $draft, axis: .vertical)
                        .textFieldStyle(.roundedBorder)
                        .lineLimit(1...3)
                        .onSubmit(send)
                    Button("发送") { send() }
                        .buttonStyle(.glassProminent)
                        .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding(16)
        }
        .frame(width: 580, height: 540)
    }

    private var quickQuestions: [String] {
        ["更简单一点", "举个例子", "解释公式", "联系前文"]
    }

    private func send() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        draft = ""
        model.ask(text)
    }
}
