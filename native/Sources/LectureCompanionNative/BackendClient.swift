import Foundation

struct StartResponse: Decodable, Sendable { var started: Bool; var already: Bool }
struct OKResponse: Decodable, Sendable { var ok: Bool }
struct PauseResponse: Decodable, Sendable { var paused: Bool }
struct JobCreated: Decodable, Sendable {
    var jobId: String
    enum CodingKeys: String, CodingKey { case jobId = "job_id" }
}

/// 本机后端的薄客户端。所有请求都带超时；POST 使用 Idempotency-Key。
struct BackendClient: Sendable {
    let baseURL: URL

    private let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 6
        config.timeoutIntervalForResource = 20
        config.waitsForConnectivity = false
        config.httpMaximumConnectionsPerHost = 2
        return URLSession(configuration: config)
    }()

    // MARK: 查询

    func state(sessionId: String?, afterLine: Int, revision: Int, limit: Int = 200) async throws -> StateDelta {
        var comps = URLComponents(url: baseURL.appending(path: "/api/v1/state"),
                                  resolvingAgainstBaseURL: false)!
        var items = [
            URLQueryItem(name: "after_line", value: String(afterLine)),
            URLQueryItem(name: "revision", value: String(revision)),
            URLQueryItem(name: "limit", value: String(limit)),
        ]
        if let sessionId { items.append(URLQueryItem(name: "session_id", value: sessionId)) }
        comps.queryItems = items
        return try await get(comps.url!)
    }

    func status() async throws -> BackendState {
        struct Wrapper: Decodable, Sendable { var state: BackendState }
        let wrapper: Wrapper = try await getObject(baseURL.appending(path: "/api/v1/status"))
        return wrapper.state
    }

    func job(id: String) async throws -> JobStatus {
        var comps = URLComponents(url: baseURL.appending(path: "/api/v1/jobs"),
                                  resolvingAgainstBaseURL: false)!
        comps.queryItems = [URLQueryItem(name: "id", value: id)]
        return try await get(comps.url!)
    }

    func health() async throws -> [String: JSONValue] {
        try await get(baseURL.appending(path: "/health"))
    }

    // MARK: 命令

    @discardableResult
    func start() async throws -> StartResponse {
        try await post("/api/v1/start")
    }

    @discardableResult
    func pause() async throws -> PauseResponse {
        try await post("/api/v1/pause")
    }

    @discardableResult
    func resume() async throws -> PauseResponse {
        try await post("/api/v1/resume")
    }

    @discardableResult
    func finish(summarize: Bool = true) async throws -> JobCreated {
        try await post("/api/v1/finish", body: ["summarize": summarize])
    }

    @discardableResult
    func shutdown(summarize: Bool = true) async throws -> JobCreated {
        try await post("/api/v1/shutdown", body: ["summarize": summarize])
    }

    @discardableResult
    func review(lineId: Int? = nil) async throws -> ReviewResponse {
        var body: [String: Any] = [:]
        if let lineId { body["line_id"] = lineId }
        return try await post("/api/v1/review", body: body)
    }


    // MARK: 课后报告

    func report(file: String? = nil) async throws -> ReportPayload? {
        var url = baseURL.appending(path: "/api/v1/report")
        if let file {
            var comps = URLComponents(url: url, resolvingAgainstBaseURL: false)!
            comps.queryItems = [URLQueryItem(name: "file", value: file)]
            url = comps.url!
        }
        let response: ReportResponse = try await get(url)
        return response.report
    }

    @discardableResult
    func generateReport(regenerate: Bool = true, file: String? = nil) async throws -> JobCreated {
        var body: [String: Any] = ["regenerate": regenerate]
        if let file { body["file"] = file }
        return try await post("/api/v1/report", body: body)
    }

    // MARK: 设置 / 历史 / 追问

    func settings() async throws -> SettingsPayload {
        try await get(baseURL.appending(path: "/api/v1/settings"))
    }

    /// 写入设置。响应体结构在不同后端版本里不一致，这里只校验 ok，
    /// 需要最新状态时由调用方再 GET 一次。
    func saveSettings(provider: String, baseUrl: String, model: String,
                      apiKey: String, on: Bool) async throws {
        var body: [String: Any] = ["provider": provider, "base_url": baseUrl,
                                   "model": model, "on": on]
        if !apiKey.isEmpty { body["api_key"] = apiKey }
        let _: OKResponse = try await post("/api/v1/settings", body: body)
    }

    func saveRecording(_ on: Bool) async throws {
        let _: OKResponse = try await post("/api/v1/save", body: ["on": on])
    }

    func testSettings(provider: String, baseUrl: String, model: String,
                      apiKey: String) async throws -> JobCreated {
        var body: [String: Any] = ["provider": provider, "base_url": baseUrl, "model": model]
        if !apiKey.isEmpty { body["api_key"] = apiKey }
        return try await post("/api/v1/settings/test", body: body)
    }

    func sessions() async throws -> SessionsListing {
        let response: SessionsResponse = try await get(baseURL.appending(path: "/api/v1/sessions"))
        return SessionsListing(rows: response.sessions, totalBytes: response.totalBytes)
    }

    /// 把多节历史课堂在后端合并成一个全新会话；返回新会话的 file（stem）。
    struct MergeResponse: Decodable, Sendable { var file: String }

    @discardableResult
    func mergeSessions(_ files: [String]) async throws -> MergeResponse {
        try await post("/api/v1/sessions/merge", body: ["files": files])
    }

    func session(file: String) async throws -> SessionDetail {
        var comps = URLComponents(url: baseURL.appending(path: "/api/v1/session"),
                                  resolvingAgainstBaseURL: false)!
        comps.queryItems = [URLQueryItem(name: "file", value: file)]
        let response: SessionResponse = try await get(comps.url!)
        return response.session
    }

    func notesMarkdown(file: String?) async throws -> String {
        var url = baseURL.appending(path: "/api/v1/notes.md")
        if let file {
            var comps = URLComponents(url: url, resolvingAgainstBaseURL: false)!
            comps.queryItems = [URLQueryItem(name: "file", value: file)]
            url = comps.url!
        }
        let (data, response) = try await session.data(for: URLRequest(url: url))
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw BackendFailure(message: "导出失败")
        }
        return String(data: data, encoding: .utf8) ?? ""
    }

    @discardableResult
    func reviewUpdate(id: String, done: Bool) async throws -> OKResponse {
        try await post("/api/v1/review/update", body: ["id": id, "done": done])
    }

    @discardableResult
    func ask(reviewId: String, question: String) async throws -> JobCreated {
        try await post("/api/v1/ask", body: ["review_id": reviewId, "question": question])
    }

    func edit(path: String, data: Data) async throws {
        var request = URLRequest(url: baseURL.appending(path: "/api/v1/" + path))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(UUID().uuidString, forHTTPHeaderField: "Idempotency-Key")
        request.httpBody = data
        let _: OKResponse = try await perform(request)
    }

    // MARK: 传输

    private func get<T: Decodable>(_ url: URL) async throws -> T {
        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        return try await perform(request)
    }

    private func getObject<T: Decodable>(_ url: URL) async throws -> T {
        try await get(url)
    }

    private func post<T: Decodable>(_ path: String, body: [String: Any] = [:]) async throws -> T {
        var request = URLRequest(url: baseURL.appending(path: path))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(UUID().uuidString, forHTTPHeaderField: "Idempotency-Key")
        request.httpBody = try JSONSerialization.data(withJSONObject: body)
        return try await perform(request)
    }

    private func perform<T: Decodable>(_ request: URLRequest) async throws -> T {
        let (data, response) = try await session.data(for: request)
        let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
        if statusCode >= 400 {
            if let payload = try? JSONDecoder().decode(APIErrorPayload.self, from: data) {
                throw BackendFailure(message: payload.error.message, code: payload.error.code)
            }
            throw BackendFailure(message: "后端返回 HTTP \(statusCode)", code: "http_\(statusCode)")
        }
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            let snippet = String(data: data.prefix(160), encoding: .utf8) ?? "<二进制>"
            throw BackendFailure(message: "解析响应失败（\(request.url?.path ?? "?") HTTP \(statusCode)）：\(error.localizedDescription)；响应：\(snippet)",
                                 code: "decode")
        }
    }
}
