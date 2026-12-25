import Foundation
import AppKit
import Combine

enum BuildCapabilities {
    /// Intel x86_64 builds intentionally omit llama.cpp & OCR components; local CTranslate2 NMT + external API only.
    static var supportsLocalLlama: Bool {
        #if arch(x86_64)
        return false
        #else
        return true
        #endif
    }
}

struct ProviderSwitchPrompt: Identifiable {
    let id = UUID()
    let oldLabel: String
    let newLabel: String
    let items: [String]
    let onChoose: (_ choice: String) -> Void  // "release" | "keep" | "cancel"
}

final class _SwitchContBox {
    private var cont: CheckedContinuation<Bool, Never>?
    init(_ c: CheckedContinuation<Bool, Never>) { self.cont = c }
    func finish(_ value: Bool) {
        if let c = cont {
            cont = nil
            c.resume(returning: value)
        }
    }
}

enum LibraryScope: Equatable, Hashable {
    case all
    case recent
    case trash
    case folder(String)
}

@MainActor
final class AppState: ObservableObject {
    let sidecar = SidecarManager()

    @Published private(set) var sidecarState: SidecarState = .idle
    @Published var api: APIClient?

    // Library
    @Published var scope: LibraryScope = .all
    @Published var folders: [FolderItem] = []
    @Published var documents: [DocumentItem] = []
    @Published var librarySummary = (all: 0, recent: 0, uncategorized: 0, trash: 0)
    @Published var libraryLoading = false
    @Published var searchText = ""
    @Published var sortBy = "created_at"
    @Published var sortOrder = "desc"
    @Published var statusFilter = "all"

    // Tabs
    @Published var tabCollection = TabCollection()
    @Published private(set) var mountedDocIds: [String] = []
    private var readerModels: [String: ReaderTabModel] = [:]

    // Model & onboarding
    @Published var modelStatus: ModelStatusSnapshot?
    @Published var backendConnected = false
    @Published var showOnboardingBanner = false
    @Published var installingModel = false

    // Global feedback
    @Published var providerSwitchPrompt: ProviderSwitchPrompt?
    @Published var toastText: String?
    private var toastTask: Task<Void, Never>?
    private var searchDebounce: Task<Void, Never>?
    private var libraryDebounce: Task<Void, Never>?
    private var lastLibraryRefreshAt: Date = .distantPast
    private var statusTimer: Timer?
    private var sse: SSEClient?
    private var cancellables = Set<AnyCancellable>()

    init() {
        sidecar.$state
            .receive(on: DispatchQueue.main)
            .sink { [weak self] s in
                guard let self else { return }
                self.sidecarState = s
                self.handleSidecarState(s)
            }
            .store(in: &cancellables)
    }

    deinit {
        statusTimer?.invalidate()
        sse?.stop()
    }

    private func handleSidecarState(_ state: SidecarState) {
        switch state {
        case .ready(let url):
            if api?.baseURL != url {
                sse?.stop()
                api = APIClient(baseURL: url)
                sse = SSEClient(baseURL: url)
                sse?.start { [weak self] event, payload in
                    self?.handleSSE(event: event, payload: payload)
                }
            }
            backendConnected = true
            Task { [weak self] in
                await self?.bootstrap()
                self?.startModelPolling()
            }
        case .failed:
            backendConnected = false
        case .idle, .starting:
            break
        }
    }

    func startSidecarIfNeeded() {
        sidecar.startIfNeeded()
    }

    func retrySidecar() {
        backendConnected = false
        sidecar.retryStart()
    }

    func shutdown() {
        sse?.stop()
        statusTimer?.invalidate()
        for m in readerModels.values { m.teardown() }
        readerModels.removeAll()
        mountedDocIds.removeAll()
        Task { await sidecar.stopAsync(timeout: 10) }
    }

    // MARK: - Bootstrap & Polling

    private func bootstrap() async {
        await refreshLibrary()
        await refreshModelStatus()
        // Reading-first: do not auto-pop model download banners when opening the app to read papers.
        // Users can install or switch local models anytime in Settings -> 本地模型.
        showOnboardingBanner = false
    }

