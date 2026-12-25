import Foundation

struct FolderItem: Codable, Identifiable, Equatable {
    let id: String
    let name: String
    let sortOrder: Int
    let documentCount: Int
    let createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, name
        case sortOrder = "sort_order"
        case documentCount = "document_count"
        case createdAt = "created_at"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? "未命名文件夹"
        sortOrder = try c.decodeIfPresent(Int.self, forKey: .sortOrder) ?? 0
        documentCount = try c.decodeIfPresent(Int.self, forKey: .documentCount) ?? 0
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt)
    }
}

struct ActiveTaskInfo: Codable, Equatable {
    let status: String?
    let pauseReason: String?

    enum CodingKeys: String, CodingKey {
        case status
        case pauseReason = "pause_reason"
    }
}

struct DocumentItem: Codable, Identifiable, Equatable {
    let id: String
    let title: String
    let originalFilename: String
    let folderId: String?
    let folderName: String?
    let pageCount: Int
    let completedPages: Int
    let status: String
    let parseStatus: String
    let totalSentences: Int
    let translatedSentences: Int
    let sentenceCoverage: Double
    let progress: Double
    let createdAt: String?
    let updatedAt: String?
    let lastReadAt: String?
    let fileExists: Bool
    let activeTask: ActiveTaskInfo?

    enum CodingKeys: String, CodingKey {
        case id, title, status, progress
        case originalFilename = "original_filename"
        case folderId = "folder_id"
        case folderName = "folder_name"
        case pageCount = "page_count"
        case completedPages = "completed_pages"
        case parseStatus = "parse_status"
        case totalSentences = "total_sentences"
        case translatedSentences = "translated_sentences"
        case sentenceCoverage = "sentence_coverage"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
        case lastReadAt = "last_read_at"
        case fileExists = "file_exists"
        case activeTask = "active_task"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        originalFilename = try c.decodeIfPresent(String.self, forKey: .originalFilename) ?? "document.pdf"
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? ""
        folderId = try c.decodeIfPresent(String.self, forKey: .folderId)
        folderName = try c.decodeIfPresent(String.self, forKey: .folderName)
        pageCount = try c.decodeIfPresent(Int.self, forKey: .pageCount) ?? 0
        completedPages = try c.decodeIfPresent(Int.self, forKey: .completedPages) ?? 0
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? "pending"
        parseStatus = try c.decodeIfPresent(String.self, forKey: .parseStatus) ?? "pending"
        totalSentences = try c.decodeIfPresent(Int.self, forKey: .totalSentences) ?? 0
        translatedSentences = try c.decodeIfPresent(Int.self, forKey: .translatedSentences) ?? 0
        sentenceCoverage = try c.decodeIfPresent(Double.self, forKey: .sentenceCoverage) ?? 0
        progress = try c.decodeIfPresent(Double.self, forKey: .progress) ?? 0
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt)
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt)
        lastReadAt = try c.decodeIfPresent(String.self, forKey: .lastReadAt)
        fileExists = try c.decodeIfPresent(Bool.self, forKey: .fileExists) ?? true
        activeTask = try c.decodeIfPresent(ActiveTaskInfo.self, forKey: .activeTask)
    }

    var displayTitle: String {
        let t = title.trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.isEmpty { return t }
        return (originalFilename as NSString).deletingPathExtension
    }

    var isPausedTask: Bool {
        if activeTask?.status == "paused" || status == "paused" { return true }
        return false
    }

    var pauseReasonText: String? {
        activeTask?.pauseReason
    }

    var isTranslating: Bool {
        if isPausedTask || status == "completed" || needsReview { return false }
        let activeRunning = (activeTask?.status == "running" || activeTask?.status == "queued")
        return status == "translating" || status == "running" || status == "queued" || (activeRunning && parseStatus == "ready")
    }

    var isParsing: Bool {
        parseStatus == "parsing" || parseStatus == "queued"
    }

    var needsReview: Bool {
        status == "needs_review" || (status == "failed" && sentenceCoverage < 90)
    }

    var statusText: String {
        if parseStatus == "parsing" || isParsing { return "解析中" }
        if isPausedTask { return "已暂停" }
        if status == "translating" || status == "running" || status == "queued" { return "翻译中" }
        if needsReview { return "待确认" }
        if status == "completed" || (status == "failed" && sentenceCoverage >= 90) { return "已完成" }
        if status == "paused" { return "已暂停" }
        return "待翻译"
    }

    /// Apply a partial progress patch delivered in SSE payloads without an extra HTTP round-trip.
    /// Preserves folder/title/activeTask fields not mentioned in the patch.
    func applyingProgressPatch(_ patch: [String: Any]) -> DocumentItem {
        let allowed = ["status", "progress", "sentence_coverage", "translated_sentences", "total_sentences", "completed_pages"]
        guard let baseData = try? JSONEncoder().encode(self),
              var dict = (try? JSONSerialization.jsonObject(with: baseData)) as? [String: Any] else { return self }
        var changed = false
        for k in allowed {
            if let v = patch[k], !(v is NSNull) {
                dict[k] = v
                changed = true
            }
        }
        if let ts = patch["task_status"] as? String {
            var at = (dict["active_task"] as? [String: Any]) ?? [:]
            at["status"] = ts
            if let pr = patch["pause_reason"] as? String { at["pause_reason"] = pr }
            dict["active_task"] = at
            changed = true
        }
        guard changed, let data = try? JSONSerialization.data(withJSONObject: dict),
              let out = try? JSONDecoder().decode(DocumentItem.self, from: data) else { return self }
        return out
    }
}

