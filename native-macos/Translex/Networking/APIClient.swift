import Foundation

enum APIError: LocalizedError {
    case httpStatus(Int, String, String?)
    case network(String)
    case invalidResponse

    var errorDescription: String? {
        switch self {
        case .httpStatus(let code, let msg, _): return msg.isEmpty ? "请求失败（HTTP \(code)）" : msg
        case .network(let m): return "本地服务连接异常：\(m)"
        case .invalidResponse: return "本地服务响应格式异常"
        }
    }
}

struct SentenceUpdateResult: Decodable {
    let sentenceId: String?
    let finalTranslation: String?
    let revision: Int?

    enum CodingKeys: String, CodingKey {
        case finalTranslation = "final_translation"
        case revision
        case sentenceId = "sentence_id"
    }
}

struct GroupEditResult: Decodable {
    let groupId: String
    let translation: String

    enum CodingKeys: String, CodingKey {
        case groupId = "group_id"
        case translation
    }
}

struct FigureLabelEditResult: Decodable {
    let translation: String
}

struct HistoryListResponse: Decodable {
    let items: [HistoryEntry]
}

struct ProbeResult: Decodable {
    let ok: Bool
    let reachable: Bool?
    let modelPresent: Bool?
    let models: [String]?
    let model: String?
    let message: String?

    enum CodingKeys: String, CodingKey {
        case ok, reachable, models, model, message
        case modelPresent = "model_present"
    }
}

struct ModelTestResult: Decodable {
    let ok: Bool
    let message: String?
    let sampleZh: String?
    let latencyMs: Double?

    enum CodingKeys: String, CodingKey {
        case ok, message
        case sampleZh = "sample_zh"
        case latencyMs = "latency_ms"
    }
}

struct SettingsEnvelope: Decodable {
    let settings: SettingsModelWrapper
    let app: AppInfoBlock

    struct SettingsModelWrapper: Decodable {
        let model: ModelConfigBlock
    }

    struct ModelConfigBlock: Decodable {
        let provider: String?
        let externalBaseUrl: String?
        let externalModel: String?
        let externalApiKeySet: Bool?
        let modelKey: String?
        let maxConcurrency: Int?
        let batchSentences: Int?
        let nmtBeamSize: Int?
        let nmtAutoDownload: Bool?

        enum CodingKeys: String, CodingKey {
            case provider
            case externalBaseUrl = "external_base_url"
            case externalModel = "external_model"
            case externalApiKeySet = "external_api_key_set"
            case modelKey = "model_key"
            case maxConcurrency = "max_concurrency"
            case batchSentences = "batch_sentences"
            case nmtBeamSize = "nmt_beam_size"
            case nmtAutoDownload = "nmt_auto_download"
        }
    }

    struct AppInfoBlock: Decodable {
        let dataDir: String?
        let onboardingCompleted: Bool?
        let supportsLlama: Bool?
        let arch: String?

        enum CodingKeys: String, CodingKey {
            case dataDir = "data_dir"
            case onboardingCompleted = "onboarding_completed"
            case supportsLlama = "supports_llama"
            case arch
        }
    }
}

final class APIClient: @unchecked Sendable {
    let baseURL: URL
    let session: URLSession
    private let decoder = JSONDecoder()

    init(baseURL: URL, session: URLSession? = nil) {
        self.baseURL = baseURL
        if let session {
            self.session = session
        } else {
            let cfg = URLSessionConfiguration.ephemeral
            cfg.timeoutIntervalForRequest = 180
            cfg.timeoutIntervalForResource = 600
            cfg.httpMaximumConnectionsPerHost = 12
            cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
            self.session = URLSession(configuration: cfg)
        }
    }

