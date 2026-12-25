import Foundation
import PDFKit
import Combine

struct EditTarget: Identifiable, Equatable {
    var id: String          // item.id or fl:<labelId>
    let page: Int
    let item: SentenceGroup?
    let label: FigureLabelItem?

    static func group(_ item: SentenceGroup) -> EditTarget {
        EditTarget(id: item.id, page: item.pageNumber, item: item, label: nil)
    }

    static func figure(_ label: FigureLabelItem, page: Int) -> EditTarget {
        EditTarget(id: label.id, page: page, item: nil, label: label)
    }

    var isCustomGroup: Bool { item?.isCustomGroup ?? false }
    var firstSentenceId: String { item?.firstSentenceId ?? "" }
}

@MainActor
final class ReaderTabModel: ObservableObject {
    let docId: String
    let api: APIClient

    @Published var doc: DocumentItem
    @Published var originalDoc: PDFDocument?
    @Published var translatedDoc: PDFDocument?
    @Published var pageMetas: [Int: PageMeta] = [:]
    /// Per-page freshly rendered vector PDFPage overrides (take precedence over translatedDoc pages).
    /// Updated in place on edits/SSE so only one page redraws — zero relayout, zero scroll jump.
    @Published var pageOverrides: [Int: PDFPage] = [:]
    private var pageOverrideDocs: [Int: PDFDocument] = [:]

    @Published var leftLoading = true
    @Published var rightLoading = true
    @Published var rightStatusText = "正在准备矢量译文版面…"
    @Published var loadError: String?

    @Published var zoom: CGFloat = 1.0
    @Published var currentPage: Int = 1
    @Published var isEditMode: Bool = true

    @Published var editingTarget: EditTarget? {
        didSet {
            if editingTarget == nil, let oldPage = oldValue?.page {
                // Flush any SSE updates that were held back while editing this page.
                scheduleSSERefresh(pages: [oldPage])
            }
        }
    }
    @Published var statusMessage: String?

    // Hover display state read by stage overlay
    var hoveredTargetId: String?

    private var startTask: Task<Void, Never>?
    private var prefetchTask: Task<Void, Never>?
    private var pdfRefreshTask: Task<Void, Never>?
    private var statusClearTask: Task<Void, Never>?
    private var positionSaveTask: Task<Void, Never>?
    private var fullPollTask: Task<Void, Never>?
    private var sseThrottleTask: Task<Void, Never>?
    private var lastSSERefreshAt: Date = .distantPast
    private var lastVectorRefreshAt: Date = .distantPast
    private var lastLocalApplyAt: [Int: Date] = [:]
    private var pendingSSEPages: Set<Int> = []
    @Published var retranslatingSentenceIDs: Set<String> = []
    @Published var retranslatingPages: Set<Int> = []
    @Published var retranslateRefreshTick: Int = 0
    private var retranslatePollTasks: [String: Task<Void, Never>] = [:]
    @Published var editorSessionID: UUID = UUID()
    private var fullPDFReadyInUI = false
    private var isReloadingFull = false
    private var ownedTempFiles: [URL] = []
    private var editPopoverVisible = false
    private var tornDown = false
    var onTitleChanged: ((String) -> Void)?

    var pageCount: Int {
        max(1, doc.pageCount > 0 ? doc.pageCount : (originalDoc?.pageCount ?? 1))
    }

    init(doc: DocumentItem, api: APIClient) {
        self.doc = doc
        self.docId = doc.id
        self.api = api
    }

