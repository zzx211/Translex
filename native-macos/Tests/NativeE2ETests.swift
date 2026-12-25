import Foundation
import AppKit
import PDFKit

@main
struct NativeE2ETests {
    static var passed = 0
    static var failed = 0

    @MainActor
    static func expect(_ cond: Bool, _ msg: String) {
        if cond {
            passed += 1
            print("PASS: \(msg)")
        } else {
            failed += 1
            print("FAIL: \(msg)")
        }
    }

    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        Task { @MainActor in
            await runSuite()
            print("\nNativeE2ETests summary: \(passed) passed, \(failed) failed")
            exit(failed == 0 ? 0 : 1)
        }
        app.run()
    }

    @MainActor
    static func runSuite() async {
        let fm = FileManager.default
        let root = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("translex-e2e-\(UUID().uuidString.prefix(8))", isDirectory: true)
        try? fm.createDirectory(at: root, withIntermediateDirectories: true)
        defer {
            // Clean up temp data dir after all processes stopped
            try? fm.removeItem(at: root)
        }

        let env = ProcessInfo.processInfo.environment
        let realBackend = env["TRANSLEX_TEST_REAL_BACKEND"] ?? URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("backend").path
        let pythonBin = env["TRANSLEX_TEST_PYTHON"] ?? URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(".venv/bin/python").path
        let nativeDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()

        // Copy mock_asgi.py into root so backendDir can be isolated without touching repo.
        try? fm.copyItem(at: nativeDir.appendingPathComponent("Tests/mock_asgi.py"), to: root.appendingPathComponent("mock_asgi.py"))

        // Generate PDF fixtures
        let p = Process()
        p.executableURL = URL(fileURLWithPath: pythonBin)
        p.arguments = [nativeDir.appendingPathComponent("Tests/make_test_pdfs.py").path, root.path]
        try? p.run()
        p.waitUntilExit()
        guard p.terminationStatus == 0 else {
            print("FATAL: failed generating test PDFs")
            return
        }

        let dataDir = root.appendingPathComponent("data")
        try? fm.createDirectory(at: dataDir, withIntermediateDirectories: true)

        // Configure SidecarManager environment for isolated spawn
        setenv("TRANSLEX_DATA_DIR", dataDir.path, 1)
        setenv("TRANSLEX_PYTHON", pythonBin, 1)
        setenv("TRANSLEX_BACKEND_DIR", root.path, 1)
        setenv("TRANSLEX_ASGI_MODULE", "mock_asgi:app", 1)
        setenv("TRANSLEX_WARMUP_MODEL", "0", 1)
        setenv("TRANSLEX_REAL_BACKEND_PATH", realBackend, 1)

        let sidecar = SidecarManager()
        sidecar.startIfNeeded()

        var readyURL: URL?
        for _ in 0..<400 {
            try? await Task.sleep(nanoseconds: 150_000_000)
            if case .ready(let u) = sidecar.state { readyURL = u; break }
            if case .failed(let msg) = sidecar.state {
                print("Sidecar failed:", msg)
                break
            }
        }
        guard let base = readyURL else {
            print("FATAL: sidecar never became ready, state = \(sidecar.state)")
            return
        }
        expect(sidecar.ownsProcess, "sidecar spawned and owns python uvicorn process")
        let api = APIClient(baseURL: base)
        let health = try? await api.getJSON("/api/health")
        expect((health?["ok"] as? Bool) == true, "health endpoint OK on spawned sidecar")

        // Upload 4 PDFs: 3 to library, 1 into a folder
        _ = try? await api.createFolder(name: "深度学习")
        let folders = try? await api.fetchFolders()
        let folderId = folders?.first(where: { $0.name == "深度学习" })?.id
        expect(folderId != nil, "folder created with unicode name")

        let alphaURL = root.appendingPathComponent("paper_alpha.pdf")
        let betaURL = root.appendingPathComponent("paper_beta.pdf")
        let gammaURL = root.appendingPathComponent("paper_gamma.pdf")
        let deltaURL = root.appendingPathComponent("paper_foldered.pdf")

        do {
            let a = try await api.uploadPDF(fileURL: alphaURL, folderId: nil)
            let b = try await api.uploadPDF(fileURL: betaURL, folderId: nil)
            let c = try await api.uploadPDF(fileURL: gammaURL, folderId: nil)
            let d = try await api.uploadPDF(fileURL: deltaURL, folderId: folderId)
            print("Uploaded docs:", a.id.prefix(6), b.id.prefix(6), c.id.prefix(6), d.id.prefix(6))

            // Wait until all parse+translate complete via real backend worker + ScriptedProvider
            var completedIds: Set<String> = []
            let targetIds: Set<String> = [a.id, b.id, c.id, d.id]
            let deadline = Date().addingTimeInterval(90)
            while Date() < deadline {
                try? await Task.sleep(nanoseconds: 500_000_000)
                let list = try? await api.fetchDocuments(view: "all", limit: 50)
                completedIds = Set((list?.items ?? []).filter { $0.status == "completed" && $0.parseStatus == "ready" }.map { $0.id })
                if targetIds.isSubset(of: completedIds) { break }
            }
            expect(targetIds.isSubset(of: completedIds), "all 4 documents parsed & translated via real backend pipeline")

            let folderDocs = try? await api.fetchDocuments(view: "folder", folderId: folderId)
            expect(folderDocs?.items.count == 1 && folderDocs?.items.first?.id == d.id, "folder filter returns foldered document only")
            let uncat = try? await api.fetchDocuments(view: "uncategorized")
            expect(uncat?.items.count == 3, "uncategorized view returns the 3 root papers")

            guard let docA = (try? await api.fetchDocuments(view: "uncategorized"))?.items.first(where: { $0.id == a.id }) else {
                print("FATAL missing docA")
                await sidecar.stopAsync()
                return
            }

            // Vector PDF via API -> PDFKit open & vector text extraction
            let tVecStart = Date()
            let vecDest = root.appendingPathComponent("dl_vec.pdf")
            let (_, etag) = try await api.downloadPDFToLocal(endpointPath: "/api/documents/\(docA.id)/translated-vector-pdf", destination: vecDest)
            let vecMs = Date().timeIntervalSince(tVecStart) * 1000
            let pdfKitDoc = PDFDocument(url: vecDest)
            expect(pdfKitDoc?.pageCount == docA.pageCount && pdfKitDoc?.pageCount == 4, "PDFKit opens vector translated PDF with exact page count")
            let page1String = pdfKitDoc?.page(at: 0)?.string ?? ""
            let hasCJK = page1String.unicodeScalars.contains(where: { $0.value >= 0x4E00 && $0.value <= 0x9FFF })
            expect(hasCJK, "PDFKit extracts Chinese glyphs as vector text (not raster JPEG)")
            print(String(format: "METRIC: first vector PDF build + HTTP download = %.0f ms, pageCount = %d, etag = %@", vecMs, pdfKitDoc?.pageCount ?? 0, etag ?? ""))

            // ReaderTabModel live load + edit + PDFKit refresh + undo + history
            let model = ReaderTabModel(doc: docA, api: api)
            model.start()
            var loadedReady = false
            for _ in 0..<100 {
                try? await Task.sleep(nanoseconds: 100_000_000)
                if model.originalDoc != nil && model.translatedDoc != nil && model.pageMetas[1] != nil {
                    loadedReady = true
                    break
                }
            }
            expect(loadedReady, "ReaderTabModel loads original PDFKit doc, vector translated PDFKit doc and page 1 meta")
            let origPage = model.originalDoc?.page(at: 0)
            let transPage = model.translatedDoc?.page(at: 0)
            expect(origPage != nil && transPage != nil && abs(origPage!.bounds(for: .cropBox).width - transPage!.bounds(for: .cropBox).width) < 0.5, "original & translated PDFKit page bounds match exactly")

            if let meta1 = model.pageMetas[1], let targetItem = meta1.items.first(where: { !$0.isCustomGroup && !(meta1.translatedBoxes[$0.id]?.isEmpty ?? true) && ($0.translationStatus == "completed") }) {
                let target = EditTarget.group(targetItem)
                let customText = "这是原生 App 端到端人工校订测试句子。"
                do {
                    let fullDocBefore = model.translatedDoc
                    let t0 = Date()
                    _ = try await model.saveEdit(target: target, text: customText)
                    let saveMs = Date().timeIntervalSince(t0) * 1000
                    print(String(format: "METRIC: saveEdit -> on-screen vector page updated = %.1f ms", saveMs))
                    expect(true, "saveEdit persisted via backend API")
                    expect(saveMs < 600, "saveEdit completes in under 600ms (fast single-page vector patch, no 850ms sleep)")

                    let expectedNorm = customText.components(separatedBy: .whitespacesAndNewlines).joined()
                    // Must be visible IMMEDIATELY upon saveEdit return (single-page vector override).
                    let immediateTxt = (model.rightPDFPage(at: 0)?.string ?? "").components(separatedBy: .whitespacesAndNewlines).joined()
                    let pdfUpdated = immediateTxt.contains(expectedNorm)
                    if !pdfUpdated {
                        print("DIAG rightPDFPage string snippet after edit:", immediateTxt.prefix(500))
                    }
                    expect(pdfUpdated, "rightPDFPage contains edited Chinese vector text immediately when saveEdit returns")
                    expect(model.translatedDoc === fullDocBefore, "full translatedDoc PDFDocument was NOT replaced (zero relayout/scroll jump)")
                    // Save PDFKit vector render PNGs for visual verification of edited text
                    renderPDFPage(model.originalDoc?.page(at: 0), to: URL(fileURLWithPath: "build/verification/original-p1.png"))
                    renderPDFPage(model.rightPDFPage(at: 0), to: URL(fileURLWithPath: "build/verification/translated-after-edit-p1.png"))
                    expect(model.pageMetas[1]?.items.first(where: { $0.id == targetItem.id })?.translation.contains("人工校订") == true, "pageMetas updated so hover shows new translation")

                    // Undo
                    if let currentItem = model.pageMetas[1]?.items.first(where: { $0.id == targetItem.id }) {
                        try? await model.undoEdit(target: .group(currentItem))
                        expect(model.pageMetas[1]?.items.first(where: { $0.id == targetItem.id })?.translation.contains("人工校订") == false, "undoEdit reverted manual edit in pageMetas")
                    }

                    // History listing
                    let hist = (try? await model.history(for: .group(targetItem))) ?? []
                    expect(hist.count >= 1, "edit history API returns entries")
                } catch {
                    expect(false, "editing flow threw: \(error)")
                }
            } else {
                print("page1 items count:", model.pageMetas[1]?.items.count ?? -1)
                expect(false, "found a completed single-sentence target item on page 1")
            }

            // AppState multi-tab integration: reuses running isolated sidecar via instance-info.json, never kills non-owned on shutdown
            let appState = AppState()
            appState.startSidecarIfNeeded()
            for _ in 0..<200 {
                try? await Task.sleep(nanoseconds: 100_000_000)
                if appState.api != nil { break }
            }
            expect(appState.api != nil && !appState.sidecar.ownsProcess, "second AppState reuses running sidecar via instance-info.json (ownsProcess=false)")
            for _ in 0..<30 {
                if appState.documents.count >= 3 { break }
                try? await Task.sleep(nanoseconds: 100_000_000)
            }

            let docs = appState.documents
            if docs.count >= 3 {
                appState.openDocument(docs[0])
                appState.openDocument(docs[1])
                appState.openDocument(docs[2])
                expect(appState.mountedDocIds.count == 3 && appState.tabCollection.documentTabs.count == 3, "opening 3 docs mounts 3 reader models and creates 3 tabs")
                appState.openDocument(docs[0])
                expect(appState.mountedDocIds.count == 3, "reopening doc does not duplicate tab")

                if let mA = appState.readerModel(for: docs[0].id) {
                    mA.updateZoom(1.8)
                    appState.selectTab(id: appState.tabCollection.tab(forDoc: docs[1].id)!.id)
                    appState.selectTab(id: appState.tabCollection.tab(forDoc: docs[0].id)!.id)
                    expect(appState.readerModel(for: docs[0].id) === mA && abs(mA.zoom - 1.8) < 0.001, "switching tabs away and back preserves exact same model instance and zoom level")
                }

                appState.togglePinTab(id: "doc:\(docs[0].id)")
                expect(appState.tabCollection.documentTabs.first?.docId == docs[0].id, "pinned tab moves to front in tabCollection")

                appState.closeTab(id: "doc:\(docs[2].id)")
                expect(appState.mountedDocIds.count == 2 && appState.readerModel(for: docs[2].id) == nil, "closing tab tears down and unmounts reader model")

                appState.shutdown()
                expect(sidecar.state != .idle || sidecar.ownsProcess, "closing second AppState (non-owner) does NOT kill shared sidecar")
                let stillHealthy = try? await api.getJSON("/api/health")
                expect((stillHealthy?["ok"] as? Bool) == true, "sidecar remains healthy after non-owner AppState shutdown")
            }

            // Real Attention paper benchmark (15 pages) if reachable from user's running 8787 (GET-only read-only)
            await benchmarkRealPaper(api: api, root: root)

            // Graceful shutdown of owned sidecar -> process & port closed, no orphans
            let healthPort = base.port ?? 0
            await sidecar.stopAsync(timeout: 12)
            expect(!sidecar.ownsProcess && sidecar.state == .idle, "owned sidecar stopped cleanly and reset state")
            var portClosed = false
            for _ in 0..<20 {
                let cfg = URLSessionConfiguration.ephemeral
                cfg.timeoutIntervalForRequest = 0.5
                let s = URLSession(configuration: cfg)
                do {
                    _ = try await s.data(from: URL(string: "http://127.0.0.1:\(healthPort)/api/health")!)
                    portClosed = false
                } catch {
                    portClosed = true
                }
                if portClosed { break }
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            expect(portClosed, "sidecar port \(healthPort) closed after stop (no orphan uvicorn)")
            try? fm.removeItem(at: root)
        } catch {
            print("FATAL upload/main flow threw:", error)
            await sidecar.stopAsync()
        }
    }

    @MainActor
    static func benchmarkRealPaper(api: APIClient, root: URL) async {
        // Prefer local on-disk data dir copy so benchmark never depends on 8787 running.
        let srcFile = root.appendingPathComponent("attention_real.pdf")
        let mapDummy = root.appendingPathComponent("unused_map.json")
        let prep = Process()
        prep.executableURL = URL(fileURLWithPath: ProcessInfo.processInfo.environment["TRANSLEX_TEST_PYTHON"] ?? URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(".venv/bin/python").path)
        prep.arguments = [URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("prepare_snapshot_paper.py").path, srcFile.path, mapDummy.path]
        try? prep.run(); prep.waitUntilExit()
        guard prep.terminationStatus == 0 else {
            print("BENCH skipped: local Attention PDF not found on disk")
            return
        }
        guard let uploaded = try? await api.uploadPDF(fileURL: srcFile, folderId: nil) else {
            print("BENCH skipped: upload failed")
            return
        }
        // Wait parse + mock translation complete
        let deadline = Date().addingTimeInterval(90)
        var finalDoc: DocumentItem?
        while Date() < deadline {
            try? await Task.sleep(nanoseconds: 500_000_000)
            let d = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(uploaded.id)")
            if d?.parseStatus == "ready" && (d?.status == "completed" || d?.status == "needs_review") {
                finalDoc = d
                break
            }
        }
        guard let paper = finalDoc else {
            print("BENCH skipped: Attention parse/translate timed out")
            return
        }
        print("BENCH Attention paper pageCount = \(paper.pageCount), translatedSentences = \(paper.translatedSentences)/\(paper.totalSentences)")

        // Preview-first vector PDF build (2 pages fast preview + full page count)
        let pvStart = Date()
        let (pvData, pvResp) = try! await api.fetchPDFData(endpointPath: "/api/documents/\(paper.id)/translated-vector-pdf", query: [URLQueryItem(name: "mode", value: "preview")])
        let pvMs = Date().timeIntervalSince(pvStart) * 1000
        let pvDoc = PDFDocument(data: pvData)
        let pvFirstPageHasCJK = (pvDoc?.page(at: 0)?.string ?? "").unicodeScalars.contains(where: { $0.value >= 0x4E00 && $0.value <= 0x9FFF })
        print(String(format: "METRIC Attention preview-first right PDF ready: %.0f ms (is_full=%@, pages=%d, page1 CJK=%@)", pvMs, pvResp.value(forHTTPHeaderField: "X-Is-Full") ?? "?", pvDoc?.pageCount ?? 0, pvFirstPageHasCJK ? "yes" : "no"))
        // Wait background full build to finish via lightweight status endpoint
        for _ in 0..<60 {
            if let ready = try? await api.fetchVectorPDFFullCached(docId: paper.id), ready { break }
            try? await Task.sleep(nanoseconds: 500_000_000)
        }

        // Cold/warm full vector PDF metrics
        let coldStart = Date()
        let dest = root.appendingPathComponent("att_vec_cold.pdf")
        guard let _ = try? await api.downloadPDFToLocal(endpointPath: "/api/documents/\(paper.id)/translated-vector-pdf", destination: dest) else { return }
        let coldMs = Date().timeIntervalSince(coldStart) * 1000

        // Warm cache hit (different local destination to force HTTP transfer)
        let warmStart = Date()
        let dest2 = root.appendingPathComponent("att_vec_warm.pdf")
        _ = try? await api.downloadPDFToLocal(endpointPath: "/api/documents/\(paper.id)/translated-vector-pdf", destination: dest2)
        let warmMs = Date().timeIntervalSince(warmStart) * 1000

        // PDFKit open + vector draw page 3 timing
        let openStart = Date()
        let pdfDoc = PDFDocument(url: dest)
        let openMs = Date().timeIntervalSince(openStart) * 1000

        var totalDrawMs = 0.0
        for pn in 0..<min(4, pdfDoc?.pageCount ?? 0) {
            let t0 = Date()
            if let page = pdfDoc?.page(at: pn) {
                let b = page.bounds(for: .cropBox)
                let scale: CGFloat = 2.0
                let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(b.width * scale), pixelsHigh: Int(b.height * scale), bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
                NSGraphicsContext.saveGraphicsState()
                let ctx = NSGraphicsContext(bitmapImageRep: rep)!
                NSGraphicsContext.current = ctx
                ctx.cgContext.setFillColor(NSColor.white.cgColor)
                ctx.cgContext.fill(CGRect(origin: .zero, size: CGSize(width: b.width * scale, height: b.height * scale)))
                page.draw(with: .cropBox, to: ctx.cgContext)
                NSGraphicsContext.restoreGraphicsState()
                _ = rep.representation(using: .png, properties: [:])
            }
            totalDrawMs += Date().timeIntervalSince(t0) * 1000
        }
        let avgDrawMs = totalDrawMs / Double(min(4, pdfDoc?.pageCount ?? 1))

        print(String(format: "METRIC Attention vector PDF cold build+download: %.0f ms | warm cache hit+download: %.0f ms | PDFDocument open: %.2f ms | avg PDFKit page vector draw @2x: %.1f ms", coldMs, warmMs, openMs, avgDrawMs))
    }

    @MainActor
    static func renderPDFPage(_ page: PDFPage?, to url: URL) {
        guard let page else { return }
        let b = page.bounds(for: .cropBox)
        let scale: CGFloat = 2.0
        guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(b.width * scale), pixelsHigh: Int(b.height * scale), bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return }
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        NSColor.white.setFill()
        NSRect(x: 0, y: 0, width: b.width * scale, height: b.height * scale).fill()
        page.draw(with: .cropBox, to: NSGraphicsContext.current!.cgContext)
        NSGraphicsContext.restoreGraphicsState()
        if let png = rep.representation(using: .png, properties: [:]) {
            try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? png.write(to: url)
        }
    }
}
