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
    /// 术语卡数量与报告状态：合并前的选择判断依赖它们。
    /// 旧后端不返回时按默认值解码，绝不让整个历史列表解码失败。
    var cards: Int = 0
    var report: String = "idle"
    var sessionId: String = ""
    /// 该课录音文件数与字节数。旧后端不返回这两个 key，
    /// 必须 Optional 让合成解码走 decodeIfPresent，否则整个列表会解码失败。
    var recordingsCount: Int?
    var recordingsBytes: Int?

    var id: String { file }

    enum CodingKeys: String, CodingKey {
        case file, lines, reviews, cards, report
        case startedAt = "started_at"
        case sessionId = "session_id"
        case recordingsCount = "recordings_count"
        case recordingsBytes = "recordings_bytes"
    }

    init(file: String, startedAt: String = "", lines: Int = 0, reviews: Int = 0,
         cards: Int = 0, report: String = "idle", sessionId: String = "",
         recordingsCount: Int? = nil, recordingsBytes: Int? = nil) {
        self.file = file
        self.startedAt = startedAt
        self.lines = lines
        self.reviews = reviews
        self.cards = cards
        self.report = report
        self.sessionId = sessionId
        self.recordingsCount = recordingsCount
        self.recordingsBytes = recordingsBytes
    }

    /// 照 ReportPayload 的兼容先例：所有非关键 key 缺失时取默认值，
    /// 只有 file 仍是必需字段。
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        file = try c.decode(String.self, forKey: .file)
        startedAt = try c.decodeIfPresent(String.self, forKey: .startedAt) ?? ""
        lines = try c.decodeIfPresent(Int.self, forKey: .lines) ?? 0
        reviews = try c.decodeIfPresent(Int.self, forKey: .reviews) ?? 0
        cards = try c.decodeIfPresent(Int.self, forKey: .cards) ?? 0
        report = try c.decodeIfPresent(String.self, forKey: .report) ?? "idle"
        sessionId = try c.decodeIfPresent(String.self, forKey: .sessionId) ?? ""
        recordingsCount = try c.decodeIfPresent(Int.self, forKey: .recordingsCount)
        recordingsBytes = try c.decodeIfPresent(Int.self, forKey: .recordingsBytes)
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
    /// 全部在档课堂录音的字节合计；旧后端缺失该 key 时为 nil。
    var totalBytes: Int?

    enum CodingKeys: String, CodingKey {
        case sessions
        case totalBytes = "total_bytes"
    }
}

/// sessions() 的传链载体：行数据 + 顶层总占用一起交给 AppModel。
struct SessionsListing: Sendable {
    var rows: [SessionRow]
    var totalBytes: Int?
}

/// 字节数 → “40 MB / 1.2 GB” 这类文件占用文案（countStyle=.file）。
enum DiskUsageFormat {
    static func text(_ bytes: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .file)
    }
}

// MARK: - 追问

struct ReviewMessage: Codable, Hashable, Sendable, Identifiable {
    var role: String
    var content: String
    var id: String { role + content.prefix(24) }
}

// MARK: - 课后报告

/// 报告分段生成进度。GET /report 不携带它；它由原生端轮询 /jobs 时读到后
/// 作为客户端字段推给网页（与 archived/canGenerate/token 同类）。
struct ReportProgress: Codable, Hashable, Sendable {
    var done: Int = 0
    var total: Int = 0
}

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
    /// 分段进度：仅生成中由原生端填写；服务端载荷缺失时为 nil。
    var progress: ReportProgress?

    enum CodingKeys: String, CodingKey {
        case markdown, status, model, error, archived, canGenerate, token, progress
        case generatedAt = "generated_at"
    }

    init(markdown: String = "", status: String = "idle", generatedAt: String = "",
         model: String = "", error: String = "", archived: Bool = false,
         canGenerate: Bool = false, token: Int = 0, progress: ReportProgress? = nil) {
        self.markdown = markdown
        self.status = status
        self.generatedAt = generatedAt
        self.model = model
        self.error = error
        self.archived = archived
        self.canGenerate = canGenerate
        self.token = token
        self.progress = progress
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
        progress = try c.decodeIfPresent(ReportProgress.self, forKey: .progress)
    }
}

struct ReportResponse: Decodable, Sendable {
    var report: ReportPayload?
}
