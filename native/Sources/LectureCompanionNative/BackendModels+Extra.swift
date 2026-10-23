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

    enum CodingKeys: String, CodingKey {
        case provider, profiles
        case llmEnabled = "llm_enabled"
        case saveMedia = "save_media"
        case cloudDisabled = "cloud_disabled"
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

    enum CodingKeys: String, CodingKey {
        case markdown, status, model, error
        case generatedAt = "generated_at"
    }
}

struct ReportResponse: Decodable, Sendable {
    var report: ReportPayload?
}