    func url(_ path: String, query: [URLQueryItem] = []) -> URL {
        let clean = path.hasPrefix("/") ? String(path.dropFirst()) : path
        var comps = URLComponents(url: baseURL.appendingPathComponent(clean), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { comps.queryItems = query }
        return comps.url!
    }

    private func buildRequest(_ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil, timeout: TimeInterval = 180) -> URLRequest {
        var req = URLRequest(url: url(path, query: query), timeoutInterval: timeout)
        req.httpMethod = method
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        req.setValue("TranslexNative/1.0", forHTTPHeaderField: "X-Requested-With")
        if let body {
            req.httpBody = body
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return req
    }

    private func check(_ data: Data, _ resp: URLResponse) throws {
        guard let http = resp as? HTTPURLResponse else { throw APIError.invalidResponse }
        if !(200..<300).contains(http.statusCode) {
            var msg = "请求失败（HTTP \(http.statusCode)）"
            var code: String? = nil
            if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                if let d = obj["detail"] as? String { msg = d }
                code = obj["code"] as? String
            } else if let s = String(data: data, encoding: .utf8), !s.isEmpty {
                msg = String(s.prefix(200))
            }
            throw APIError.httpStatus(http.statusCode, msg, code)
        }
    }

    func getData(_ path: String, query: [URLQueryItem] = [], timeout: TimeInterval = 180) async throws -> Data {
        let (data, resp) = try await session.data(for: buildRequest("GET", path, query: query, timeout: timeout))
        try check(data, resp)
        return data
    }

    func getJSON(_ path: String, query: [URLQueryItem] = [], timeout: TimeInterval = 180) async throws -> [String: Any] {
        let data = try await getData(path, query: query, timeout: timeout)
        guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw APIError.invalidResponse
        }
        return obj
    }