    var cacheDirectory: URL {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("Translex/NativePDF", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    func start() {
        if startTask != nil { return }
        startTask = Task { [weak self] in
            await self?.performInitialLoad()
        }
    }

    private func performInitialLoad() async {
        guard !tornDown else { return }
        // Load left and right PDFs concurrently, and first pages' geometry concurrently.
        async let origLoad: () = loadOriginalPDF()
        async let vecLoad: () = reloadTranslatedPDFPreviewFirst()

        let initialPages = Array(1...min(pageCount, 4))
        await loadMetasConcurrently(pages: initialPages)

        _ = await (origLoad, vecLoad)

        // Background prefetch remaining page metadata at modest concurrency for instant hover anywhere.
        prefetchTask = Task { [weak self] in
            guard let self else { return }
            let allPages = Array(1...self.pageCount)
            let batchSize = 4
            var idx = 0
            while idx < allPages.count {
                if Task.isCancelled || self.tornDown { return }
                let end = min(allPages.count, idx + batchSize)
                let slice = Array(allPages[idx..<end]).filter { self.pageMetas[$0] == nil }
                if !slice.isEmpty {
                    await self.loadMetasConcurrently(pages: slice)
                }
                idx = end
                try? await Task.sleep(nanoseconds: 20_000_000)
            }
        }
    }

    func loadMetasConcurrently(pages: [Int]) async {
        let missing = pages.filter { pageMetas[$0] == nil }
        guard !missing.isEmpty else { return }
        await withTaskGroup(of: (Int, PageMeta?).self) { group in
            for p in missing {
                group.addTask { [api, docId] in
                    let m = try? await api.fetchPageMeta(docId: docId, page: p)
                    return (p, m)
                }
            }
            var collected: [Int: PageMeta] = [:]
            for await (p, m) in group {
                if let m { collected[p] = m }
            }
            if !tornDown && !collected.isEmpty {
                pageMetas.merge(collected) { _, new in new }
            }
        }
    }

    private func loadOriginalPDF() async {
        let dest = cacheDirectory.appendingPathComponent("orig-\(docId)-\(Int(Date().timeIntervalSince1970 * 1000)).pdf")
        do {
            let (url, _) = try await api.downloadPDFToLocal(endpointPath: "/api/documents/\(docId)/file", destination: dest)
            guard !tornDown else {
                try? FileManager.default.removeItem(at: url)
                return
            }
            ownedTempFiles.append(url)
            if let pdf = PDFDocument(url: url) {
                self.originalDoc = pdf
            } else {
                self.loadError = "原始 PDF 无法被 PDFKit 打开。"
            }
        } catch {
            self.loadError = error.localizedDescription
        }
        self.leftLoading = false
    }

    func reloadTranslatedPDF() async {
        await reloadTranslatedPDFPreviewFirst()
    }

    func reloadTranslatedPDFPreviewFirst() async {
        do {
            let (data, resp) = try await api.fetchPDFData(
                endpointPath: "/api/documents/\(docId)/translated-vector-pdf",
                query: [URLQueryItem(name: "mode", value: "preview")]
            )
            guard !tornDown, let newDoc = PDFDocument(data: data), newDoc.pageCount > 0 else { return }
            self.translatedDoc = newDoc
            self.rightLoading = false
            let isFull = resp.value(forHTTPHeaderField: "X-Is-Full") == "1"
            if isFull {
                fullPDFReadyInUI = true
                rightStatusText = ""
            } else {
                fullPDFReadyInUI = false
                let pvPages = Int(resp.value(forHTTPHeaderField: "X-Preview-Pages") ?? "2") ?? 2
                rightStatusText = "前 \(pvPages) 页矢量已就绪，其余页后台生成中…"
                startFullVectorPDFPolling()
            }
        } catch {
            self.rightLoading = false
            self.rightStatusText = error.localizedDescription
        }
    }

    private func startFullVectorPDFPolling() {
        fullPollTask?.cancel()
        fullPollTask = Task { [weak self] in
            guard let self else { return }
            for _ in 0..<60 {
                if Task.isCancelled || self.tornDown || self.fullPDFReadyInUI { return }
                try? await Task.sleep(nanoseconds: 1_500_000_000)
                if Task.isCancelled || self.fullPDFReadyInUI { return }
                if let ready = try? await self.api.fetchVectorPDFFullCached(docId: self.docId), ready {
                    await self.reloadTranslatedPDFFull(force: false)
                    return
                }
            }
        }
    }

    func reloadTranslatedPDFFull(force: Bool = false) async {
        if fullPDFReadyInUI && !force { return }
        if isReloadingFull { return }
        isReloadingFull = true
        defer { isReloadingFull = false }
        do {
            let (data, _) = try await api.fetchPDFData(
                endpointPath: "/api/documents/\(docId)/translated-vector-pdf",
                query: [URLQueryItem(name: "mode", value: "full")]
            )
            guard !tornDown, let newDoc = PDFDocument(data: data), newDoc.pageCount > 0 else { return }
            self.translatedDoc = newDoc
            self.rightLoading = false
            fullPDFReadyInUI = true
            rightStatusText = ""
            if !force { fullPollTask?.cancel() }
        } catch {
            if rightLoading { rightStatusText = error.localizedDescription }
        }
    }

    func scheduleTranslatedPDFRefresh() {
        pdfRefreshTask?.cancel()
        sseThrottleTask?.cancel()
        sseThrottleTask = nil
        pdfRefreshTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 850_000_000)
            guard let self, !Task.isCancelled, !self.tornDown else { return }
            await self.reloadTranslatedPDFFull(force: true)
        }
    }