struct DocumentListResponse: Codable {
    let items: [DocumentItem]
    let total: Int
}

struct FolderListResponse: Codable {
    let items: [FolderItem]

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        items = try c.decodeIfPresent([FolderItem].self, forKey: .items) ?? []
    }
    private enum CodingKeys: String, CodingKey { case items }
}

struct LibrarySummary {
    let all: Int
    let recent: Int
    let uncategorized: Int
    let trash: Int

    init(json: [String: Any]) {
        all = (json["all"] as? NSNumber)?.intValue ?? 0
        recent = (json["recent"] as? NSNumber)?.intValue ?? 0
        uncategorized = (json["uncategorized"] as? NSNumber)?.intValue ?? 0
        trash = (json["trash"] as? NSNumber)?.intValue ?? 0
    }
}

struct PageInfo {
    let width: Double
    let height: Double
    let completedSentences: Int
    let sentenceCount: Int
}

struct SentenceGroup: Identifiable, Equatable {
    let id: String
    let sentenceIds: [String]
    let pageNumber: Int
    let sourceText: String
    let translation: String
    let machineTranslation: String
    let customTranslation: String?
    let isGroup: Bool
    let isSplit: Bool
    let isManuallyEdited: Bool
    let translationStatus: String
    let revision: Int
    let kind: String
    let bbox: [CGFloat]?

    var isCustomGroup: Bool { isGroup || isSplit }
    var firstSentenceId: String { sentenceIds.first ?? "" }
}

extension SentenceGroup: Decodable {
    enum CodingKeys: String, CodingKey {
        case id, translation, revision, kind, bbox
        case sentenceIds = "sentence_ids"
        case pageNumber = "page_number"
        case sourceText = "source_text"
        case machineTranslation = "machine_translation"
        case customTranslation = "custom_translation"
        case isGroup = "is_group"
        case isSplit = "is_split"
        case isManuallyEdited = "is_manually_edited"
        case translationStatus = "translation_status"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        sentenceIds = try c.decodeIfPresent([String].self, forKey: .sentenceIds) ?? []
        pageNumber = try c.decodeIfPresent(Int.self, forKey: .pageNumber) ?? 1
        sourceText = try c.decodeIfPresent(String.self, forKey: .sourceText) ?? ""
        translation = try c.decodeIfPresent(String.self, forKey: .translation) ?? ""
        machineTranslation = try c.decodeIfPresent(String.self, forKey: .machineTranslation) ?? ""
        customTranslation = try c.decodeIfPresent(String.self, forKey: .customTranslation)
        isGroup = try c.decodeIfPresent(Bool.self, forKey: .isGroup) ?? (sentenceIds.count > 1)
        isSplit = try c.decodeIfPresent(Bool.self, forKey: .isSplit) ?? false
        isManuallyEdited = try c.decodeIfPresent(Bool.self, forKey: .isManuallyEdited) ?? false
        translationStatus = try c.decodeIfPresent(String.self, forKey: .translationStatus) ?? "pending"
        revision = try c.decodeIfPresent(Int.self, forKey: .revision) ?? 0
        kind = try c.decodeIfPresent(String.self, forKey: .kind) ?? "paragraph"
        bbox = try c.decodeIfPresent([CGFloat].self, forKey: .bbox)
    }
}