    func getDecoded<T: Decodable>(_ type: T.Type, _ path: String, query: [URLQueryItem] = [], timeout: TimeInterval = 180) async throws -> T {
        let data = try await getData(path, query: query, timeout: timeout)
        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.invalidResponse
        }
    }

    func sendJSON(_ method: String, _ path: String, json: [String: Any]? = nil, query: [URLQueryItem] = [], timeout: TimeInterval = 240) async throws -> [String: Any] {
        let body: Data? = try json.map { try JSONSerialization.data(withJSONObject: $0, options: []) }
        let (data, resp) = try await session.data(for: buildRequest(method, path, query: query, body: body, timeout: timeout))
        try check(data, resp)
        if data.isEmpty { return [:] }
        return (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
    }

    func sendDecoded<T: Decodable>(_ type: T.Type, _ method: String, _ path: String, json: [String: Any] = [:], timeout: TimeInterval = 240) async throws -> T {
        let body = try JSONSerialization.data(withJSONObject: json, options: [])
        let (data, resp) = try await session.data(for: buildRequest(method, path, body: body, timeout: timeout))
        try check(data, resp)
        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.invalidResponse
        }
    }

    // MARK: - Library

    func fetchLibrarySummary() async throws -> LibrarySummary {
        LibrarySummary(json: try await getJSON("/api/library/summary"))
    }

    func fetchFolders() async throws -> [FolderItem] {
        let obj = try await getJSON("/api/folders")
        if let arr = obj["items"] {
            let d = try JSONSerialization.data(withJSONObject: arr)
            return (try? decoder.decode([FolderItem].self, from: d)) ?? []
        }
        // Fallback if endpoint returns bare array
        return []
    }

    func fetchDocuments(view: String = "all", folderId: String? = nil, search: String = "", sortBy: String = "created_at", sortOrder: String = "desc", statusFilter: String = "all", limit: Int = 200) async throws -> DocumentListResponse {
        var q = [
            URLQueryItem(name: "view", value: view),
            URLQueryItem(name: "search", value: search),
            URLQueryItem(name: "sort_by", value: sortBy),
            URLQueryItem(name: "sort_order", value: sortOrder),
            URLQueryItem(name: "status_filter", value: statusFilter),
            URLQueryItem(name: "limit", value: "\(limit)"),
            URLQueryItem(name: "offset", value: "0"),
        ]
        if let folderId { q.append(URLQueryItem(name: "folder_id", value: folderId)) }
        return try await getDecoded(DocumentListResponse.self, "/api/documents", query: q)
    }

    func createFolder(name: String) async throws {
        _ = try await sendJSON("POST", "/api/folders", json: ["name": name])
    }

    func deleteFolder(id: String) async throws {
        _ = try await sendJSON("DELETE", "/api/folders/\(id)")
    }

    func uploadPDF(fileURL: URL, folderId: String?) async throws -> DocumentItem {
        let boundary = "TranslexBoundary-\(UUID().uuidString)"
        var req = URLRequest(url: url("/api/documents/upload"), timeoutInterval: 300)
        req.httpMethod = "POST"
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        req.setValue("TranslexNative/1.0", forHTTPHeaderField: "X-Requested-With")

        var body = Data()
        if let folderId, !folderId.isEmpty {
            body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"folder_id\"\r\n\r\n\(folderId)\r\n".data(using: .utf8)!)
        }
        let filename = fileURL.lastPathComponent
        let fileData = try Data(contentsOf: fileURL, options: .mappedIfSafe)
        body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"\r\nContent-Type: application/pdf\r\n\r\n".data(using: .utf8)!)
        body.append(fileData)
        body.append("\r\n--\(boundary)--\r\n".data(using: .utf8)!)
        req.httpBody = body

        let (data, resp) = try await session.data(for: req)
        try check(data, resp)
        return try decoder.decode(DocumentItem.self, from: data)
    }

    func patchDocument(id: String, fields: [String: Any]) async throws {
        _ = try await sendJSON("PATCH", "/api/documents/\(id)", json: fields)
    }

    func trashDocument(id: String) async throws {
        _ = try await sendJSON("DELETE", "/api/documents/\(id)")
    }

    func restoreDocument(id: String) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(id)/restore")
    }

    func permanentlyDeleteDocument(id: String) async throws -> [String: Any] {
        try await sendJSON("DELETE", "/api/documents/\(id)/permanent")
    }

    func confirmCompletion(docId: String) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/confirm-completion", json: [:])
    }

    func retryTask(docId: String) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/task/retry", json: [:])
    }

    func resumeTask(docId: String) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/task/resume", json: [:])
    }

    func pauseTask(docId: String) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/task/pause", json: [:])
    }

    // MARK: - Reader

    func fetchPageMeta(docId: String, page: Int) async throws -> PageMeta {
        try await getDecoded(PageMeta.self, "/api/documents/\(docId)/pages/\(page)", query: [URLQueryItem(name: "lite", value: "1")], timeout: 240)
    }

    func fetchPDFData(endpointPath: String, query: [URLQueryItem] = [], timeout: TimeInterval = 600) async throws -> (Data, HTTPURLResponse) {
        let (data, resp) = try await session.data(for: buildRequest("GET", endpointPath, query: query, timeout: timeout))
        try check(data, resp)
        guard let http = resp as? HTTPURLResponse else { throw APIError.invalidResponse }
        return (data, http)
    }

    func fetchVectorPDFFullCached(docId: String) async throws -> Bool {
        let obj = try await getJSON("/api/documents/\(docId)/translated-vector-pdf/status", timeout: 15)
        return (obj["cached_full"] as? Bool) ?? ((obj["cached_full"] as? NSNumber)?.boolValue ?? false)
    }

    /// Render and download a single translated vector PDF page (fast per-page patch path, never cached).
    func fetchTranslatedVectorPagePDF(docId: String, page: Int, timeout: TimeInterval = 30) async throws -> Data {
        var req = buildRequest("GET", "/api/documents/\(docId)/translated-vector-page/\(page)", timeout: timeout)
        req.setValue("application/pdf", forHTTPHeaderField: "Accept")
        req.cachePolicy = .reloadIgnoringLocalCacheData
        let (data, resp) = try await session.data(for: req)
        try check(data, resp)
        return data
    }

    func switchLocalModel(modelKey: String) async throws {
        _ = try await sendJSON("POST", "/api/model/switch", json: ["model_key": modelKey], timeout: 30)
    }

    /// Download a PDF endpoint response to a local file atomically. Returns saved file URL and response ETag.
    func downloadPDFToLocal(endpointPath: String, destination: URL) async throws -> (URL, String?) {
        let req = buildRequest("GET", endpointPath, timeout: 600)
        let (tempURL, resp) = try await session.download(for: req)
        guard let http = resp as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            let code = (resp as? HTTPURLResponse)?.statusCode ?? -1
            let data = (try? Data(contentsOf: tempURL)) ?? Data()
            try? check(data, resp)
            throw APIError.httpStatus(code, "PDF 下载失败（HTTP \(code)）", nil)
        }
        let etag = http.value(forHTTPHeaderField: "ETag")
        try FileManager.default.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        if FileManager.default.fileExists(atPath: destination.path) {
            try FileManager.default.removeItem(at: destination)
        }
        try FileManager.default.moveItem(at: tempURL, to: destination)
        return (destination, etag)
    }

    func saveReadingPosition(docId: String, pageNumber: Int, scrollRatio: Double) async {
        _ = try? await sendJSON("PATCH", "/api/documents/\(docId)/reading-position", json: [
            "page_number": pageNumber,
            "scroll_ratio": max(0, min(1, scrollRatio)),
        ], timeout: 15)
    }

    // MARK: - Editing

    func saveGroup(docId: String, groupId: String, text: String) async throws -> GroupEditResult {
        try await sendDecoded(GroupEditResult.self, "PATCH", "/api/documents/\(docId)/alignments/\(groupId)", json: ["text": text])
    }

    func saveSentence(sentenceId: String, text: String, baseRevision: Int) async throws -> SentenceUpdateResult {
        try await sendDecoded(SentenceUpdateResult.self, "PATCH", "/api/sentences/\(sentenceId)", json: ["text": text, "base_revision": baseRevision])
    }

    func saveFigureLabel(docId: String, labelId: String, text: String) async throws -> FigureLabelEditResult {
        try await sendDecoded(FigureLabelEditResult.self, "PATCH", "/api/documents/\(docId)/figure-labels/\(labelId)", json: ["text": text])
    }

    func undoGroup(docId: String, groupId: String) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/alignments/\(groupId)/undo", json: [:])
    }

    func undoSentence(sentenceId: String) async throws {
        _ = try await sendJSON("POST", "/api/sentences/\(sentenceId)/undo", json: [:])
    }

    func restoreMachine(sentenceId: String) async throws {
        _ = try await sendJSON("POST", "/api/sentences/\(sentenceId)/restore-machine", json: [:])
    }

    func retranslateSentence(sentenceId: String, replaceManual: Bool = false, background: Bool = false) async throws {
        _ = try await sendJSON(
            "POST",
            "/api/sentences/\(sentenceId)/retranslate",
            json: ["replace_manual": replaceManual, "background": background],
            timeout: background ? 20 : 300
        )
    }

    func mergeSentences(docId: String, sentenceIds: [String]) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/alignments/merge", json: ["sentence_ids": sentenceIds])
    }

    func splitGroup(docId: String, groupId: String, parts: [String]) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/alignments/\(groupId)/split", json: ["parts": parts])
    }

    func resetAlignment(docId: String, groupId: String?) async throws {
        var body: [String: Any] = [:]
        if let groupId { body["group_id"] = groupId }
        _ = try await sendJSON("POST", "/api/documents/\(docId)/alignments/reset", json: body)
    }

    func fetchHistory(sentenceId: String) async throws -> [HistoryEntry] {
        try await getDecoded(HistoryListResponse.self, "/api/sentences/\(sentenceId)/history", query: [URLQueryItem(name: "limit", value: "50")]).items
    }

    func restoreHistory(sentenceId: String, historyId: String) async throws {
        _ = try await sendJSON("POST", "/api/sentences/\(sentenceId)/history/restore", json: ["history_id": historyId])
    }

    func searchDocument(docId: String, query: String) async throws -> [String: Any] {
        try await getJSON("/api/documents/\(docId)/search", query: [URLQueryItem(name: "q", value: query), URLQueryItem(name: "limit", value: "60")])
    }

    // MARK: - Model / Settings / Export

    func fetchSettingsEnvelope() async throws -> SettingsEnvelope {
        try await getDecoded(SettingsEnvelope.self, "/api/settings")
    }

    func updateModelSettings(_ patch: [String: Any], autoStopLlama: Bool = true) async throws {
        let q = autoStopLlama ? [] : [URLQueryItem(name: "auto_stop_llama", value: "false")]
        _ = try await sendJSON("PUT", "/api/settings", json: ["model": patch], query: q)
    }

    func stopOCRModel() async throws {
        _ = try await sendJSON("POST", "/api/model/ocr/stop", json: [:], timeout: 30)
    }

    func installNMTModel(autoStopLlama: Bool = true) async throws {
        let q = autoStopLlama ? [] : [URLQueryItem(name: "auto_stop_llama", value: "false")]
        _ = try await sendJSON("POST", "/api/nmt/install", json: [:], query: q, timeout: 30)
    }

    func cancelNMTInstall() async throws {
        _ = try await sendJSON("POST", "/api/nmt/cancel-install", json: [:], timeout: 15)
    }

    func fetchModelStatus() async throws -> ModelStatusSnapshot {
        ModelStatusSnapshot(json: try await getJSON("/api/model/status", timeout: 15))
    }

    func probeExternalAPI(baseURL: String, model: String, apiKey: String) async throws -> ProbeResult {
        var body: [String: Any] = ["base_url": baseURL, "model": model]
        if !apiKey.isEmpty { body["api_key"] = apiKey }
        return try await sendDecoded(ProbeResult.self, "POST", "/api/model/external-probe", json: body, timeout: 60)
    }

    func testModel() async throws -> ModelTestResult {
        try await sendDecoded(ModelTestResult.self, "POST", "/api/model/test", json: [:], timeout: 180)
    }

    func startModel() async throws {
        _ = try await sendJSON("POST", "/api/model/start", json: [:])
    }

    func stopModel() async throws {
        _ = try await sendJSON("POST", "/api/model/stop", json: [:])
    }

    func installModel(modelKey: String? = nil) async throws {
        var body: [String: Any] = [:]
        if let modelKey { body["model_key"] = modelKey }
        _ = try await sendJSON("POST", "/api/model/install", json: body, timeout: 30)
    }

    func ocrStatus() async throws -> [String: Any] {
        try await getJSON("/api/model/ocr/status", timeout: 15)
    }

    func installOCR() async throws {
        _ = try await sendJSON("POST", "/api/model/ocr/install", json: [:], timeout: 30)
    }

    func testOCR() async throws -> [String: Any] {
        try await sendJSON("POST", "/api/model/ocr/test", json: [:], timeout: 180)
    }

    func cancelOCRDownload() async throws {
        _ = try await sendJSON("POST", "/api/model/ocr/cancel-download", json: [:], timeout: 15)
    }

    func ocrRuntimeStatus() async throws -> [String: Any] {
        try await getJSON("/api/ocr/runtime/status", timeout: 15)
    }

    func installOCRRuntime() async throws {
        _ = try await sendJSON("POST", "/api/ocr/runtime/install", json: [:], timeout: 30)
    }

    func cancelOCRRuntime() async throws {
        _ = try await sendJSON("POST", "/api/ocr/runtime/cancel", json: [:], timeout: 15)
    }

    func updateTranslationSettings(_ patch: [String: Any]) async throws {
        _ = try await sendJSON("PUT", "/api/settings", json: ["translation": patch])
    }

    // MARK: - Data management & diagnostics

    func fetchStorageInfo() async throws -> [String: Any] {
        try await getJSON("/api/data/storage", timeout: 60)
    }

    func fetchBackups() async throws -> [[String: Any]] {
        let obj = try await getJSON("/api/data/backups", timeout: 60)
        return (obj["items"] as? [[String: Any]]) ?? []
    }

    func createBackup() async throws -> [String: Any] {
        try await sendJSON("POST", "/api/data/backups", json: [:], timeout: 900)
    }

    func verifyBackup(filename: String) async throws -> [String: Any] {
        try await sendJSON("POST", "/api/data/backups/verify", json: ["filename": filename], timeout: 900)
    }

    func restoreBackup(filename: String) async throws -> [String: Any] {
        try await sendJSON("POST", "/api/data/backups/restore", json: ["filename": filename], timeout: 1800)
    }

    func uploadRestoreBackup(fileURL: URL) async throws -> [String: Any] {
        let boundary = "TranslexBackupBoundary\(UUID().uuidString)"
        var req = URLRequest(url: url("/api/data/backups/upload-restore"), timeoutInterval: 1800)
        req.httpMethod = "POST"
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        req.setValue("TranslexNative/1.0", forHTTPHeaderField: "X-Requested-With")
        let fileData = try Data(contentsOf: fileURL)
        var body = Data()
        body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\(fileURL.lastPathComponent)\"\r\nContent-Type: application/zip\r\n\r\n".data(using: .utf8)!)
        body.append(fileData)
        body.append("\r\n--\(boundary)--\r\n".data(using: .utf8)!)
        let (data, resp) = try await session.upload(for: req, from: body)
        try check(data, resp)
        return (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
    }

    func migrateData(targetDir: String, includeModels: Bool, trashOld: Bool) async throws -> [String: Any] {
        try await sendJSON("POST", "/api/data/migrate", json: [
            "target_dir": targetDir,
            "include_models": includeModels,
            "trash_old": trashOld,
        ], timeout: 1800)
    }

    func clearExportCache() async throws {
        _ = try await sendJSON("POST", "/api/data/clear-export-cache", json: [:], timeout: 60)
    }

    func fetchTranslationIssues() async throws -> [String: Any] {
        try await getJSON("/api/diagnostics/translation-issues", timeout: 60)
    }

    func retryDocumentTask(docId: String) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/task/retry", json: [:], timeout: 60)
    }

    func confirmDocumentCompletion(docId: String, confirmed: Bool = true) async throws {
        _ = try await sendJSON("POST", "/api/documents/\(docId)/confirm-completion", json: ["confirmed": confirmed], timeout: 60)
    }

    func completeOnboarding() async throws {
        _ = try await sendJSON("POST", "/api/settings/onboarding/complete", json: [:])
    }

    func exportFile(docId: String, format: String, mode: String, layoutPDF: Bool = false) async throws -> URL {
        let path = layoutPDF ? "/api/documents/\(docId)/export/layout-pdf" : "/api/documents/\(docId)/export"
        let q = layoutPDF ? [] : [
            URLQueryItem(name: "format", value: format),
            URLQueryItem(name: "mode", value: mode),
        ]
        let data = try await getData(path, query: q, timeout: 600)
        let ext = layoutPDF ? "pdf" : (format == "docx" ? "docx" : (format == "markdown" ? "md" : "pdf"))
        let dir = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("TranslexExports", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let file = dir.appendingPathComponent("export-\(docId.prefix(8))-\(Int(Date().timeIntervalSince1970)).\(ext)")
        try data.write(to: file, options: .atomic)
        return file
    }

    func hasNativeVectorEndpoint() async -> Bool {
        guard let data = try? await getData("/api/openapi.json", timeout: 10),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let paths = obj["paths"] as? [String: Any] else { return false }
        return paths["/api/documents/{doc_id}/translated-vector-pdf"] != nil
            && paths["/api/documents/{doc_id}/translated-vector-pdf/status"] != nil
    }
}