    /// Page to draw on the right side: fresh per-page override first, falling back to the full/preview vector PDF.
    func rightPDFPage(at index: Int) -> PDFPage? {
        pageOverrides[index + 1] ?? translatedDoc?.page(at: index)
    }

    /// Fetch page geometry/meta and the single-page vector PDF concurrently, then apply both in one frame.
    func refreshPage(_ page: Int) async {
        guard page >= 1, page <= pageCount, !tornDown else { return }
        async let metaRes = try? api.fetchPageMeta(docId: docId, page: page)
        async let pdfRes = try? api.fetchTranslatedVectorPagePDF(docId: docId, page: page)
        let (m, data) = await (metaRes, pdfRes)
        guard !tornDown else { return }
        applyPageSnapshot(page: page, meta: m, vectorData: data)
    }

    private func applyPageSnapshot(page: Int, meta: PageMeta?, vectorData: Data?) {
        if let meta {
            pageMetas[page] = meta
        }
        if let vectorData, let pdf = PDFDocument(data: vectorData), let pg = pdf.page(at: 0) {
            // Retain the backing PDFDocument alongside its PDFPage.
            pageOverrideDocs[page] = pdf
            pageOverrides[page] = pg
        }
    }

    func refreshPages(_ pages: Set<Int>) async {
        let valid = pages.filter { $0 >= 1 && $0 <= pageCount }.sorted()
        guard !valid.isEmpty else { return }
        // Bounded concurrency (4 pages at a time), no full-document PDF rebuild and no artificial delay.
        let chunkSize = 4
        var idx = 0
        while idx < valid.count {
            if Task.isCancelled || tornDown { return }
            let end = min(valid.count, idx + chunkSize)
            let slice = Array(valid[idx..<end])
            await withTaskGroup(of: (Int, PageMeta?, Data?).self) { group in
                for p in slice {
                    group.addTask { [api, docId] in
                        async let m = try? api.fetchPageMeta(docId: docId, page: p)
                        async let d = try? api.fetchTranslatedVectorPagePDF(docId: docId, page: p)
                        return (p, await m, await d)
                    }
                }
                var results: [(Int, PageMeta?, Data?)] = []
                for await r in group { results.append(r) }
                if !tornDown {
                    for (p, m, d) in results.sorted(by: { $0.0 < $1.0 }) {
                        applyPageSnapshot(page: p, meta: m, vectorData: d)
                        lastLocalApplyAt[p] = Date()
                    }
                }
            }
            idx = end
        }
    }

    /// Coalesced/throttled refresh on background SSE events (max once per 1.2s), balancing live feel and CPU.
    func handleBackgroundLayoutUpdate(page: Int) {
        scheduleSSERefresh(pages: [page])
    }

    private let sseThrottleInterval: TimeInterval = 1.2

    func scheduleSSERefresh(pages: [Int]) {
        let cleanPages = pages.filter { $0 >= 1 && $0 <= pageCount }
        pendingSSEPages.formUnion(cleanPages)
        let now = Date()
        let elapsed = now.timeIntervalSince(lastSSERefreshAt)
        if elapsed >= sseThrottleInterval {
            lastSSERefreshAt = now
            let toRefresh = pendingSSEPages
            pendingSSEPages.removeAll()
            Task { await self.performSSERefresh(pages: toRefresh) }
        } else if sseThrottleTask == nil {
            let wait = max(0.15, sseThrottleInterval - elapsed)
            sseThrottleTask = Task { [weak self] in
                try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                guard let self, !Task.isCancelled, !self.tornDown else { return }
                self.sseThrottleTask = nil
                self.lastSSERefreshAt = Date()
                let toRefresh = self.pendingSSEPages
                self.pendingSSEPages.removeAll()
                await self.performSSERefresh(pages: toRefresh)
            }
        }
    }