struct FigureLabelItem: Decodable, Identifiable, Equatable {
    let labelId: String
    let bbox: [CGFloat]
    let sourceText: String
    let translation: String
    let isManuallyEdited: Bool

    var id: String { "fl:" + labelId }

    enum CodingKeys: String, CodingKey {
        case bbox, translation
        case labelId = "label_id"
        case sourceText = "source_text"
        case isManuallyEdited = "is_manually_edited"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        labelId = try c.decode(String.self, forKey: .labelId)
        bbox = try c.decodeIfPresent([CGFloat].self, forKey: .bbox) ?? []
        sourceText = try c.decodeIfPresent(String.self, forKey: .sourceText) ?? ""
        translation = try c.decodeIfPresent(String.self, forKey: .translation) ?? sourceText
        isManuallyEdited = try c.decodeIfPresent(Bool.self, forKey: .isManuallyEdited) ?? false
    }
}

struct LayoutFlags: Decodable {
    let ocrRunning: Bool
    let ocrDone: Bool
    let ocrNeeded: Bool

    enum CodingKeys: String, CodingKey {
        case ocrRunning = "ocr_running"
        case ocrDone = "ocr_done"
        case ocrNeeded = "ocr_needed"
    }
}

struct PageMeta: Decodable {
    let pageNumber: Int
    let pageCount: Int
    let items: [SentenceGroup]
    let sentenceBboxes: [String: [[CGFloat]]]
    let translatedBoxes: [String: [[CGFloat]]]
    let figureLabels: [FigureLabelItem]
    let layoutFlags: LayoutFlags?
    let pageWidth: Double
    let pageHeight: Double

    enum CodingKeys: String, CodingKey {
        case page, items
        case pageNumber = "page_number"
        case pageCount = "page_count"
        case sentenceBboxes = "sentence_bboxes"
        case translatedBoxes = "translated_boxes"
        case figureLabels = "figure_labels"
        case layoutFlags = "layout_flags"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pageNumber = try c.decodeIfPresent(Int.self, forKey: .pageNumber) ?? 1
        pageCount = try c.decodeIfPresent(Int.self, forKey: .pageCount) ?? 1
        items = try c.decodeIfPresent([SentenceGroup].self, forKey: .items) ?? []
        sentenceBboxes = try c.decodeIfPresent([String: [[CGFloat]]].self, forKey: .sentenceBboxes) ?? [:]
        translatedBoxes = try c.decodeIfPresent([String: [[CGFloat]]].self, forKey: .translatedBoxes) ?? [:]
        figureLabels = try c.decodeIfPresent([FigureLabelItem].self, forKey: .figureLabels) ?? []
        layoutFlags = try c.decodeIfPresent(LayoutFlags.self, forKey: .layoutFlags)
        if let box = try? c.decode(PageInfoBox.self, forKey: .page) {
            pageWidth = box.width ?? 612
            pageHeight = box.height ?? 792
        } else {
            pageWidth = 612
            pageHeight = 792
        }
    }

    private struct PageInfoBox: Decodable {
        let width: Double?
        let height: Double?
    }
}

