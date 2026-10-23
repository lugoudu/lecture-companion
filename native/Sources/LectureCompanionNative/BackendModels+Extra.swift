import Foundation

// MARK: - 设置

struct ProviderProfile: Codable, Hashable, Sendable {
    var baseUrl: String = ""
    var model: String = ""
    var hasKey: Bool = false

    enum CodingKeys: String, CodingKey {
        case baseUrl = "base_url"
        case model
        case hasKey = "has_key"
    }
}

struct SettingsPayload: Codable, Sendable {
    var provider: String = "glm"
    var profiles: [String: ProviderProfile] = [:]
    var llmEnabled: Bool = false
    var saveMedia: Bool = true
    var cloudDisabled: Bool = false
    /// 后端是否支持给历史课堂生成报告（新版本才有）。
    var reportArchive: Bool = false

    enum CodingKeys: String, CodingKey {
        case provider, profiles
        case llmEnabled = "llm_enabled"
        case saveMedia = "save_media"
        case cloudDisabled = "cloud_disabled"
        case reportArchive = "report_archive"
    }
}

struct SaveSettingsResponse: Decodable, Sendable {
    var settings: SettingsPayload
}

// MARK: - 历史课堂

struct SessionRow: Decodable, Identifiable, Hashable, Sendable {
    var file: String
    var startedAt: String = ""
    var lines: Int = 0
    var reviews: Int = 0
    var sessionId: String = ""

    var id: String { file }

    enum CodingKeys: String, CodingKey {
        case file, lines, reviews
        case startedAt = "started_at"
        case sessionId = "session_id"
    }
}

struct SessionDetail: Decodable, Sendable {
    var sessionId: String = ""
    var startedAt: String = ""
    var lines: [TranscriptLine] = []
    var cards: [ConceptCard] = []
    var reviews: [ReviewItem] = []
    var summary: String = ""
    var notes: [LessonNote]?
    var recordings: [LessonRecording]?

    enum CodingKeys: String, CodingKey {
        case lines, cards, reviews, summary, notes, recordings
        case sessionId = "session_id"
        case startedAt = "started_at"
    }
}

struct SessionResponse: Decodable, Sendable {
    var session: SessionDetail
}

struct SessionsResponse: Decodable, Sendable {
    var sessions: [SessionRow]
}

// MARK: - 追问

struct ReviewMessage: Codable, Hashable, Sendable, Identifiable {
    var role: String
    var content: String
    var id: String { role + content.prefix(24) }
}

// MARK: - 课后报告

struct ReportPayload: Codable, Hashable, Sendable {
    var markdown: String = ""
    var status: String = "idle"
    var generatedAt: String = ""
    var model: String = ""
    var error: String = ""
    /// 历史课堂只读：网页据此隐藏「生成/重试」。
    var archived: Bool = false
    /// 历史课堂是否允许生成（后端支持且当前不在生成中）。
    var canGenerate: Bool = false
    /// 每次重新加载都递增，用来把相同的状态再推一次（避免网页停留在乐观状态）。
    var token: Int = 0

    enum CodingKeys: String, CodingKey {
        case markdown, status, model, error, archived, canGenerate, token
        case generatedAt = "generated_at"
    }

    init(markdown: String = "", status: String = "idle", generatedAt: String = "",
         model: String = "", error: String = "", archived: Bool = false,
         canGenerate: Bool = false, token: Int = 0) {
        self.markdown = markdown
        self.status = status
        self.generatedAt = generatedAt
        self.model = model
        self.error = error
        self.archived = archived
        self.canGenerate = canGenerate
        self.token = token
    }

    /// 服务端只给 markdown/status/generated_at/model/error；
    /// archived 与 token 是客户端字段，必须允许缺失。
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        markdown = try c.decodeIfPresent(String.self, forKey: .markdown) ?? ""
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? "idle"
        generatedAt = try c.decodeIfPresent(String.self, forKey: .generatedAt) ?? ""
        model = try c.decodeIfPresent(String.self, forKey: .model) ?? ""
        error = try c.decodeIfPresent(String.self, forKey: .error) ?? ""
        archived = try c.decodeIfPresent(Bool.self, forKey: .archived) ?? false
        canGenerate = try c.decodeIfPresent(Bool.self, forKey: .canGenerate) ?? false
        token = try c.decodeIfPresent(Int.self, forKey: .token) ?? 0
    }
}

struct ReportResponse: Decodable, Sendable {
    var report: ReportPayload?
}