    private func performSSERefresh(pages: Set<Int>) async {
        guard !tornDown else { return }
        // Editing page is re-queued (flushed when editor closes); just-applied local saves (<0.9s) are skipped.
        let editingPages = pages.filter { editingTarget?.page == $0 }
        if !editingPages.isEmpty { pendingSSEPages.formUnion(editingPages) }
        let now = Date()
        let fresh = pages.filter { p in
            guard p >= 1, p <= pageCount else { return false }
            if editingTarget?.page == p { return false }
            if let lastAt = lastLocalApplyAt[p], now.timeIntervalSince(lastAt) < 0.9 { return false }
            return true
        }
        guard !fresh.isEmpty else { return }

        // Prioritize current page when dirty, then ascending page order; cap each tick at 6 pages.
        let ordered = fresh.sorted { a, b in
            if (a == currentPage) != (b == currentPage) { return a == currentPage }
            return a < b
        }
        let batch = Set(ordered.prefix(6))
        let overflow = Array(ordered.dropFirst(6))
        await refreshPages(batch)
        if !overflow.isEmpty {
            pendingSSEPages.formUnion(overflow)
            scheduleSSERefresh(pages: [])
        }
    }

    /// On task finish/pause: refresh doc metadata, dirty/visible pages, and do one background full vector PDF pass
    /// so pages never scrolled to also have final translations without closing/reopening the tab.
    func handleTranslationStateTransition() async {
        guard !tornDown else { return }
        if let fresh = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(docId)") {
            if !tornDown { doc = fresh }
        }
        var targets = pendingSSEPages
        targets.insert(currentPage)
        if targets.count > 6 { targets = Set(Array(targets.sorted().prefix(6))) }
        pendingSSEPages.removeAll()
        await refreshPages(targets)
        scheduleTranslatedPDFRefresh()
    }

    func presentInlineEditor(for target: EditTarget) {
        editingTarget = target
        editorSessionID = UUID()
    }

    func handleFullVectorPDFReadyFromSSE() async {
        await reloadTranslatedPDFFull(force: false)
    }

    func setEditPopoverVisible(_ visible: Bool) {
        editPopoverVisible = visible
    }

    func showStatus(_ text: String) {
        statusMessage = text
        statusClearTask?.cancel()
        statusClearTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 3_200_000_000)
            if !Task.isCancelled { self?.statusMessage = nil }
        }
    }

    func updateZoom(_ newValue: CGFloat) {
        zoom = CoordinateMath.clampedZoom(newValue)
    }

    func recordScroll(page: Int, ratio: Double) {
        let pageChanged = currentPage != page
        if pageChanged { currentPage = page }
        if pageChanged && pendingSSEPages.contains(page) {
            scheduleSSERefresh(pages: [page])
        }
        positionSaveTask?.cancel()
        positionSaveTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            guard let self, !Task.isCancelled else { return }
            await self.api.saveReadingPosition(docId: self.docId, pageNumber: page, scrollRatio: ratio)
        }
    }

    // MARK: - Editing operations (identical semantics to Web PageEditPopover)

    func saveEdit(target: EditTarget, text: String) async throws -> String {
        if let label = target.label {
            let r = try await api.saveFigureLabel(docId: docId, labelId: label.labelId, text: text)
            await afterEditApplied(pages: [target.page])
            return r.translation
        }
        guard let item = target.item else { return text }
        do {
            if item.isCustomGroup {
                let r = try await api.saveGroup(docId: docId, groupId: item.id, text: text)
                await afterEditApplied(pages: [target.page])
                return r.translation
            } else {
                let r = try await api.saveSentence(sentenceId: item.firstSentenceId, text: text, baseRevision: item.revision)
                await afterEditApplied(pages: [target.page])
                return r.finalTranslation ?? text
            }
        } catch APIError.httpStatus(let code, _, _) where code == 409 {
            await refreshPage(target.page)
            throw APIError.httpStatus(409, "该句在其他窗口已被修改，已刷新最新版本，请确认后再保存。", "REVISION_CONFLICT")
        }
    }

    private func afterEditApplied(pages: [Int]) async {
        await refreshPages(Set(pages))
    }

    /// UI save path for the inline editor card: persists via API in ~10ms and returns immediately so
    /// the caller can close the card right away. Single-page vector refresh runs in a model-owned
    /// background task that survives closing the editor card.
    func saveEditAndRefreshAsync(target: EditTarget, text: String) async throws -> String {
        do {
            if let label = target.label {
                let r = try await api.saveFigureLabel(docId: docId, labelId: label.labelId, text: text)
                schedulePostSavePageRefresh(page: target.page)
                return r.translation
            }
            guard let item = target.item else { return text }
            if item.isCustomGroup {
                let r = try await api.saveGroup(docId: docId, groupId: item.id, text: text)
                schedulePostSavePageRefresh(page: target.page)
                return r.translation
            } else {
                let r = try await api.saveSentence(sentenceId: item.firstSentenceId, text: text, baseRevision: item.revision)
                schedulePostSavePageRefresh(page: target.page)
                return r.finalTranslation ?? text
            }
        } catch APIError.httpStatus(let code, _, _) where code == 409 {
            await refreshPage(target.page)
            throw APIError.httpStatus(409, "该句在其他窗口已被修改，已刷新最新版本，请确认后再保存。", "REVISION_CONFLICT")
        }
    }

    private func schedulePostSavePageRefresh(page: Int) {
        Task { [weak self] in
            guard let self, !self.tornDown else { return }
            await self.refreshPages([page])
        }
    }

    func undoEdit(target: EditTarget) async throws {
        if target.label != nil { return }
        guard let item = target.item else { return }
        if item.isCustomGroup {
            try await api.undoGroup(docId: docId, groupId: item.id)
        } else {
            _ = try await api.sendDecoded(SentenceUpdateResult.self, "POST", "/api/sentences/\(item.firstSentenceId)/undo", json: [:])
        }
        await afterEditApplied(pages: [target.page])
    }

    func restoreMachine(target: EditTarget) async throws {
        guard let item = target.item, !item.sentenceIds.isEmpty else { return }
        for sid in item.sentenceIds {
            _ = try? await api.restoreMachine(sentenceId: sid)
        }
        await afterEditApplied(pages: [target.page])
    }

    /// Non-blocking sentence retranslation: queues backend job and returns immediately so the inline editor
    /// never holds busyAction. Updates arrive via SSE (primary) with a lightweight model-owned fallback poller.
    func retranslate(target: EditTarget, replaceManual: Bool = false) async throws {
        guard let item = target.item, !item.sentenceIds.isEmpty else { return }
        showStatus("正在提交重译请求…")
        for sid in item.sentenceIds {
            if retranslatingSentenceIDs.contains(sid) { continue }
            retranslatingSentenceIDs.insert(sid)
            do {
                try await api.retranslateSentence(sentenceId: sid, replaceManual: replaceManual, background: true)
                startSentenceRetranslateTracking(sid: sid, page: target.page)
            } catch {
                retranslatingSentenceIDs.remove(sid)
                retranslatePollTasks[sid]?.cancel()
                retranslatePollTasks[sid] = nil
                throw error
            }
        }
        showStatus("重译已在后台进行，完成后自动更新（可直接关闭编辑框）")
    }

    private func startSentenceRetranslateTracking(sid: String, page: Int) {
        retranslatePollTasks[sid]?.cancel()
        retranslatePollTasks[sid] = Task { [weak self] in
            // Fallback only: SSE completion normally removes sid from retranslatingSentenceIDs within seconds.
            for _ in 0..<30 {
                try? await Task.sleep(nanoseconds: 2_500_000_000)
                guard let self, !Task.isCancelled, !self.tornDown else { return }
                guard self.retranslatingSentenceIDs.contains(sid) else {
                    self.retranslatePollTasks[sid] = nil
                    return
                }
                // Gentle page refresh keeps right-side PDF and non-dirty editor draft live even if SSE drops.
                await self.refreshPage(page)
                self.retranslateRefreshTick &+= 1
            }
            guard let self, !self.tornDown else { return }
            self.retranslatingSentenceIDs.remove(sid)
            self.retranslatePollTasks[sid] = nil
            await self.refreshPage(page)
        }
    }

    /// Called by AppState on SSE `page.updated`: refreshes the affected page immediately (even while editor is open
    /// on that page, since this updates model state / right-side vector PDF rather than SSE's deferred page pass).
    func handlePageUpdatedFromSSE(page: Int, status: String, sentenceIds: [String], message: String) {
        guard page >= 1, page <= pageCount else { return }
        if status == "retranslated" {
            let ids = sentenceIds.isEmpty ? Array(retranslatingSentenceIDs) : sentenceIds
            for sid in ids {
                retranslatingSentenceIDs.remove(sid)
                retranslatePollTasks[sid]?.cancel()
                retranslatePollTasks[sid] = nil
            }
            Task { [weak self] in
                guard let self, !self.tornDown else { return }
                await self.refreshPage(page)
                self.scheduleTranslatedPDFRefresh()
                self.retranslateRefreshTick &+= 1
            }
        } else if status == "retranslate_error" {
            for sid in sentenceIds {
                retranslatingSentenceIDs.remove(sid)
                retranslatePollTasks[sid]?.cancel()
                retranslatePollTasks[sid] = nil
            }
            if retranslatingPages.contains(page) { retranslatingPages.remove(page) }
            showStatus("重译未完成：\(message.isEmpty ? "请稍后重试" : message)")
        } else if status == "done", retranslatingPages.contains(page) {
            retranslatingPages.remove(page)
            Task { [weak self] in
                guard let self, !self.tornDown else { return }
                await self.refreshPage(page)
                self.scheduleTranslatedPDFRefresh()
            }
        }
    }

    func retranslatePage(page: Int) async throws {
        if retranslatingPages.contains(page) {
            showStatus("第 \(page) 页正在重译中…")
            return
        }
        retranslatingPages.insert(page)
        do {
            _ = try await api.sendJSON("POST", "/api/documents/\(docId)/pages/\(page)/retranslate", json: ["include_manual": false], timeout: 20)
            showStatus("已开始重译第 \(page) 页，译文将实时更新（保留人工修改）")
            await refreshPage(page)
        } catch {
            retranslatingPages.remove(page)
            throw error
        }
    }

    func mergeWithNext(item: SentenceGroup) async throws -> EditTarget? {
        let meta = pageMetas[item.pageNumber]
        var ids = item.sentenceIds
        var affected: Set<Int> = [item.pageNumber]
        if let idx = meta?.items.firstIndex(where: { $0.id == item.id }), idx + 1 < (meta?.items.count ?? 0) {
            let next = meta!.items[idx + 1]
            ids += next.sentenceIds
        } else if item.pageNumber < pageCount {
            let nextPage = item.pageNumber + 1
            if pageMetas[nextPage] == nil { await refreshPage(nextPage) }
            if let next = pageMetas[nextPage]?.items.first {
                ids += next.sentenceIds
                affected.insert(nextPage)
            }
        }
        guard ids.count >= 2 else { return nil }
        try await api.mergeSentences(docId: docId, sentenceIds: ids)
        await refreshPages(affected)
        if let merged = pageMetas[item.pageNumber]?.items.first(where: { Set($0.sentenceIds) == Set(ids) }) {
            return .group(merged)
        }
        return nil
    }

    func split(item: SentenceGroup, parts: [String]) async throws {
        let cleaned = parts.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        guard cleaned.count >= 2 else {
            throw APIError.httpStatus(400, "拆分译文至少需要 2 个非空片段（每行一段）。", "INVALID_SPLIT_PARTS")
        }
        try await api.splitGroup(docId: docId, groupId: item.id, parts: cleaned)
        await afterEditApplied(pages: [item.pageNumber])
    }

    func resetAlignment(item: SentenceGroup) async throws {
        try await api.resetAlignment(docId: docId, groupId: item.id)
        await afterEditApplied(pages: [item.pageNumber])
    }

    func history(for target: EditTarget) async throws -> [HistoryEntry] {
        let sid = target.item?.firstSentenceId ?? ""
        guard !sid.isEmpty else { return [] }
        return try await api.fetchHistory(sentenceId: sid)
    }

    func restoreHistory(target: EditTarget, historyId: String) async throws {
        let sid = target.item?.firstSentenceId ?? ""
        guard !sid.isEmpty else { return }
        try await api.restoreHistory(sentenceId: sid, historyId: historyId)
        await afterEditApplied(pages: [target.page])
    }

    func resumeTranslation() async throws {
        try await api.resumeTask(docId: docId)
        showStatus("已继续翻译")
        if let fresh = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(docId)") {
            doc = fresh
        }
        scheduleTranslatedPDFRefresh()
    }

    func pauseTranslation() async throws {
        try await api.pauseTask(docId: docId)
        showStatus("已暂停翻译（已保存译文保留）")
        if let fresh = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(docId)") {
            doc = fresh
        }
    }

    func confirmDocCompleted() async throws {
        try await api.confirmCompletion(docId: docId)
        showStatus("已确认为已完成")
    }

    func teardown() {
        if tornDown { return }
        tornDown = true
        startTask?.cancel()
        prefetchTask?.cancel()
        pdfRefreshTask?.cancel()
        sseThrottleTask?.cancel()
        fullPollTask?.cancel()
        positionSaveTask?.cancel()
        statusClearTask?.cancel()
        for t in retranslatePollTasks.values { t.cancel() }
        retranslatePollTasks.removeAll()
        retranslatingSentenceIDs.removeAll()
        retranslatingPages.removeAll()
        for url in ownedTempFiles {
            try? FileManager.default.removeItem(at: url)
        }
        ownedTempFiles.removeAll()
        originalDoc = nil
        translatedDoc = nil
        pageMetas.removeAll()
        pageOverrides.removeAll()
        pageOverrideDocs.removeAll()
    }
}