struct HistoryEntry: Decodable, Identifiable {
    let id: String
    let source: String
    let oldText: String?
    let newText: String?
    let newFinalTranslation: String?
    let note: String?
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id, source, note
        case oldText = "old_text"
        case newText = "new_text"
        case newFinalTranslation = "new_final_translation"
        case createdAt = "created_at"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decodeIfPresent(String.self, forKey: .id) ?? UUID().uuidString
        source = try c.decodeIfPresent(String.self, forKey: .source) ?? ""
        oldText = try c.decodeIfPresent(String.self, forKey: .oldText)
        newText = try c.decodeIfPresent(String.self, forKey: .newText)
        newFinalTranslation = try c.decodeIfPresent(String.self, forKey: .newFinalTranslation)
        note = try c.decodeIfPresent(String.self, forKey: .note)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
    }

    var sourceLabel: String {
        switch source {
        case "manual": return "人工修改"
        case "restore_machine": return "恢复机翻"
        case "undo": return "撤销"
        case "retranslate_replace", "retranslate": return "重译"
        case "history_restore": return "恢复历史版本"
        case "group_edit": return "组合编辑"
        default: return source.isEmpty ? "版本" : source
        }
    }
}

struct ModelCatalogEntry: Decodable, Identifiable, Equatable {
    let key: String
    let name: String
    let shortName: String
    let sizeBytes: Int64
    let minRamGb: Int
    let installed: Bool
    let selected: Bool

    var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, name, installed, selected
        case shortName = "short_name"
        case sizeBytes = "size_bytes"
        case minRamGb = "min_ram_gb"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? key
        shortName = try c.decodeIfPresent(String.self, forKey: .shortName) ?? name
        sizeBytes = try c.decodeIfPresent(Int64.self, forKey: .sizeBytes) ?? 0
        minRamGb = try c.decodeIfPresent(Int.self, forKey: .minRamGb) ?? 6
        installed = try c.decodeIfPresent(Bool.self, forKey: .installed) ?? false
        selected = try c.decodeIfPresent(Bool.self, forKey: .selected) ?? false
    }

    var sizeDisplay: String {
        String(format: "%.2f GB", Double(sizeBytes) / 1_000_000_000.0)
    }
}

struct ModelStatusSnapshot {
    let state: String
    let serverRunning: Bool
    let provider: String
    let detail: String
    let downloadActive: Bool
    let downloadPercent: Double?
    let downloadPhase: String
    let downloadFilename: String
    let modelKey: String
    let modelInstalled: Bool
    let binaryInstalled: Bool
    let nmtInstalled: Bool
    let supportsLlama: Bool
    let verified: Bool
    let customModelActive: Bool
    let lastError: String
    let catalog: [ModelCatalogEntry]

    init(json: [String: Any]) {
        state = json["state"] as? String ?? "unknown"
        serverRunning = (json["server_running"] as? Bool) ?? (json["server_running"] as? NSNumber)?.boolValue ?? false
        provider = (json["provider_setting"] as? String) ?? (json["provider"] as? String) ?? "llama_cpp"
        detail = (json["detail"] as? String) ?? ""
        let dl = json["download"] as? [String: Any]
        downloadActive = (dl?["active"] as? Bool) ?? (dl?["active"] as? NSNumber)?.boolValue ?? false
        downloadPercent = (dl?["percent"] as? NSNumber)?.doubleValue
        downloadPhase = (dl?["phase"] as? String) ?? ""
        downloadFilename = (dl?["filename"] as? String) ?? ""
        modelKey = json["model_key"] as? String ?? ""
        modelInstalled = (json["model_installed"] as? Bool) ?? false
        binaryInstalled = (json["binary_installed"] as? Bool) ?? false
        nmtInstalled = (json["nmt_installed"] as? Bool) ?? false
        supportsLlama = (json["supports_llama"] as? Bool) ?? true
        verified = (json["verified"] as? Bool) ?? ((json["verified"] as? NSNumber)?.boolValue ?? false)
        customModelActive = (json["custom_model_active"] as? Bool) ?? false
        lastError = (json["last_error"] as? String) ?? ""
        if let arr = json["catalog"] as? [[String: Any]],
           let data = try? JSONSerialization.data(withJSONObject: arr),
           let decoded = try? JSONDecoder().decode([ModelCatalogEntry].self, from: data) {
            catalog = decoded
        } else {
            catalog = []
        }
    }

    var isHealthy: Bool {
        if provider == "ct2_nmt" { return nmtInstalled || state == "running" }
        if provider == "external_api" { return state == "running" || serverRunning }
        return serverRunning || state == "running"
    }
}
