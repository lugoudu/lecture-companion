import Foundation

// MARK: - 后端 stdout 事件

struct ReadyEvent: Decodable, Sendable {
    var event: String
    var service: String
    var apiVersion: Int
    var backendVersion: String
    var pid: Int32
    var sessionId: String
    var baseUrl: String
    var dataDir: String
    var ready: Bool
    var demo: Bool
    var capabilities: [String]

    enum CodingKeys: String, CodingKey {
        case event, service, pid, ready, demo, capabilities
        case apiVersion = "api_version"
        case backendVersion = "backend_version"
        case sessionId = "session_id"
        case baseUrl = "base_url"
        case dataDir = "data_dir"
    }
}

struct StoppedEvent: Decodable, Sendable {
    var event: String
    var sessionId: String
    var safeToExit: Bool

    enum CodingKeys: String, CodingKey {
        case event
        case sessionId = "session_id"
        case safeToExit = "safe_to_exit"
    }
}

struct BackendEvent: Decodable, Sendable {
    var event: String
    var message: String?

    enum CodingKeys: String, CodingKey { case event, message }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        event = (try? c.decode(String.self, forKey: .event)) ?? ""
        message = try? c.decode(String.self, forKey: .message)
    }
}

// MARK: - 状态快照

struct BackendState: Decodable, Sendable {
    var status: String = "idle"
    var started: Bool = false
    var elapsed: String = "00:00"
    var partial: String = ""
    var inRms: Double = 0
    var paused: Bool = false
    var saveOn: Bool = true
    var llmOn: Bool = false
    var provider: String = ""
    var aiStatus: String = ""
    var summaryStatus: String = "idle"
    var noteFile: String = ""
    var sessionTs: String = ""
    var startedAt: String = ""
    var lineCount: Int = 0
    var cardCount: Int = 0
    var reviewCount: Int = 0

    enum CodingKeys: String, CodingKey {
        case status, started, elapsed, partial, paused, provider
        case inRms = "in_rms"
        case saveOn = "save_on"
        case llmOn = "llm_on"
        case aiStatus = "ai_status"
        case summaryStatus = "summary_status"
        case noteFile = "note_file"
        case sessionTs = "session_ts"
        case startedAt = "started_at"
        case lineCount = "line_count"
        case cardCount = "card_count"
        case reviewCount = "review_count"
    }
}

struct TranscriptLine: Codable, Identifiable, Hashable, Sendable {
    var id: Int
    var t: String
    var text: String
    var locked: Bool?
    var provisional: Bool?
    var firstPassText: String?
    var revisions: [LineRevision]?
    var audio: [AudioSpan]?
    // 合并课堂的行级来源（最初课堂 stem；普通课堂后端不下发，保持 nil）。
    var source: String?
    enum CodingKeys: String, CodingKey {
        case id, t, text, locked, provisional, revisions, audio, source
        case firstPassText = "first_pass_text"
    }
}
struct LineRevision: Codable, Hashable, Sendable { var text: String; var at: String }
struct AudioSpan: Codable, Hashable, Sendable {
    var file: String; var start: Double; var end: Double
    var approximate: Bool?; var url: String?
    // 合并课堂 span 的录音来源课堂 stem（回放定位与来源展示的事实来源）。
    var sourceSession: String?
    enum CodingKeys: String, CodingKey {
        case file, start, end, approximate, url
        case sourceSession = "source_session"
    }
}
struct LessonNote: Codable, Identifiable, Hashable, Sendable {
    var id: String; var lineId: Int?; var text: String
    enum CodingKeys: String, CodingKey { case id, text; case lineId = "line_id" }
}
struct LessonRecording: Codable, Hashable, Sendable {
    var file: String; var duration: Double; var url: String
}

struct ConceptCard: Codable, Identifiable, Hashable, Sendable {
    var id: Int
    var term: String = ""
    var ex: String = ""
    var why: String?
    var src: String = ""
    var t: String = ""
    var lineId: Int?
    var context: String?

    enum CodingKeys: String, CodingKey {
        case id, term, ex, why, src, t, context
        case lineId = "line_id"
    }
}

struct ReviewResponse: Decodable, Sendable {
    var review: ReviewItem
}

struct ReviewItem: Codable, Identifiable, Hashable, Sendable {
    var id: String
    var title: String = ""
    var context: String = ""
    var done: Bool = false
    var t: String = ""
    var lineId: Int?
    var explanation: String = ""
    var background: String = ""
    var messages: [ReviewMessage]?

    enum CodingKeys: String, CodingKey {
        case id, title, context, done, t, explanation, background, messages
        case lineId = "line_id"
    }
}

struct StateDelta: Decodable, Sendable {
    var apiVersion: Int = 1
    var sessionId: String
    var reset: Bool
    var state: BackendState
    var lines: [TranscriptLine]
    var updatedLines: [TranscriptLine]?
    var removedLines: [Int]?
    var notes: [LessonNote]?
    var nextLine: Int
    var hasMore: Bool
    var revision: Int
    var cards: [ConceptCard]?
    var reviews: [ReviewItem]?
    var report: ReportPayload?

    enum CodingKeys: String, CodingKey {
        case reset, state, lines, revision, cards, reviews, report
        case updatedLines = "updated_lines"
        case removedLines = "removed_lines"
        case notes
        case sessionId = "session_id"
        case nextLine = "next_line"
        case hasMore = "has_more"
        case apiVersion = "api_version"
    }
}

/// 分段生成进度（jobs 的可选字段）：报告按 5500 字分段并行，done/total 随段完成
/// 实时更新。旧后端无该 key，Optional 解码为 nil，不破坏既有轮询。
struct JobProgress: Decodable, Sendable {
    var done: Int
    var total: Int
}

struct JobStatus: Decodable, Sendable {
    var jobId: String
    var kind: String?
    var status: String
    var result: JSONValue?
    var error: String?
    var progress: JobProgress?

    enum CodingKeys: String, CodingKey { case jobId = "job_id", kind, status, result, error, progress }
}

struct SettingsSummary: Decodable, Sendable {
    var provider: String = ""
    var llmEnabled: Bool = false
    var saveMedia: Bool = true
    var cloudDisabled: Bool = false

    enum CodingKeys: String, CodingKey {
        case provider
        case llmEnabled = "llm_enabled"
        case saveMedia = "save_media"
        case cloudDisabled = "cloud_disabled"
    }
}

// MARK: - 弱类型 JSON（job.result 形态不固定）

enum JSONValue: Decodable, Sendable, Equatable {
    case string(String)
    case number(Double)
    case bool(Bool)
    case object([String: JSONValue])
    case array([JSONValue])
    case null

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null; return }
        if let v = try? c.decode(Bool.self) { self = .bool(v); return }
        if let v = try? c.decode(Double.self) { self = .number(v); return }
        if let v = try? c.decode(String.self) { self = .string(v); return }
        if let v = try? c.decode([String: JSONValue].self) { self = .object(v); return }
        if let v = try? c.decode([JSONValue].self) { self = .array(v); return }
        self = .null
    }

    var stringValue: String? {
        if case .string(let s) = self { return s }
        return nil
    }

    var objectValue: [String: JSONValue]? {
        if case .object(let o) = self { return o }
        return nil
    }
}

// MARK: - 顶层错误

struct APIErrorPayload: Decodable, Sendable {
    struct Detail: Decodable, Sendable {
        var code: String
        var message: String
    }
    var ok: Bool
    var error: Detail
}

struct BackendFailure: LocalizedError {
    var message: String
    var code: String = ""
    var errorDescription: String? { message }
}