    private func startModelPolling() {
        statusTimer?.invalidate()
        statusTimer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self, self.api != nil else { return }
                await self.refreshModelStatus()
            }
        }
        if let t = statusTimer { RunLoop.main.add(t, forMode: .common) }
    }

    func refreshModelStatus() async {
        guard let api else { return }
        do {
            let s = try await api.fetchModelStatus()
            modelStatus = s
            backendConnected = true
            if s.provider == "external_api" || s.serverRunning {
                // Keep onboarding banner only if explicitly unresolved; if model healthy and onboarding not done,
                // keep banner until user clicks 开始使用 or model installed so first-run guidance remains clear.
                if s.state == "running" && installingModel {
                    installingModel = false
                    showOnboardingBanner = false
                    try? await api.completeOnboarding()
                }
            }
            if showOnboardingBanner && installingModel {
                if !s.downloadActive && s.state != "installing" && s.state != "starting" {
                    // Poll a few cycles before declaring finished.
                }
            }
        } catch {
            // Do not immediately mark grey on one transient timeout while requests are active.
        }
    }

    func installLocalModel() async {
        guard let api, !installingModel else { return }
        installingModel = true
        showToast("已开始准备本地翻译模型（自动识别本机缓存或校验下载）…")
        do {
            try await api.installModel()
            // Poll download/install progress until model running or idle-after-install.
            for _ in 0..<600 {
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                await refreshModelStatus()
                if let s = modelStatus, s.state == "running", s.serverRunning {
                    installingModel = false
                    showOnboardingBanner = false
                    try? await api.completeOnboarding()
                    showToast("本地翻译模型已就绪")
                    return
                }
            }
            installingModel = false
            showToast("模型准备耗时较长，可稍后在设置中查看进度")
        } catch {
            installingModel = false
            showToast(error.localizedDescription)
        }
    }

    func skipOnboardingBanner() async {
        showOnboardingBanner = false
        try? await api?.completeOnboarding()
    }

    func switchProviderLocal() async {
        _ = await requestProviderSwitch(to: "llama_cpp") { autoStop in
            try await self.api?.updateModelSettings(["provider": "llama_cpp"], autoStopLlama: autoStop)
        }
    }

    // MARK: - Per-provider OCR switch release prompt (provider switches release only what target no longer uses)

    /// Pure rule for what becomes unneeded after switching provider:
    /// - Local llama translation service becomes unneeded iff leaving llama_cpp to a non-llama target.
    /// - OCR model becomes unneeded iff source route had OCR enabled and target route does NOT have its own OCR flag on.
    static func switchReleasePlan(oldProvider: String, oldOcr: Bool, newProvider: String, newOcr: Bool) -> (llm: Bool, ocr: Bool) {
        let llm = (oldProvider == "llama_cpp" && newProvider != "llama_cpp")
        let ocr = (oldOcr && !newOcr)
        return (llm, ocr)
    }

    static func releaseItemNames(llm: Bool, ocr: Bool) -> [String] {
        var items: [String] = []
        if llm { items.append("本地 llama 翻译服务") }
        if ocr { items.append("OCR 识别模型") }
        return items
    }

    static func providerShortLabel(_ p: String) -> String {
        switch p {
        case "ct2_nmt": return "本地机翻"
        case "external_api": return "第三方 API"
        default: return "本地大模型"
        }
    }

    /// Shared prompt resolution with Web providerSwitch.ts:
    /// external_api route always releases local llama by product rule, so llama release is mandatory
    /// (never offered as a keep option) and the optional dialog asks ONLY about OCR when needed.
    static func resolveSwitchPrompt(oldProvider: String, oldOcr: Bool, newProvider: String, newOcr: Bool)
        -> (mandatoryLlm: Bool, promptLlm: Bool, promptOcr: Bool, items: [String]) {
        let raw = switchReleasePlan(oldProvider: oldProvider, oldOcr: oldOcr, newProvider: newProvider, newOcr: newOcr)
        let mandatoryLlm = (newProvider == "external_api" && raw.llm)
        let promptLlm = raw.llm && !mandatoryLlm
        let promptOcr = raw.ocr
        return (mandatoryLlm, promptLlm, promptOcr, releaseItemNames(llm: promptLlm, ocr: promptOcr))
    }

    @MainActor
    @discardableResult
    func requestProviderSwitch(to newProvider: String, switchAction: @escaping (_ autoStopLlama: Bool) async throws -> Void) async -> Bool {
        guard let api else { return false }
        let oldProvider = modelStatus?.provider ?? "ct2_nmt"
        if oldProvider == newProvider {
            do {
                try await switchAction(true)
                await refreshModelStatus()
                return true
            } catch {
                return false
            }
        }

        // Fetch independent per-route OCR flags so both source and target settings are evaluated independently.
        var oldOcr = false
        var newOcr = false
        if let obj = try? await api.getJSON("/api/settings"),
           let s = obj["settings"] as? [String: Any],
           let tr = s["translation"] as? [String: Any] {
            func flagFor(_ p: String) -> Bool {
                if p == "ct2_nmt" { return (tr["ocr_enabled_nmt"] as? Bool) ?? false }
                if p == "external_api" { return (tr["ocr_enabled_api"] as? Bool) ?? false }
                return (tr["ocr_enabled_llama"] as? Bool) ?? false
            }
            oldOcr = flagFor(oldProvider)
            newOcr = flagFor(newProvider)
        }

        let promptPlan = Self.resolveSwitchPrompt(oldProvider: oldProvider, oldOcr: oldOcr, newProvider: newProvider, newOcr: newOcr)
        if promptPlan.items.isEmpty {
            do {
                if promptPlan.mandatoryLlm { try? await api.stopModel() }
                try await switchAction(true)
                await refreshModelStatus()
                return true
            } catch {
                return false
            }
        }

        return await withCheckedContinuation { (cont: CheckedContinuation<Bool, Never>) in
            let box = _SwitchContBox(cont)
            let p = ProviderSwitchPrompt(oldLabel: Self.providerShortLabel(oldProvider), newLabel: Self.providerShortLabel(newProvider), items: promptPlan.items) { choice in
                self.providerSwitchPrompt = nil
                Task { @MainActor in
                    if choice == "cancel" {
                        box.finish(false)
                        return
                    }
                    let release = (choice == "release")
                    do {
                        if release {
                            if promptPlan.mandatoryLlm || promptPlan.promptLlm { try? await api.stopModel() }
                            if promptPlan.promptOcr { try? await api.stopOCRModel() }
                        } else if promptPlan.mandatoryLlm {
                            try? await api.stopModel()
                        }
                        // Dialog already handled release explicitly (or user chose keep): never let backend silently auto-stop.
                        try await switchAction(false)
                        await self.refreshModelStatus()
                        box.finish(true)
                    } catch {
                        box.finish(false)
                    }
                }
            }
            self.providerSwitchPrompt = p
        }
    }

    // MARK: - SSE

    func handleSSE(event: String, payload: [String: Any]) {
        if event.hasPrefix("model.") || event == "model.status" {
            Task { await refreshModelStatus() }
        }
        let partialFlag = (payload["partial_batch"] as? Bool) ?? ((payload["partial_batch"] as? NSNumber)?.boolValue ?? false)
        let isPartialBatchPageEvent = (event == "page.updated" && partialFlag)

        // Library HTTP reconciliation only on page-finish / status / folder / parse events (throttled 2s).
        // Batch-level progress patches are applied in memory below with zero extra HTTP requests.
        if event.contains("library") || event.contains("document") || event.contains("task") || event.contains("folders")
            || event.hasPrefix("parse.") || event == "page.status" || (event == "page.updated" && !isPartialBatchPageEvent) {
            scheduleLibraryRefresh()
        }

        guard let docId = payload["document_id"] as? String else { return }

        // 1. Real-time progress patches directly from SSE payload (0 extra HTTP requests).
        if let patch = (payload["doc"] as? [String: Any]) ?? (payload["document"] as? [String: Any]) {
            if let m = readerModels[docId] {
                m.doc = m.doc.applyingProgressPatch(patch)
            }
            if let idx = documents.firstIndex(where: { $0.id == docId }) {
                let next = documents[idx].applyingProgressPatch(patch)
                if next != documents[idx] { documents[idx] = next }
            }
        }

        // 2. Reader content updates (now that envelope is unwrapped, document_id is always present).
        if let model = readerModels[docId] {
            if event == "vector_pdf.ready" {
                Task { await model.handleFullVectorPDFReadyFromSSE() }
            } else if event == "page.updated" || event == "page.status" || event.contains("layout_updated") || event == "sentence.updated" {
                let page = (payload["page_number"] as? NSNumber)?.intValue ?? 0
                if event == "page.updated", let st = payload["status"] as? String, st.hasPrefix("retranslate") || st == "retranslated" {
                    let sids = (payload["sentence_ids"] as? [String]) ?? []
                    let msg = (payload["message"] as? String) ?? ""
                    model.handlePageUpdatedFromSSE(page: page, status: st, sentenceIds: sids, message: msg)
                }
                model.scheduleSSERefresh(pages: page > 0 ? [page] : [])
            }
        }

        // 3. Task lifecycle transitions (finish / pause / stop) refresh doc + visible pages + one background full PDF pass.
        if event == "task.finished" || event == "task.updated" {
            if let model = readerModels[docId] {
                Task { await model.handleTranslationStateTransition() }
            }
            scheduleLibraryRefresh(forceNow: true)
        } else if event == "document.updated", let reason = payload["reason"] as? String,
                  ["task_finished", "paused", "task_stopped_cycle"].contains(reason) {
            if let model = readerModels[docId] {
                Task { await model.handleTranslationStateTransition() }
            }
            scheduleLibraryRefresh(forceNow: true)
        }
    }

    private func scheduleLibraryRefresh(forceNow: Bool = false) {
        let now = Date()
        if forceNow {
            libraryDebounce?.cancel()
            libraryDebounce = nil
            lastLibraryRefreshAt = now
            Task { [weak self] in await self?.refreshLibrary(silent: true) }
            return
        }
        if now.timeIntervalSince(lastLibraryRefreshAt) >= 2.0 {
            lastLibraryRefreshAt = now
            libraryDebounce?.cancel()
            libraryDebounce = nil
            Task { [weak self] in await self?.refreshLibrary(silent: true) }
        } else if libraryDebounce == nil {
            let wait = max(0.3, 2.0 - now.timeIntervalSince(lastLibraryRefreshAt))
            libraryDebounce = Task { [weak self] in
                try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                guard let self, !Task.isCancelled else { return }
                self.libraryDebounce = nil
                self.lastLibraryRefreshAt = Date()
                await self.refreshLibrary(silent: true)
            }
        }
    }

    // MARK: - Library actions

    var currentFolderIdForUpload: String? {
        if case .folder(let fid) = scope { return fid }
        return nil
    }

    func selectScope(_ s: LibraryScope) {
        scope = s
        Task { await refreshLibrary() }
    }

    func setSearch(_ text: String) {
        searchText = text
        searchDebounce?.cancel()
        searchDebounce = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 260_000_000)
            guard let self, !Task.isCancelled else { return }
            await self.refreshLibrary(silent: true)
        }
    }

    func refreshLibrary(silent: Bool = false) async {
        guard let api else { return }
        if !silent { libraryLoading = true }
        defer { if !silent { libraryLoading = false } }

        async let foldersReq = api.fetchFolders()
        async let summaryReq = api.fetchLibrarySummary()

        let viewParam: String
        let folderIdParam: String?
        switch scope {
        case .all:
            viewParam = searchText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "uncategorized" : "all"
            folderIdParam = nil
        case .recent:
            viewParam = "recent"
            folderIdParam = nil
        case .trash:
            viewParam = "trash"
            folderIdParam = nil
        case .folder(let fid):
            viewParam = "folder"
            folderIdParam = fid
        }

        async let docsReq = api.fetchDocuments(
            view: viewParam,
            folderId: folderIdParam,
            search: searchText,
            sortBy: sortBy,
            sortOrder: sortOrder,
            statusFilter: statusFilter
        )

        do {
            let (f, sum, docs) = try await (foldersReq, summaryReq, docsReq)
            folders = f
            librarySummary = (sum.all, sum.recent, sum.uncategorized, sum.trash)
            documents = docs.items
            // Keep open tab titles fresh when auto-titles finish extracting.
            for d in docs.items {
                tabCollection.updateTitle(docId: d.id, title: d.displayTitle)
                if let m = readerModels[d.id], m.doc != d {
                    m.doc = d
                }
            }
        } catch {
            if !silent { showToast(error.localizedDescription) }
        }
    }

    func createFolder(name: String) async -> Bool {
        let clean = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty, let api else { return false }
        do {
            try await api.createFolder(name: clean)
            await refreshLibrary(silent: true)
            showToast("已创建文件夹「\(clean)」")
            return true
        } catch {
            showToast(error.localizedDescription)
            return false
        }
    }

    func uploadPDFs(_ urls: [URL]) async {
        guard let api, !urls.isEmpty else { return }
        var pdfs = urls.filter { $0.pathExtension.lowercased() == "pdf" }
        // Expand directories dropped onto library
        for u in urls where u.hasDirectoryPath {
            if let contents = try? FileManager.default.contentsOfDirectory(at: u, includingPropertiesForKeys: nil) {
                pdfs += contents.filter { $0.pathExtension.lowercased() == "pdf" }
            }
        }
        pdfs = Array(NSOrderedSet(array: pdfs)) as? [URL] ?? pdfs
        guard !pdfs.isEmpty else {
            showToast("请选择 PDF 格式的文献文件")
            return
        }
        var okCount = 0
        var firstDoc: DocumentItem?
        for url in pdfs {
            do {
                let d = try await api.uploadPDF(fileURL: url, folderId: currentFolderIdForUpload)
                okCount += 1
                if firstDoc == nil { firstDoc = d }
            } catch {
                showToast("\(url.lastPathComponent)：\(error.localizedDescription)")
            }
        }
        await refreshLibrary(silent: true)
        if okCount > 0 {
            showToast(okCount == 1 ? "已上传，正在自动解析与翻译" : "已上传 \(okCount) 篇文献，正在后台处理")
        }
    }

    func confirmDocument(_ doc: DocumentItem) async {
        try? await api?.confirmCompletion(docId: doc.id)
        await refreshLibrary(silent: true)
    }

    func resumeDocument(_ doc: DocumentItem) async {
        do {
            try await api?.resumeTask(docId: doc.id)
            showToast("已继续翻译")
            await refreshLibrary(silent: true)
        } catch {
            showToast(error.localizedDescription)
        }
    }

    func pauseDocument(_ doc: DocumentItem) async {
        try? await api?.pauseTask(docId: doc.id)
        await refreshLibrary(silent: true)
        showToast("已暂停翻译（已完成译文保留）")
    }

    func retryDocumentTask(_ doc: DocumentItem) async {
        do {
            try await api?.retryTask(docId: doc.id)
            showToast("已加入翻译队列")
            await refreshLibrary(silent: true)
        } catch {
            showToast(error.localizedDescription)
        }
    }

    func trashDocument(_ doc: DocumentItem) async {
        do {
            try await api?.trashDocument(id: doc.id)
            closeTabs(forDocId: doc.id)
            await refreshLibrary(silent: true)
            showToast("已移入回收站（可在回收站恢复）")
        } catch {
            showToast(error.localizedDescription)
        }
    }

    func restoreDocument(_ doc: DocumentItem) async {
        do {
            try await api?.restoreDocument(id: doc.id)
            await refreshLibrary(silent: true)
            showToast("已恢复文献")
        } catch {
            showToast("恢复失败：\(error.localizedDescription)")
        }
    }

    /// Permanently deletes a trashed document (DB cascade + physical PDF cleanup via backend).
    /// Confirmation dialog is owned by the view layer so this method stays non-blocking and testable.
    func permanentlyDeleteDocument(_ doc: DocumentItem) async {
        do {
            _ = try await api?.permanentlyDeleteDocument(id: doc.id)
            closeTabs(forDocId: doc.id)
            await refreshLibrary(silent: true)
            showToast("已永久删除")
        } catch {
            showToast("删除失败：\(error.localizedDescription)")
        }
    }

    func moveDocument(_ doc: DocumentItem, toFolder folderId: String?) async {
        do {
            try await api?.patchDocument(id: doc.id, fields: ["folder_id": folderId as Any])
            await refreshLibrary(silent: true)
        } catch {
            showToast(error.localizedDescription)
        }
    }

    // MARK: - Multi-document tabs

    var selectedTabId: String { tabCollection.selectedID }

    func readerModel(for docId: String) -> ReaderTabModel? {
        readerModels[docId]
    }

    func openDocument(_ doc: DocumentItem) {
        guard let api else { return }
        let tabId = tabCollection.openDocument(docId: doc.id, title: doc.displayTitle)
        if readerModels[doc.id] == nil {
            let model = ReaderTabModel(doc: doc, api: api)
            model.onTitleChanged = { [weak self] newTitle in
                self?.tabCollection.updateTitle(docId: doc.id, title: newTitle)
            }
            readerModels[doc.id] = model
            model.start()
        } else if let m = readerModels[doc.id] {
            m.doc = doc
        }
        syncMountedIds(preferring: tabId)
    }

    func openDocumentById(_ docId: String) async {
        if let m = readerModels[docId] {
            let tabId = tabCollection.openDocument(docId: docId, title: m.doc.displayTitle)
            syncMountedIds(preferring: tabId)
            return
        }
        if let doc = documents.first(where: { $0.id == docId }) {
            openDocument(doc)
            return
        }
        guard let api, let doc = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(docId)") else { return }
        openDocument(doc)
    }

    private func closeTabs(forDocId docId: String) {
        tabCollection.closeTab(id: "doc:\(docId)")
        readerModels[docId]?.teardown()
        readerModels.removeValue(forKey: docId)
        syncMountedIds()
    }

    func selectTab(id: String) {
        tabCollection.select(id)
        if id.hasPrefix("doc:"), let m = readerModels[String(id.dropFirst(4))] {
            Task { await refreshDocumentMetaIfNeeded(m) }
        }
    }

    private func refreshDocumentMetaIfNeeded(_ m: ReaderTabModel) async {
        // No blocking work on switch; refresh lightweight status only.
        if m.doc.status == "translating" || m.doc.isParsing {
            if let fresh = try? await api?.getDecoded(DocumentItem.self, "/api/documents/\(m.docId)") {
                m.doc = fresh
            }
        }
    }

    func closeTab(id: String) {
        let closingDocId = tabCollection.tabs.first(where: { $0.id == id })?.docId
        tabCollection.closeTab(id: id)
        if let docId = closingDocId, !tabCollection.tabs.contains(where: { $0.docId == docId }) {
            readerModels[docId]?.teardown()
            readerModels.removeValue(forKey: docId)
        }
        syncMountedIds()
    }

    func togglePinTab(id: String) {
        tabCollection.togglePin(id: id)
        syncMountedIds()
    }

    func closeOtherTabs(keeping id: String) {
        tabCollection.closeOtherTabs(keeping: id)
        pruneUnmounted()
        syncMountedIds()
    }

    func closeTabsToRight(of id: String) {
        tabCollection.closeTabsToRight(of: id)
        pruneUnmounted()
        syncMountedIds()
    }

    func closeAllDocuments() {
        tabCollection.closeAllDocuments()
        for (_, m) in readerModels { m.teardown() }
        readerModels.removeAll()
        mountedDocIds = []
    }

    private func pruneUnmounted() {
        let activeDocIds = Set(tabCollection.documentTabs.compactMap { $0.docId })
        for (k, m) in readerModels where !activeDocIds.contains(k) {
            m.teardown()
            readerModels.removeValue(forKey: k)
        }
    }

    private func syncMountedIds(preferring _: String? = nil) {
        // Keep mounted readers in exact tab order for stable ZStack identity.
        mountedDocIds = tabCollection.documentTabs.compactMap { $0.docId }
    }

    func showToast(_ text: String) {
        toastText = text
        toastTask?.cancel()
        toastTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 3_500_000_000)
            if !Task.isCancelled { self?.toastText = nil }
        }
    }

    func revealDataDirectory() async {
        guard let api, let env = try? await api.fetchSettingsEnvelope(), let dir = env.app.dataDir else { return }
        NSWorkspace.shared.open(URL(fileURLWithPath: dir))
    }
}
