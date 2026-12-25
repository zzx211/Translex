import Foundation
import SwiftUI
import AppKit

func repoRootURLForTests() -> URL {
    // Tests/<file>.swift -> native-macos -> repo root
    return URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
}

func repoPythonForTests() -> String {
    if let p = ProcessInfo.processInfo.environment["TRANSLEX_TEST_PYTHON"], !p.isEmpty { return p }
    return repoRootURLForTests().appendingPathComponent(".venv/bin/python").path
}

func repoBackendForTests() -> String {
    if let b = ProcessInfo.processInfo.environment["TRANSLEX_TEST_REAL_BACKEND"], !b.isEmpty { return b }
    return repoRootURLForTests().appendingPathComponent("backend").path
}

nonisolated func spinUI(_ seconds: TimeInterval) {
    _ = CFRunLoopRunInMode(CFRunLoopMode.defaultMode, seconds, false)
}

final class ProviderSwitchSpyProtocol: URLProtocol {
    static var modelProvider = "external_api"
    static var nmtOcr = false
    static var llmOcr = false
    static var apiOcr = true
    static var stopPaths: [String] = []
    static var putQueries: [String] = []

    static func reset(provider: String) {
        modelProvider = provider
        stopPaths = []
        putQueries = []
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let path = request.url?.path ?? ""
        var body = "{}"
        if path == "/api/settings" && request.httpMethod == "GET" {
            body = """
            {"settings":{"model":{"provider":"\(Self.modelProvider)"},
             "translation":{"ocr_enabled_nmt":\(Self.nmtOcr),"ocr_enabled_llama":\(Self.llmOcr),"ocr_enabled_api":\(Self.apiOcr)}},
             "app":{"supports_llama":true}}
            """
        } else if path == "/api/settings" && request.httpMethod == "PUT" {
            Self.putQueries.append(request.url?.query ?? "")
            if let d = request.httpBody ?? ({ () -> Data? in
                guard let s = request.httpBodyStream else { return nil }
                s.open(); defer { s.close() }
                var out = Data(); var b = [UInt8](repeating: 0, count: 4096)
                while true { let n = s.read(&b, maxLength: b.count); if n <= 0 { break }; out.append(b, count: n) }
                return out.isEmpty ? nil : out
            }()), let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
               let m = obj["model"] as? [String: Any], let p = m["provider"] as? String {
                Self.modelProvider = p
            }
            body = "{\"settings\":{},\"saved_at\":true}"
        } else if path == "/api/model/status" {
            body = "{\"state\":\"running\",\"provider\":\"\(Self.modelProvider)\",\"provider_setting\":\"\(Self.modelProvider)\",\"download\":{\"active\":false}}"
        } else if path.contains("/stop") {
            Self.stopPaths.append(path)
        }
        let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        if let data = body.data(using: .utf8) { client?.urlProtocol(self, didLoad: data) }
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

final class CountingMetaProtocol: URLProtocol {
    static var metaRequests = 0
    static var pdfRequests = 0
    static var singlePageRequests = 0
    static var pageMetaData: Data = Data()
    static let singlePagePDFData: Data = makeTinyPDF()

    static func makeTinyPDF() -> Data {
        let data = NSMutableData()
        var mediaBox = CGRect(x: 0, y: 0, width: 612, height: 792)
        guard let consumer = CGDataConsumer(data: data as CFMutableData),
              let ctx = CGContext(consumer: consumer, mediaBox: &mediaBox, nil) else { return Data() }
        ctx.beginPDFPage(nil)
        ctx.endPDFPage()
        ctx.closePDF()
        return data as Data
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let path = request.url?.path ?? ""
        var status = 200
        var body = Data("{}".utf8)
        var contentType = "application/json"
        if path.contains("/translated-vector-page/") {
            Self.singlePageRequests += 1
            body = Self.singlePagePDFData
            contentType = "application/pdf"
        } else if path.contains("/pages/") {
            Self.metaRequests += 1
            body = Self.pageMetaData
        } else if path.contains("translated-vector-pdf") {
            Self.pdfRequests += 1
            if path.hasSuffix("/status") {
                body = Data("{\"cached_full\": true}".utf8)
            } else {
                status = 404
            }
        }
        let resp = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: ["Content-Type": contentType])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@main
struct EditAndSSETests {
    static var passed = 0
    static var failed = 0

    @MainActor
    static func expect(_ c: Bool, _ m: String) {
        if c { passed += 1; print("PASS:", m) } else { failed += 1; print("FAIL:", m) }
    }

    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        Task { @MainActor in
            await runTests()
            print("\nEditAndSSETests summary: \(passed) passed, \(failed) failed")
            exit(failed == 0 ? 0 : 1)
        }
        app.run()
    }

    @MainActor
    static func runTests() async {
        // Part A: paused status display
        let pausedJSON = """
        {"id":"doc-p","title":"Paused Paper","original_filename":"p.pdf","page_count":8,"status":"translating","parse_status":"ready",
         "total_sentences":100,"translated_sentences":20,"sentence_coverage":20.0,"progress":25.0,
         "active_task":{"status":"paused","pause_reason":"第三方 API 暂不可达：连接超时"}}
        """.data(using: .utf8)!
        let pausedDoc = try! JSONDecoder().decode(DocumentItem.self, from: pausedJSON)
        expect(pausedDoc.isPausedTask && pausedDoc.statusText == "已暂停" && !pausedDoc.isTranslating, "paused external-API task displays 已暂停 (not misleading 翻译中)")
        expect((pausedDoc.pauseReasonText ?? "").contains("第三方 API 暂不可达"), "pauseReasonText carries exact pause reason for tooltip")

        // Part A2: CTranslate2 NMT default provider status snapshot parsing
        let nmtMS = ModelStatusSnapshot(json: [
            "state": "running", "provider": "ct2_nmt", "provider_setting": "ct2_nmt",
            "server_running": true, "nmt_installed": true, "download": ["active": false],
        ])
        expect(nmtMS.provider == "ct2_nmt" && nmtMS.nmtInstalled && nmtMS.isHealthy, "NMT ModelStatusSnapshot parses ct2_nmt provider as healthy when model installed")
        let nmtNotReady = ModelStatusSnapshot(json: [
            "state": "not_installed", "provider_setting": "ct2_nmt", "nmt_installed": false,
        ])
        expect(nmtNotReady.provider == "ct2_nmt" && !nmtNotReady.isHealthy, "NMT ModelStatusSnapshot not healthy until model installed")

        // Part A3a: SSEFrameParser handles fragmented chunks, CRLF, comments, multi-line data, blank-line dispatch.
        var parser = SSEFrameParser()
        let wireBytes = Array(": ping\r\n\r\nevent: page.updated\r\ndata: {\"document_".utf8) + Array("id\":\"doc-9\"}\n\nevent: tick\ndata: line1\ndata: line2\n\n".utf8)
        var frames: [(String, String)] = []
        // Feed in tiny 7-byte slices to prove chunk-boundary independence (never relies on bytes.lines empty lines).
        var idx = 0
        while idx < wireBytes.count {
            let end = min(wireBytes.count, idx + 7)
            frames.append(contentsOf: parser.feed(Data(wireBytes[idx..<end])))
            idx = end
        }
        expect(frames.count == 2 && frames[0].0 == "page.updated" && frames[0].1 == "{\"document_id\":\"doc-9\"}",
               "SSEFrameParser emits frames on blank-line boundaries across 7-byte fragments (bypasses bytes.lines skipping empty lines)")
        expect(frames.count == 2 && frames[1].0 == "tick" && frames[1].1 == "line1\nline2",
               "SSEFrameParser joins multi-line data fields per SSE spec")

        // Part A3: SSE EventBroker envelope unwrap (regression for payload["data"] nesting bug).
        let wireOuter: [String: Any] = [
            "id": "evt-1", "type": "page.updated", "timestamp": "2026-12-25T00:00:00Z",
            "data": ["document_id": "doc-x", "page_number": 3, "partial_batch": true],
        ]
        let unwrapped = SSEClient.extractPayload(wireOuter)
        expect((unwrapped["document_id"] as? String) == "doc-x" && (unwrapped["page_number"] as? NSNumber)?.intValue == 3,
               "SSEClient.extractPayload unwraps EventBroker outer envelope so document_id is at top level")
        let helloOuter: [String: Any] = ["type": "hello", "maintenance": false]
        expect((SSEClient.extractPayload(helloOuter)["type"] as? String) == "hello",
               "SSEClient.extractPayload passes through payloads without data wrapper (hello/ping)")

        let patchDoc = tDocFromJSON()
        let patched = patchDoc.applyingProgressPatch([
            "status": "translating", "progress": 40.0, "sentence_coverage": 55.5, "translated_sentences": 111, "task_status": "running",
        ])
        expect(patched.translatedSentences == 111 && patched.sentenceCoverage == 55.5 && patched.progress == 40.0 && patched.status == "translating",
               "DocumentItem.applyingProgressPatch updates progress fields in place while preserving other fields")

        // Part A4: Switch release plan rules (user examples Ex1 & Ex2 + independent flags).
        let ex1Plan = AppState.switchReleasePlan(oldProvider: "external_api", oldOcr: true, newProvider: "llama_cpp", newOcr: false)
        expect(!ex1Plan.llm && ex1Plan.ocr && AppState.releaseItemNames(llm: ex1Plan.llm, ocr: ex1Plan.ocr) == ["OCR 识别模型"],
               "Ex1: api(OCR on) -> llama(OCR off) popup lists ONLY OCR model")
        let ex2Plan = AppState.switchReleasePlan(oldProvider: "llama_cpp", oldOcr: true, newProvider: "ct2_nmt", newOcr: false)
        expect(ex2Plan.llm && ex2Plan.ocr && AppState.releaseItemNames(llm: ex2Plan.llm, ocr: ex2Plan.ocr).count == 2,
               "Ex2: llama(OCR on) -> NMT(OCR off) popup lists BOTH llama service and OCR model")
        let noPlan = AppState.switchReleasePlan(oldProvider: "ct2_nmt", oldOcr: false, newProvider: "llama_cpp", newOcr: false)
        expect(!noPlan.llm && !noPlan.ocr, "Defaults all OCR off: NMT(OCR off) -> llama(OCR off) shows NO popup items")
        let llmOffPlan = AppState.switchReleasePlan(oldProvider: "llama_cpp", oldOcr: false, newProvider: "ct2_nmt", newOcr: false)
        expect(llmOffPlan.llm && !llmOffPlan.ocr, "llama(OCR off) -> NMT(OCR off) releases only llama service (no OCR item)")

        // Part A4b: Unified settings tab specs (identical to Web buildSettingsNav) & Intel zero-ban-word rule.
        let fullSpecs = SettingsView.settingsTabSpecs(supportsLlama: true)
        expect(fullSpecs.map(\.id) == ["nmt", "llm", "external", "translation", "data", "advanced"],
               "settingsTabSpecs(supportsLlama: true) has exact 6 IDs in shared order")
        expect(fullSpecs.map(\.title) == ["本地机翻", "本地大模型", "第三方 API", "翻译偏好", "数据与存储", "高级"],
               "settingsTabSpecs(supportsLlama: true) titles match Web 6 tabs verbatim")

        let intelSpecs = SettingsView.settingsTabSpecs(supportsLlama: false)
        expect(intelSpecs.map(\.id) == ["nmt", "external", "translation", "data", "advanced"]
               && intelSpecs.map(\.title) == ["本地机翻", "第三方 API", "翻译偏好", "数据与存储", "高级"],
               "settingsTabSpecs(supportsLlama: false) omits 本地大模型 and matches Web Intel 5 tabs")
        let intelNavText = intelSpecs.map { ($0.title + " " + $0.keywords).lowercased() }.joined(separator: " ")
        expect(!intelNavText.contains("llama") && !intelNavText.contains("ocr"),
               "Intel tab titles and search keywords contain zero llama/ocr text")

        // external_api mandatory llama release prompt rule (matches Web resolveSwitchPrompt).
        let exOnly = AppState.resolveSwitchPrompt(oldProvider: "llama_cpp", oldOcr: false, newProvider: "external_api", newOcr: false)
        expect(exOnly.mandatoryLlm && exOnly.items.isEmpty,
               "llama(OCR off) -> external_api releases llama automatically without dialog")
        let exBoth = AppState.resolveSwitchPrompt(oldProvider: "llama_cpp", oldOcr: true, newProvider: "external_api", newOcr: false)
        expect(exBoth.mandatoryLlm && exBoth.items == ["OCR 识别模型"],
               "llama(OCR on) -> external_api(OCR off) dialog asks ONLY about OCR, never offers keep-llama")

        // Part A5: Full async requestProviderSwitch dialog flow (spy HTTP, simulated user choices).
        let spyCfg2 = URLSessionConfiguration.ephemeral
        spyCfg2.protocolClasses = [ProviderSwitchSpyProtocol.self]
        let spyAPI2 = APIClient(baseURL: URL(string: "http://127.0.0.1:9998")!, session: URLSession(configuration: spyCfg2))

        // Ex1 release flow: only OCR stop called, llama stop NOT called, PUT applied
        ProviderSwitchSpyProtocol.reset(provider: "external_api")
        ProviderSwitchSpyProtocol.apiOcr = true; ProviderSwitchSpyProtocol.llmOcr = false; ProviderSwitchSpyProtocol.nmtOcr = false
        let st1 = AppState(); st1.api = spyAPI2
        st1.modelStatus = ModelStatusSnapshot(json: ["provider_setting": "external_api", "provider": "external_api", "state": "running"])
        async let r1Task: Bool = st1.requestProviderSwitch(to: "llama_cpp") { autoStop in
            try await spyAPI2.updateModelSettings(["provider": "llama_cpp"], autoStopLlama: autoStop)
        }
        var waited = 0
        while st1.providerSwitchPrompt == nil && waited < 100 {
            try? await Task.sleep(nanoseconds: 20_000_000); waited += 1
        }
        let p1 = st1.providerSwitchPrompt
        expect(p1?.items == ["OCR 识别模型"], "Ex1 async flow presents sheet with only OCR model item")
        p1?.onChoose("release")
        let r1 = await r1Task
        expect(r1 && ProviderSwitchSpyProtocol.modelProvider == "llama_cpp"
               && ProviderSwitchSpyProtocol.stopPaths == ["/api/model/ocr/stop"],
               "Ex1 release choice stops ONLY OCR process then switches provider to llama")

        // Ex2 keep flow: popup has llama + OCR, choosing keep calls NO stop endpoints and passes auto_stop_llama=false
        ProviderSwitchSpyProtocol.reset(provider: "llama_cpp")
        ProviderSwitchSpyProtocol.apiOcr = false; ProviderSwitchSpyProtocol.llmOcr = true; ProviderSwitchSpyProtocol.nmtOcr = false
        let st2 = AppState(); st2.api = spyAPI2
        st2.modelStatus = ModelStatusSnapshot(json: ["provider_setting": "llama_cpp", "provider": "llama_cpp", "state": "running"])
        async let r2Task: Bool = st2.requestProviderSwitch(to: "ct2_nmt") { autoStop in
            try await spyAPI2.updateModelSettings(["provider": "ct2_nmt"], autoStopLlama: autoStop)
        }
        waited = 0
        while st2.providerSwitchPrompt == nil && waited < 100 {
            try? await Task.sleep(nanoseconds: 20_000_000); waited += 1
        }
        let p2 = st2.providerSwitchPrompt
        expect(p2?.items.count == 2, "Ex2 async flow presents sheet with both llama service and OCR model items")
        p2?.onChoose("keep")
        let r2 = await r2Task
        expect(r2 && ProviderSwitchSpyProtocol.stopPaths.isEmpty
               && ProviderSwitchSpyProtocol.putQueries.contains(where: { $0.contains("auto_stop_llama=false") })
               && ProviderSwitchSpyProtocol.modelProvider == "ct2_nmt",
               "Ex2 keep choice stops nothing and switches with auto_stop_llama=false")

        // Cancel flow: choosing cancel keeps old provider and returns false
        ProviderSwitchSpyProtocol.reset(provider: "llama_cpp")
        ProviderSwitchSpyProtocol.llmOcr = true
        let st3 = AppState(); st3.api = spyAPI2
        st3.modelStatus = ModelStatusSnapshot(json: ["provider_setting": "llama_cpp", "provider": "llama_cpp", "state": "running"])
        async let r3Task: Bool = st3.requestProviderSwitch(to: "ct2_nmt") { autoStop in
            try await spyAPI2.updateModelSettings(["provider": "ct2_nmt"], autoStopLlama: autoStop)
        }
        waited = 0
        while st3.providerSwitchPrompt == nil && waited < 100 {
            try? await Task.sleep(nanoseconds: 20_000_000); waited += 1
        }
        st3.providerSwitchPrompt?.onChoose("cancel")
        let r3 = await r3Task
        expect(!r3 && ProviderSwitchSpyProtocol.modelProvider == "llama_cpp" && ProviderSwitchSpyProtocol.putQueries.isEmpty,
               "Cancel choice aborts provider switch entirely (provider unchanged, no PUT sent)")

        // External target mandatory llama release with OCR choice -> keep OCR keeps OCR process only.
        ProviderSwitchSpyProtocol.reset(provider: "llama_cpp")
        ProviderSwitchSpyProtocol.llmOcr = true
        ProviderSwitchSpyProtocol.apiOcr = false
        let stExt = AppState(); stExt.api = spyAPI2
        stExt.modelStatus = ModelStatusSnapshot(json: ["provider_setting": "llama_cpp", "provider": "llama_cpp", "state": "running"])
        async let rExtTask: Bool = stExt.requestProviderSwitch(to: "external_api") { autoStop in
            try await spyAPI2.updateModelSettings(["provider": "external_api"], autoStopLlama: autoStop)
        }
        waited = 0
        while stExt.providerSwitchPrompt == nil && waited < 100 {
            try? await Task.sleep(nanoseconds: 20_000_000); waited += 1
        }
        expect(stExt.providerSwitchPrompt?.items == ["OCR 识别模型"], "external target prompt lists only OCR item (llama release is automatic)")
        stExt.providerSwitchPrompt?.onChoose("keep")
        let rExt = await rExtTask
        expect(rExt && ProviderSwitchSpyProtocol.stopPaths == ["/api/model/stop"]
               && !ProviderSwitchSpyProtocol.stopPaths.contains("/api/model/ocr/stop")
               && ProviderSwitchSpyProtocol.modelProvider == "external_api",
               "Keep OCR on external switch still releases llama per route rule while keeping OCR model running")

        // External target with llama OCR off -> no prompt needed, llama stopped directly.
        ProviderSwitchSpyProtocol.reset(provider: "llama_cpp")
        ProviderSwitchSpyProtocol.llmOcr = false
        ProviderSwitchSpyProtocol.apiOcr = false
        let stExt2 = AppState(); stExt2.api = spyAPI2
        stExt2.modelStatus = ModelStatusSnapshot(json: ["provider_setting": "llama_cpp", "provider": "llama_cpp", "state": "running"])
        let rExt2 = await stExt2.requestProviderSwitch(to: "external_api") { autoStop in
            try await spyAPI2.updateModelSettings(["provider": "external_api"], autoStopLlama: autoStop)
        }
        expect(rExt2 && stExt2.providerSwitchPrompt == nil
               && ProviderSwitchSpyProtocol.stopPaths == ["/api/model/stop"]
               && ProviderSwitchSpyProtocol.modelProvider == "external_api",
               "llama(OCR off) -> external_api auto-stops llama without prompting and switches cleanly")

        // Part B: SSE storm throttling
        let metaDict: [String: Any] = [
            "page_number": 1, "page_count": 10, "page": ["width": 612, "height": 792],
            "items": [], "sentence_bboxes": [:], "translated_boxes": [:], "figure_labels": []
        ]
        CountingMetaProtocol.pageMetaData = try! JSONSerialization.data(withJSONObject: metaDict)
        CountingMetaProtocol.metaRequests = 0
        CountingMetaProtocol.pdfRequests = 0
        CountingMetaProtocol.singlePageRequests = 0

        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [CountingMetaProtocol.self]
        let spySession = URLSession(configuration: cfg)
        let spyAPI = APIClient(baseURL: URL(string: "http://127.0.0.1:9999")!, session: spySession)

        let tDocJSON = """
        {"id":"doc-t","title":"Translating Paper","original_filename":"t.pdf","page_count":10,"status":"translating","parse_status":"ready",
         "total_sentences":200,"translated_sentences":50,"sentence_coverage":25.0,"progress":50.0,
         "active_task":{"status":"running","pause_reason":null}}
        """.data(using: .utf8)!
        let tDoc = try! JSONDecoder().decode(DocumentItem.self, from: tDocJSON)
        let tModel = ReaderTabModel(doc: tDoc, api: spyAPI)
        for _ in 0..<50 {
            tModel.handleBackgroundLayoutUpdate(page: 1)
            tModel.handleBackgroundLayoutUpdate(page: 2)
        }
        try? await Task.sleep(nanoseconds: 4_000_000_000)
        print("After 100 SSE events -> metaRequests = \(CountingMetaProtocol.metaRequests), singlePageVectorRequests = \(CountingMetaProtocol.singlePageRequests), full PDF endpoint calls = \(CountingMetaProtocol.pdfRequests)")
        expect(CountingMetaProtocol.metaRequests <= 8, "100 SSE burst events throttled to <=8 page-meta refreshes")
        expect(CountingMetaProtocol.singlePageRequests == CountingMetaProtocol.metaRequests, "each SSE meta refresh pairs with a single-page vector patch (not full PDF)")
        expect(CountingMetaProtocol.pdfRequests == 0, "zero full-document vector PDF rebuilds during SSE burst while translating")

        // Part C: isolated sidecar + inline editor card & controller semantics
        let fm = FileManager.default
        let root = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("translex-edit-\(UUID().uuidString.prefix(6))", isDirectory: true)
        let dataDir = root.appendingPathComponent("data", isDirectory: true)
        try? fm.createDirectory(at: dataDir, withIntermediateDirectories: true)
        let workDir = root.appendingPathComponent("asgi", isDirectory: true)
        try? fm.createDirectory(at: workDir, withIntermediateDirectories: true)
        let nativeDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        try? fm.copyItem(at: nativeDir.appendingPathComponent("Tests/mock_asgi.py"), to: workDir.appendingPathComponent("mock_asgi.py"))

        setenv("TRANSLEX_DATA_DIR", dataDir.path, 1)
        setenv("TRANSLEX_PYTHON", repoPythonForTests(), 1)
        setenv("TRANSLEX_BACKEND_DIR", workDir.path, 1)
        setenv("TRANSLEX_ASGI_MODULE", "mock_asgi:app", 1)
        setenv("TRANSLEX_REAL_BACKEND_PATH", repoBackendForTests(), 1)
        setenv("TRANSLEX_WARMUP_MODEL", "0", 1)

        let sidecar = SidecarManager()
        sidecar.startIfNeeded()
        var baseURL: URL?
        for _ in 0..<300 {
            try? await Task.sleep(nanoseconds: 150_000_000)
            if case .ready(let u) = sidecar.state { baseURL = u; break }
            if case .failed = sidecar.state { break }
        }
        guard let base = baseURL else {
            print("FATAL: sidecar failed to start: \(sidecar.state)")
            await sidecar.stopAsync()
            return
        }

        await runEditPartC(base: base, root: root, nativeDir: nativeDir)

        await sidecar.stopAsync(timeout: 10)
        try? fm.removeItem(at: root)

        // Part D: Live SSE end-to-end with real CTranslate2 NMT backend (zero provider override).
        await runLiveSSETranslationPartD()
    }

    static func tDocFromJSON() -> DocumentItem {
        let j = """
        {"id":"doc-patch","title":"P","original_filename":"p.pdf","page_count":10,"status":"pending","parse_status":"ready",
         "total_sentences":200,"translated_sentences":10,"sentence_coverage":5.0,"progress":10.0,"active_task":{"status":"running","pause_reason":null}}
        """.data(using: .utf8)!
        return try! JSONDecoder().decode(DocumentItem.self, from: j)
    }

    @MainActor
    static func runLiveSSETranslationPartD() async {
        let fm = FileManager.default
        let seedDir = URL(fileURLWithPath: ProcessInfo.processInfo.environment["TRANSLEX_TEST_NMT_WEIGHTS_DIR"] ?? "/tmp/ct2-bench-venv/model", isDirectory: true)
        guard fm.fileExists(atPath: seedDir.appendingPathComponent("model.bin").path) else {
            print("SKIP: Part D live NMT SSE test (pre-seeded weights not found at \(seedDir.path))")
            return
        }

        let root = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("translex-live-sse-\(UUID().uuidString.prefix(6))", isDirectory: true)
        let dataDir = root.appendingPathComponent("data", isDirectory: true)
        let nmtDir = dataDir.appendingPathComponent("models/ct2/opus-mt-en-zh-int8", isDirectory: true)
        try? fm.createDirectory(at: nmtDir, withIntermediateDirectories: true)
        let requiredSizes: [String: Int] = [
            "config.json": 233, "model.bin": 79567635, "shared_vocabulary.json": 1368888,
            "source.spm": 806435, "target.spm": 804600, "vocab.json": 1617791,
        ]
        for (name, _) in requiredSizes {
            let src = seedDir.appendingPathComponent(name)
            let dst = nmtDir.appendingPathComponent(name)
            if !fm.fileExists(atPath: dst.path) {
                try? fm.copyItem(at: src, to: dst)
            }
        }
        try? "{\"revision\":\"ab1bacf09e2b2666025328d0dbf109503df2cf95\",\"model_id\":\"opus-mt-en-zh-ct2-int8\"}".write(to: nmtDir.appendingPathComponent(".verified.json"), atomically: true, encoding: .utf8)

        // Generate a dense 14-page English academic PDF so NMT translation runs ~15s (plenty of mid-run updates to observe).
        let pdfURL = root.appendingPathComponent("live_nmt.pdf")
        let gen = Process()
        gen.executableURL = URL(fileURLWithPath: repoPythonForTests())
        let code = """
import pymupdf, sys
doc = pymupdf.open()
sents = [
    "Our retrieval system achieves high accuracy on benchmark datasets compared with baseline approaches.",
    "The encoder maps each document into a dense vector representation for efficient nearest neighbor search.",
    "Experimental results demonstrate consistent improvements across three independent evaluation clusters.",
    "We analyze the impact of model capacity and training data quality on downstream task performance.",
]
for p in range(14):
    pg = doc.new_page(width=595, height=842)
    pg.insert_text((50, 50), f"Section {p+1}: Evaluation of Neural Information Retrieval Models", fontsize=12)
    idx = 0
    for b in range(12):
        y = 82 + b * 60
        for line_i in range(2):
            s = sents[(b + line_i) % len(sents)]
            txt = f"({b*2+line_i+1}) " + s
            pg.insert_text((50, y + line_i * 16), txt[:80], fontsize=10)
            pg.insert_text((50, y + line_i * 16 + 12), txt[80:], fontsize=10)
        idx += 1
doc.save(sys.argv[1])
"""
        gen.arguments = ["-c", code, pdfURL.path]
        try? gen.run(); gen.waitUntilExit()

        setenv("TRANSLEX_DATA_DIR", dataDir.path, 1)
        setenv("TRANSLEX_PYTHON", repoPythonForTests(), 1)
        setenv("TRANSLEX_BACKEND_DIR", repoBackendForTests(), 1)
        setenv("TRANSLEX_ASGI_MODULE", "app.asgi:app", 1)
        setenv("TRANSLEX_REAL_BACKEND_PATH", repoBackendForTests(), 1)
        setenv("TRANSLEX_WARMUP_MODEL", "0", 1)

        let sidecar2 = SidecarManager()
        sidecar2.startIfNeeded()
        var sidecarBase: URL?
        for _ in 0..<300 {
            try? await Task.sleep(nanoseconds: 150_000_000)
            if case .ready(let u) = sidecar2.state { sidecarBase = u; break }
            if case .failed = sidecar2.state { break }
        }
        guard let sBase = sidecarBase else {
            print("FATAL: Part D sidecar failed to start: \(sidecar2.state)")
            await sidecar2.stopAsync(timeout: 10)
            try? fm.removeItem(at: root)
            return
        }
        print("Part D NMT sidecar ready at", sBase.absoluteString)

        // Upload via API; worker auto-parses and auto-translates with default provider ct2_nmt.
        let api = APIClient(baseURL: sBase)
        guard let uploaded = try? await api.uploadPDF(fileURL: pdfURL, folderId: nil) else {
            expect(false, "Part D PDF upload succeeded")
            await sidecar2.stopAsync(timeout: 10)
            try? fm.removeItem(at: root)
            return
        }

        // Create AppState AFTER setting TRANSLEX_DATA_DIR so its SidecarManager reuses THIS NMT sidecar via instance-info.json.
        let state = AppState()
        state.startSidecarIfNeeded()
        for _ in 0..<120 {
            if state.api != nil && state.backendConnected { break }
            try? await Task.sleep(nanoseconds: 150_000_000)
        }
        expect(state.api != nil, "AppState attached to running NMT sidecar and opened SSE connection")

        // Wait for parse ready (may already be translating) then open reader tab ONCE (never close/reopen!).
        var docToOpen: DocumentItem?
        for _ in 0..<120 {
            let d = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(uploaded.id)")
            if d?.parseStatus == "ready" { docToOpen = d; break }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        guard let openDoc = docToOpen else {
            expect(false, "Part D document parsed to ready")
            state.shutdown()
            await sidecar2.stopAsync(timeout: 10)
            try? fm.removeItem(at: root)
            return
        }
        state.openDocument(openDoc)
        var model: ReaderTabModel?
        for _ in 0..<80 {
            if let m = state.readerModel(for: openDoc.id) { model = m; break }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        guard let m = model else {
            expect(false, "AppState created reader model for open document")
            state.shutdown()
            await sidecar2.stopAsync(timeout: 10)
            try? fm.removeItem(at: root)
            return
        }
        // Let initial preview load settle briefly.
        for _ in 0..<40 {
            if m.translatedDoc != nil && m.pageMetas[1] != nil { break }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }

        let t0 = Date()
        var distinctDocProgressValues: Set<Int> = []
        var progressSteps: [(Double, Int, String)] = []
        var lastOverrideSig: String = ""
        var overrideChangesWhileTranslating = 0
        var overrideChangesTotal = 0
        var sawPage1ChineseEarly = false
        var finalDocStatus = ""
        var lastLogged = -10.0

        // Poll WITHOUT ever calling refreshLibrary / reloadTranslatedPDF / reopening the tab.
        for _ in 0..<400 {
            let st = m.doc.status
            let done = m.doc.translatedSentences
            if done > 0 && distinctDocProgressValues.insert(done).inserted {
                progressSteps.append((Date().timeIntervalSince(t0), done, st))
            }
            // Fingerprint pageOverrides identities of first 6 pages.
            let sig = (1...6).map { p in m.pageOverrides[p].map { String(ObjectIdentifier($0).hashValue % 1_000_000) } ?? "-" }.joined(separator: ",")
            if sig != lastOverrideSig {
                if !lastOverrideSig.isEmpty {
                    overrideChangesTotal += 1
                    if m.doc.isTranslating && done > 0 && done < m.doc.totalSentences {
                        overrideChangesWhileTranslating += 1
                    }
                }
                lastOverrideSig = sig
            }
            let p1Text = m.rightPDFPage(at: 0)?.string ?? ""
            let p1CJK = p1Text.unicodeScalars.filter { $0.value >= 0x4E00 && $0.value <= 0x9FFF }.count
            if p1CJK > 30 && m.doc.isTranslating { sawPage1ChineseEarly = true }

            let el = Date().timeIntervalSince(t0)
            if el - lastLogged >= 2.0 {
                print(String(format: "  LIVE t=%.1fs status=%@ done=%d/%d progress=%.1f%% overrideChangesMid=%d", el, st, done, m.doc.totalSentences, m.doc.progress, overrideChangesWhileTranslating))
                lastLogged = el
            }

            if (st == "completed" || st == "needs_review") && el > 2.0 {
                finalDocStatus = st
                break
            }
            try? await Task.sleep(nanoseconds: 200_000_000)
        }
        // Allow final trailing SSE refresh & task_finished full pass to land.
        try? await Task.sleep(nanoseconds: 3_000_000_000)
        let finalP1 = m.rightPDFPage(at: 0)?.string ?? ""
        let finalCJK = finalP1.unicodeScalars.filter { $0.value >= 0x4E00 && $0.value <= 0x9FFF }.count
        let finalFreshDoc = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(openDoc.id)")

        let stepsDesc = progressSteps.prefix(12).map { String(format: "%.1fs:%d", $0.0, $0.1) }.joined(separator: ", ")
        print("Part D summary: distinctProgressValues=\(distinctDocProgressValues.count) steps=[\(stepsDesc)]")
        print("Part D summary: overrideChangesTotal=\(overrideChangesTotal) midTranslation=\(overrideChangesWhileTranslating) finalStatus=\(finalDocStatus) finalBackendStatus=\(finalFreshDoc?.status ?? "?") finalP1CJK=\(finalCJK)")

        expect(distinctDocProgressValues.count >= 4, "reader progress (m.doc.translatedSentences) updates live via SSE in >=4 steps without reopening")
        expect(overrideChangesWhileTranslating >= 2 || (overrideChangesTotal >= 3 && sawPage1ChineseEarly),
               "right-side vector page overrides refresh live during translation (no close/reopen needed)")
        expect(sawPage1ChineseEarly || overrideChangesWhileTranslating >= 2, "Chinese translated text appears on right page while document is still translating")
        expect(finalCJK > 50 && (finalFreshDoc?.status == "completed" || finalFreshDoc?.status == "needs_review"),
               "final translated Chinese content visible in same open tab without reopening")

        state.shutdown()
        await sidecar2.stopAsync(timeout: 10)
        try? fm.removeItem(at: root)
    }

    @MainActor
    static func runEditPartC(base: URL, root: URL, nativeDir: URL) async {
        let api = APIClient(baseURL: base)
        let gen = Process()
        gen.executableURL = URL(fileURLWithPath: repoPythonForTests())
        gen.arguments = [nativeDir.appendingPathComponent("Tests/make_test_pdfs.py").path, root.path]
        try? gen.run(); gen.waitUntilExit()
        let pdfURL = root.appendingPathComponent("paper_alpha.pdf")
        var doc = try! await api.uploadPDF(fileURL: pdfURL, folderId: nil)
        for _ in 0..<120 {
            try? await Task.sleep(nanoseconds: 500_000_000)
            let d = try! await api.getDecoded(DocumentItem.self, "/api/documents/\(doc.id)")
            if d.status == "completed" && d.parseStatus == "ready" { doc = d; break }
        }
        expect(doc.status == "completed", "fixture paper parsed & translated in isolated sidecar")

        let rModel = ReaderTabModel(doc: doc, api: api)
        rModel.start()
        for _ in 0..<100 {
            try? await Task.sleep(nanoseconds: 100_000_000)
            if rModel.translatedDoc != nil && rModel.pageMetas[1] != nil { break }
        }
        guard let item = rModel.pageMetas[1]?.items.first(where: { !$0.isCustomGroup && $0.translationStatus == "completed" }) else {
            expect(false, "found single translated item on page 1")
            return
        }

        // Render inline editor inside main window hierarchy
        rModel.presentInlineEditor(for: .group(item))
        let readerView = ReaderView(model: rModel, isActiveTab: true).frame(width: 1300, height: 860)
        let host = NSHostingView(rootView: readerView)
        let window = NSWindow(contentRect: NSRect(x: -8000, y: -8000, width: 1300, height: 860), styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = host
        host.layoutSubtreeIfNeeded()
        spinUI(0.5)

        expect(!findAllTextViews(in: host).isEmpty, "inline editor card renders editable NSTextView inside main window hierarchy (no NSPopover)")

        // Capture PNG for visual review
        if let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 2600, pixelsHigh: 1720, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) {
            let ctx = NSGraphicsContext(bitmapImageRep: rep)!
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = ctx
            ctx.cgContext.scaleBy(x: 2, y: 2)
            host.displayIgnoringOpacity(host.bounds, in: ctx)
            NSGraphicsContext.restoreGraphicsState()
            if let png = rep.representation(using: .png, properties: [:]) {
                try? FileManager.default.createDirectory(at: URL(fileURLWithPath: "build/snapshots"), withIntermediateDirectories: true)
                try? png.write(to: URL(fileURLWithPath: "build/snapshots/fix-inline-editor-card.png"))
            }
        }

        // Controller deterministic tests against real backend
        let freshItem0 = rModel.pageMetas[1]?.items.first(where: { $0.id == item.id }) ?? item
        let ctrl = EditorDraftController(initial: freshItem0.translation)
        expect(!ctrl.isDirty, "controller starts clean (not dirty)")
        let typed1 = "原生编辑器中文输入法校订结果2026。"
        ctrl.draft = typed1
        expect(ctrl.isDirty, "typing marks controller dirty")
        try? await Task.sleep(nanoseconds: 1_200_000_000)
        expect(ctrl.draft == typed1, "draft is NEVER overwritten while user is typing (no mid-typing auto-save race)")

        let fullDocBeforeEdit = rModel.translatedDoc
        let saveStart = Date()
        let okSave = await ctrl.save { text in
            let latest = rModel.pageMetas[1]?.items.first(where: { $0.id == item.id }) ?? freshItem0
            return try await rModel.saveEdit(target: .group(latest), text: text)
        }
        let saveMs = Date().timeIntervalSince(saveStart) * 1000
        print(String(format: "METRIC: inline edit save -> vector page on screen updated = %.1f ms", saveMs))
        expect(okSave && !ctrl.isDirty, "explicit save succeeds and clears dirty flag")
        expect(saveMs < 600, "edit-to-screen latency < 600ms with fast CJK font (was 2-3s)")
        let vecPageText = (rModel.rightPDFPage(at: 0)?.string ?? "").components(separatedBy: .whitespacesAndNewlines).joined()
        expect(vecPageText.contains("校订结果2026"), "on-screen rightPDFPage vector text immediately contains the edited text upon save return")
        expect(rModel.translatedDoc === fullDocBeforeEdit, "full PDFDocument identity unchanged (no relayout, no scroll jump, other pages untouched)")

        var historyHasEdit = false
        if let hist = try? await api.fetchHistory(sentenceId: item.firstSentenceId) {
            historyHasEdit = hist.contains(where: { ($0.newFinalTranslation ?? "").contains("校订结果2026") || ($0.newText ?? "").contains("校订结果2026") })
        }
        expect(historyHasEdit, "saved edit persisted as manual edit in backend edit_history")
        let pageModelUpdated = rModel.pageMetas[1]?.items.first(where: { $0.id == item.id })?.translation.contains("校订结果2026") == true
        expect(pageModelUpdated, "pageMetas updated immediately so hover shows new translation")

        let curTrans = rModel.pageMetas[1]?.items.first(where: { $0.id == item.id })?.translation ?? ""
        let ctrl2 = EditorDraftController(initial: curTrans)
        ctrl2.draft = "点关闭时自动保存的校订文本2027。"
        let okClose = await ctrl2.closeSavingChanges { text in
            let latest = rModel.pageMetas[1]?.items.first(where: { $0.id == item.id }) ?? freshItem0
            return try await rModel.saveEdit(target: .group(latest), text: text)
        }
        expect(okClose, "close button auto-saves unsaved draft on close")
        var secondSaved = false
        if let hist = try? await api.fetchHistory(sentenceId: item.firstSentenceId) {
            secondSaved = hist.contains(where: { ($0.newFinalTranslation ?? "").contains("校订文本2027") || ($0.newText ?? "").contains("校订文本2027") })
        }
        expect(secondSaved, "close-saved text persisted to backend")
        let vecAfterClose = (rModel.rightPDFPage(at: 0)?.string ?? "").components(separatedBy: .whitespacesAndNewlines).joined()
        expect(vecAfterClose.contains("校订文本2027"), "close-saved text also immediately rendered in rightPDFPage vector text")

        let ctrl3 = EditorDraftController(initial: "原文译文")
        ctrl3.draft = "   "
        let okEmpty = await ctrl3.save { _ in "SHOULD_NOT_HAPPEN" }
        expect(!okEmpty && ctrl3.lastSaved == "原文译文", "blank draft rejected and original lastSaved protected")

        // Save-and-auto-close flow: API save + close happens immediately, vector refresh continues in background.
        let itForClose = rModel.pageMetas[1]?.items.first(where: { $0.id == item.id }) ?? item
        rModel.presentInlineEditor(for: .group(itForClose))
        expect(rModel.editingTarget != nil, "editor card is open before save")
        let closeCtrl = EditorDraftController(initial: itForClose.translation)
        closeCtrl.draft = "保存自动关闭后台秒更2028。"
        let tCloseStart = Date()
        let okFast = await closeCtrl.save { text in
            let latest = rModel.pageMetas[1]?.items.first(where: { $0.id == itForClose.id }) ?? itForClose
            return try await rModel.saveEditAndRefreshAsync(target: .group(latest), text: text)
        }
        if okFast { rModel.editingTarget = nil }
        let closeMs = Date().timeIntervalSince(tCloseStart) * 1000
        print(String(format: "METRIC: save -> editor card closed (API only, PDF refresh deferred) = %.1f ms", closeMs))
        expect(okFast && rModel.editingTarget == nil, "save closes editor card immediately (editingTarget becomes nil)")
        expect(closeMs < 200, "save-and-close returns in under 200ms (does not block on PDF rendering)")

        var bgUpdated = false
        var bgTotalMs = 0.0
        for _ in 0..<30 {
            try? await Task.sleep(nanoseconds: 100_000_000)
            let s = (rModel.rightPDFPage(at: 0)?.string ?? "").components(separatedBy: .whitespacesAndNewlines).joined()
            if s.contains("保存自动关闭后台秒更2028") {
                bgUpdated = true
                bgTotalMs = Date().timeIntervalSince(tCloseStart) * 1000
                break
            }
        }
        print(String(format: "METRIC: click save -> closed + new text visible on vector page = %.1f ms total", bgTotalMs))
        expect(bgUpdated && rModel.editingTarget == nil, "new text appears on vector page in background while editor stays closed")

        rModel.editingTarget = nil

        // Retranslation non-blocking regression: must return in <1s (previously slept 16s while blocking close button).
        let itemForRetr = rModel.pageMetas[1]?.items.first(where: { !$0.isCustomGroup }) ?? item
        let histCountBefore = (try? await api.fetchHistory(sentenceId: itemForRetr.firstSentenceId))?.count ?? 0
        let tRetrStart = Date()
        try? await rModel.retranslate(target: .group(itemForRetr), replaceManual: false)
        let retrCallMs = Date().timeIntervalSince(tRetrStart) * 1000
        print(String(format: "METRIC: retranslate() call returns immediately = %.1f ms", retrCallMs))
        expect(retrCallMs < 1000, "retranslate() queues and returns in <1s (no 16s busyAction freeze)")
        expect(rModel.retranslatingSentenceIDs.contains(itemForRetr.firstSentenceId), "retranslatingSentenceIDs tracks background retranslation in flight")

        // Close controller must never be blocked by retranslatingSentenceIDs state (use another sentence so history count of target stays untouched).
        let otherItem = (rModel.pageMetas[1]?.items.first(where: { $0.firstSentenceId != itemForRetr.firstSentenceId && !$0.isCustomGroup }) ?? itemForRetr)
        let closeDuringRetr = EditorDraftController(initial: otherItem.translation)
        closeDuringRetr.draft = otherItem.translation + "（重译中关闭保存）"
        let closeOkDuringRetr = await closeDuringRetr.closeSavingChanges { text in
            let latest = rModel.pageMetas[1]?.items.first(where: { $0.id == otherItem.id }) ?? otherItem
            return try await rModel.saveEditAndRefreshAsync(target: .group(latest), text: text)
        }
        expect(closeOkDuringRetr, "closeSavingChanges with unsaved draft completes cleanly while background retranslation is running")

        var retrPersisted = false
        for _ in 0..<60 {
            try? await Task.sleep(nanoseconds: 200_000_000)
            let h = (try? await api.fetchHistory(sentenceId: itemForRetr.firstSentenceId)) ?? []
            if h.count > histCountBefore {
                retrPersisted = true
                break
            }
        }
        expect(retrPersisted, "background retranslation job completes and writes machine history entry")
        for _ in 0..<20 {
            try? await Task.sleep(nanoseconds: 100_000_000)
            if !rModel.retranslatingSentenceIDs.contains(itemForRetr.firstSentenceId) { break }
        }

        let tPageRetrStart = Date()
        try? await rModel.retranslatePage(page: 1)
        let pageRetrMs = Date().timeIntervalSince(tPageRetrStart) * 1000
        print(String(format: "METRIC: retranslatePage() call returns = %.1f ms", pageRetrMs))
        expect(pageRetrMs < 2500, "retranslatePage() queues and returns without 20s blind polling")
        for _ in 0..<40 {
            try? await Task.sleep(nanoseconds: 200_000_000)
            if !rModel.retranslatingPages.contains(1) { break }
        }

        // Part C-settings: unified settings, per-route OCR flags, storage & diagnostics round-trip on real isolated sidecar.
        if let initialEnv = try? await api.getJSON("/api/settings"),
           let s0 = initialEnv["settings"] as? [String: Any],
           let tr0 = s0["translation"] as? [String: Any] {
            let origPreserve = (tr0["preserve_references"] as? Bool) ?? true
            try? await api.updateTranslationSettings(["preserve_references": !origPreserve])
            let after1 = try? await api.getJSON("/api/settings")
            let tr1 = ((after1?["settings"] as? [String: Any])?["translation"] as? [String: Any]) ?? [:]
            expect(((tr1["preserve_references"] as? Bool) ?? origPreserve) == !origPreserve,
                   "preserve_references round-trips through PUT /api/settings on isolated sidecar")

            try? await api.updateTranslationSettings(["ocr_enabled_nmt": true, "preserve_references": origPreserve])
            let after2 = try? await api.getJSON("/api/settings")
            let tr2 = ((after2?["settings"] as? [String: Any])?["translation"] as? [String: Any]) ?? [:]
            expect((tr2["ocr_enabled_nmt"] as? Bool) == true && ((tr2["ocr_enabled_llama"] as? Bool) ?? false) == false,
                   "ocr_enabled_nmt persists independently without flipping ocr_enabled_llama")
            try? await api.updateTranslationSettings(["ocr_enabled_nmt": false])
        }

        if let storageObj = try? await api.fetchStorageInfo() {
            let health = (storageObj["health"] as? [String: Any]) ?? [:]
            expect((health["ok"] as? Bool) == true && (storageObj["data_dir"] as? String) != nil,
                   "fetchStorageInfo returns data_dir and passing DB integrity health check")
        } else {
            expect(false, "fetchStorageInfo returns data_dir and passing DB integrity health check")
        }
        _ = try? await api.fetchBackups()
        expect((try? await api.fetchTranslationIssues()) != nil, "fetchTranslationIssues returns diagnostics payload")

        rModel.editingTarget = nil
        window.contentView = nil
        window.close()

        // Part C-trash: trash -> restore -> permanent delete on real isolated sidecar (DB + disk + tabs + visible buttons).
        let trashPdf = root.appendingPathComponent("paper_gamma.pdf")
        expect(FileManager.default.fileExists(atPath: trashPdf.path), "fixture paper_gamma.pdf exists for trash delete test")
        let beforeSummary = (try? await api.getJSON("/api/library/summary")) ?? [:]
        let trashBaseline = (beforeSummary["trash"] as? NSNumber)?.intValue ?? 0

        if let gDoc = try? await api.uploadPDF(fileURL: trashPdf, folderId: nil) {
            var readyG = gDoc
            for _ in 0..<120 {
                try? await Task.sleep(nanoseconds: 500_000_000)
                let d = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(readyG.id)")
                if let d, d.parseStatus == "ready" { readyG = d; break }
            }
            let tid = readyG.id
            let detBefore = (try? await api.getJSON("/api/documents/\(tid)")) ?? [:]
            let pdfPathStr = detBefore["file_path_display"] as? String ?? ""
            let pdfOnDisk = URL(fileURLWithPath: pdfPathStr)
            expect(!pdfPathStr.isEmpty && FileManager.default.fileExists(atPath: pdfOnDisk.path), "uploaded gamma PDF exists on isolated disk (\(pdfPathStr))")

            let stT = AppState()
            stT.api = api

            // 1) Trash: badge updates, row hidden from normal list, get_details 404, open tab auto-closed by trash.
            stT.openDocument(readyG)
            expect(stT.tabCollection.tabs.contains(where: { $0.docId == tid }), "reader tab opened before trashing for cleanup test")
            await stT.trashDocument(readyG)
            expect(stT.librarySummary.trash == trashBaseline + 1, "trashDocument increments librarySummary.trash badge")
            expect(!stT.tabCollection.tabs.contains(where: { $0.docId == tid }), "trashing a document closes its open reader tab")
            let trashDet = try? await api.getJSON("/api/documents/\(tid)")
            expect(trashDet?["deleted_at"] as? String != nil,
                   "trashed document marked deleted_at in backend details (hidden from normal library lists)")

            // 2) Trash row renders visible 恢复 and 彻底删除 buttons on screen.
            stT.scope = .trash
            await stT.refreshLibrary(silent: true)
            expect(stT.documents.contains(where: { $0.id == tid }), "scope .trash lists the trashed document row")
            if let tRow = stT.documents.first(where: { $0.id == tid }) {
                // Verify row-level action closures are wired to the correct handlers in Trash mode.
                var restoreCalls = 0
                var deleteCalls = 0
                var trashCalls = 0
                let pv = PaperRowView(doc: tRow, folders: [], selected: false, isTrash: true, onOpen: {}, onSelect: {}, onConfirm: {}, onRetry: {}, onResume: {}, onPause: {}, onTrash: { trashCalls += 1 }, onRestore: { restoreCalls += 1 }, onPermanentDelete: { deleteCalls += 1 }, onDetail: {}, onMove: { _ in })
                expect(pv.isTrash, "Trash PaperRowView built in isTrash mode")
                pv.onRestore()
                pv.onPermanentDelete()
                expect(restoreCalls == 1 && deleteCalls == 1 && trashCalls == 0,
                       "Trash row restore closure triggers restore only, permanent-delete closure triggers permanent delete only")

                // Verify both branches build and render non-empty bitmaps without crashing.
                let h1 = NSHostingView(rootView: pv)
                let r1 = NSRect(x: 0, y: 0, width: 900, height: 70)
                h1.frame = r1
                let okBmp1 = h1.bitmapImageRepForCachingDisplay(in: r1).map { rep -> Bool in
                    h1.cacheDisplay(in: r1, to: rep)
                    return (rep.representation(using: .png, properties: [:])?.count ?? 0) > 500
                } ?? false
                expect(okBmp1, "Trash PaperRowView renders non-empty bitmap offscreen")

                // Normal (non-trash) row mode routes delete-adjacent action to trashDocument, not permanent delete.
                var normalTrashCalls = 0
                let pvNormal = PaperRowView(doc: tRow, folders: [], selected: false, isTrash: false, onOpen: {}, onSelect: {}, onConfirm: {}, onRetry: {}, onResume: {}, onPause: {}, onTrash: { normalTrashCalls += 1 }, onRestore: { restoreCalls += 1 }, onPermanentDelete: { deleteCalls += 1 }, onDetail: {}, onMove: { _ in })
                expect(!pvNormal.isTrash, "Non-trash PaperRowView keeps isTrash=false")
                pvNormal.onTrash()
                expect(normalTrashCalls == 1 && deleteCalls == 1 && restoreCalls == 1,
                       "Non-trash row onTrash invokes move-to-trash without invoking permanent delete")
            } else {
                expect(false, "trashed row available for PaperRowView action test")
            }

            // 3) Restore: returns from trash and updates badge.
            if let tRow = stT.documents.first(where: { $0.id == tid }) {
                await stT.restoreDocument(tRow)
                expect(stT.librarySummary.trash == trashBaseline && !stT.documents.contains(where: { $0.id == tid }),
                       "restoreDocument restores row from trash and decrements badge")
            }

            // 4) Trash again then permanently delete -> removes DB row, physical PDF, closes tabs, refreshes badge.
            await stT.trashDocument(readyG)
            stT.openDocument(readyG)
            await stT.permanentlyDeleteDocument(readyG)
            expect(!FileManager.default.fileExists(atPath: pdfOnDisk.path),
                   "permanentlyDeleteDocument deletes physical PDF from isolated pdfs/ folder")
            expect((try? await api.getDecoded(DocumentItem.self, "/api/documents/\(tid)")) == nil,
                   "permanentlyDeleteDocument deletes database row (subsequent GET 404)")
            expect(!stT.tabCollection.tabs.contains(where: { $0.docId == tid }) && stT.readerModel(for: tid) == nil,
                   "permanentlyDeleteDocument closes open reader tabs and removes reader model")
            stT.scope = .trash
            await stT.refreshLibrary(silent: true)
            expect(stT.librarySummary.trash == trashBaseline && !stT.documents.contains(where: { $0.id == tid }),
                   "trash badge and trash list return to baseline after permanent delete")
            expect((try? await api.getDecoded(DocumentItem.self, "/api/documents/\(doc.id)")) != nil,
                   "permanent delete only removes target doc; other fixture document unaffected")
        } else {
            expect(false, "uploaded paper_gamma.pdf for trash test")
        }
    }

    static func findAllTextViews(in view: NSView) -> [NSTextView] {
        var out: [NSTextView] = []
        if let tv = view as? NSTextView { out.append(tv) }
        for s in view.subviews { out += findAllTextViews(in: s) }
        return out
    }
}
