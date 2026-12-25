import Foundation
import SwiftUI
import AppKit
import PDFKit

@main
struct SnapshotTests {
    static var passed = 0
    static var failed = 0

    @MainActor
    static func expect(_ cond: Bool, _ msg: String) {
        if cond { passed += 1; print("PASS: \(msg)") } else { failed += 1; print("FAIL: \(msg)") }
    }

    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        Task { @MainActor in
            await runAll()
            print("\nSnapshot & Stage Tests: \(passed) passed, \(failed) failed")
            exit(failed == 0 ? 0 : 1)
        }
        app.run()
    }

    @MainActor
    static func snapshotView(_ view: NSView, size: CGSize, to file: URL, settleSeconds: Double = 0.6) {
        let window = NSWindow(contentRect: NSRect(origin: NSPoint(x: -8000, y: -8000), size: size), styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.backgroundColor = NSColor.white
        view.frame = NSRect(origin: .zero, size: size)
        window.contentView = view
        // Force non-zero window screen for PDFView layout
        view.layoutSubtreeIfNeeded()
        window.layoutIfNeeded()
        view.display()
        RunLoop.current.run(until: Date().addingTimeInterval(settleSeconds))
        view.layoutSubtreeIfNeeded()
        view.display()

        guard let rep2 = NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2),
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
        ) else { print("bitmap rep nil"); return }
        let bctx = NSGraphicsContext(bitmapImageRep: rep2)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = bctx
        bctx.cgContext.scaleBy(x: 2, y: 2)
        NSColor.white.setFill()
        NSRect(origin: .zero, size: size).fill()
        view.displayIgnoringOpacity(view.bounds, in: bctx)
        bctx.flushGraphics()
        NSGraphicsContext.restoreGraphicsState()
        if let png = rep2.representation(using: .png, properties: [:]) {
            try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? png.write(to: file)
        } else {
            print("png encode failed")
        }
        window.contentView = nil
        window.close()
    }

    @MainActor
    static func runAll() async {
        let fm = FileManager.default
        let workRoot = URL(fileURLWithPath: "build/snapshot-work").standardizedFileURL
        try? fm.removeItem(at: workRoot)
        try? fm.createDirectory(at: workRoot, withIntermediateDirectories: true)
        let outDir = URL(fileURLWithPath: "build/snapshots").standardizedFileURL
        try? fm.createDirectory(at: outDir, withIntermediateDirectories: true)

        let env = ProcessInfo.processInfo.environment
        let pythonBin = ProcessInfo.processInfo.environment["TRANSLEX_TEST_PYTHON"] ?? URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(".venv/bin/python").path
        let realBackend = ProcessInfo.processInfo.environment["TRANSLEX_TEST_REAL_BACKEND"] ?? URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("backend").path
        let nativeDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()

        // 1. Prepare real Attention PDF + real translation pairs (read-only from user 8787)
        let realPdfURL = workRoot.appendingPathComponent("attention-real.pdf")
        let mapURL = workRoot.appendingPathComponent("real-translations.json")
        let prep = Process()
        prep.executableURL = URL(fileURLWithPath: pythonBin)
        prep.arguments = [nativeDir.appendingPathComponent("Tests/prepare_snapshot_paper.py").path, realPdfURL.path, mapURL.path]
        try? prep.run(); prep.waitUntilExit()
        guard prep.terminationStatus == 0 else {
            print("FATAL prepare_snapshot_paper failed")
            return
        }

        await runBodyWithSidecar(pythonBin: pythonBin, realBackend: realBackend, nativeDir: nativeDir, workRoot: workRoot, realPdfURL: realPdfURL, mapURL: mapURL, outDir: outDir, fm: fm)
    }

    @MainActor
    static func runBodyWithSidecar(pythonBin: String, realBackend: String, nativeDir: URL, workRoot: URL, realPdfURL: URL, mapURL: URL, outDir: URL, fm: FileManager) async {
        // 2. Start isolated sidecar on temp data dir
        let dataDir = workRoot.appendingPathComponent("data", isDirectory: true)
        try? fm.createDirectory(at: dataDir, withIntermediateDirectories: true)
        try? fm.copyItem(at: nativeDir.appendingPathComponent("Tests/mock_asgi.py"), to: workRoot.appendingPathComponent("mock_asgi.py"))

        setenv("TRANSLEX_DATA_DIR", dataDir.path, 1)
        setenv("TRANSLEX_PYTHON", pythonBin, 1)
        setenv("TRANSLEX_BACKEND_DIR", workRoot.path, 1)
        setenv("TRANSLEX_ASGI_MODULE", "mock_asgi:app", 1)
        setenv("TRANSLEX_WARMUP_MODEL", "0", 1)
        setenv("TRANSLEX_REAL_BACKEND_PATH", realBackend, 1)

        let sidecar = SidecarManager()
        sidecar.startIfNeeded()
        var baseURL: URL?
        for _ in 0..<400 {
            try? await Task.sleep(nanoseconds: 150_000_000)
            if case .ready(let u) = sidecar.state { baseURL = u; break }
        }
        guard let base = baseURL else { print("FATAL sidecar not ready"); await sidecar.stopAsync(timeout: 5); return }
        let api = APIClient(baseURL: base)

        // Create folders & upload real Attention plus synthetic other papers for rich library view
        _ = try? await api.createFolder(name: "深度学习")
        _ = try? await api.createFolder(name: "显著目标检测")
        let folders = try? await api.fetchFolders()
        let dlId = folders?.first(where: { $0.name == "深度学习" })?.id

        let gen = Process()
        gen.executableURL = URL(fileURLWithPath: pythonBin)
        gen.arguments = [nativeDir.appendingPathComponent("Tests/make_test_pdfs.py").path, workRoot.path]
        try? gen.run(); gen.waitUntilExit()

        var attDoc = try! await api.uploadPDF(fileURL: realPdfURL, folderId: dlId)
        let bDoc = try! await api.uploadPDF(fileURL: workRoot.appendingPathComponent("paper_beta.pdf"), folderId: nil)
        let cDoc = try! await api.uploadPDF(fileURL: workRoot.appendingPathComponent("paper_gamma.pdf"), folderId: nil)

        // Wait parse complete (parse_status == ready) for Attention
        for _ in 0..<200 {
            try? await Task.sleep(nanoseconds: 300_000_000)
            if let d = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(attDoc.id)"), d.parseStatus == "ready" {
                attDoc = d
                break
            }
        }
        // Seed REAL Chinese translations into isolated DB then stop scripted translation tasks if still running
        _ = try? await api.sendJSON("POST", "/api/documents/\(attDoc.id)/task/pause", json: [:])
        let seed = Process()
        seed.executableURL = URL(fileURLWithPath: pythonBin)
        seed.arguments = [nativeDir.appendingPathComponent("Tests/seed_real_translations.py").path, dataDir.appendingPathComponent("academic_translator.db").path, mapURL.path]
        let outPipe = Pipe()
        seed.standardOutput = outPipe
        try? seed.run(); seed.waitUntilExit()
        print(String(data: outPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? "")
        // Force recompute stats
        _ = try? await api.sendJSON("PATCH", "/api/documents/\(attDoc.id)", json: [:])
        // Trigger vector PDF build
        let vecDest = workRoot.appendingPathComponent("att-vec.pdf")
        _ = try? await api.downloadPDFToLocal(endpointPath: "/api/documents/\(attDoc.id)/translated-vector-pdf", destination: vecDest)
        attDoc = (try? await api.getDecoded(DocumentItem.self, "/api/documents/\(attDoc.id)")) ?? attDoc

        // ---------- Snapshot 1: TabBarView ----------
        let tabState = AppState()
        var tc = TabCollection()
        _ = tc.openDocument(docId: "d-att", title: "Attention Is All You Need")
        _ = tc.openDocument(docId: "d-biref", title: "BiRefNet-V2: Rethinking Bilateral Reference")
        tc.togglePin(id: "doc:d-biref")
        _ = tc.openDocument(docId: "d-sam", title: "Segment Anything")
        _ = tc.openDocument(docId: "d-k3", title: "KK3 Technical Report")
        _ = tc.openDocument(docId: "d-sv", title: "A_Visual_Representation_for_Designing_Images")
        tc.select("doc:d-biref")
        tabState.tabCollection = tc
        tabState.backendConnected = true

        let tabHost = NSHostingView(rootView: TabBarView(appState: tabState).frame(width: 1320, height: 38).background(Color.white))
        snapshotView(tabHost, size: CGSize(width: 1320, height: 44), to: outDir.appendingPathComponent("01-tabbar.png"), settleSeconds: 0.4)
        print("Saved 01-tabbar.png")

        // ---------- Snapshot 2: LibraryView with realistic data ----------
        let libState = AppState()
        libState.folders = (try? await api.fetchFolders()) ?? folders ?? []
        libState.librarySummary = (all: 6, recent: 4, uncategorized: 3, trash: 0)
        libState.backendConnected = true
        // Build representative document items by decoding JSON from API results
        var docsForLib: [DocumentItem] = []
        if let fetched = try? await api.fetchDocuments(view: "all", limit: 50).items {
            docsForLib = fetched
        }
        libState.documents = docsForLib.filter { $0.folderId == nil }
        if libState.documents.isEmpty { libState.documents = docsForLib }

        let libHost = NSHostingView(rootView: LibraryView(appState: libState).frame(width: 1280, height: 800))
        snapshotView(libHost, size: CGSize(width: 1280, height: 800), to: outDir.appendingPathComponent("02-library.png"), settleSeconds: 0.6)
        print("Saved 02-library.png")

        // ---------- Real BilingualStageNSView Stage Tests ----------
        let rModel = ReaderTabModel(doc: attDoc, api: api)
        rModel.start()
        for _ in 0..<150 {
            try? await Task.sleep(nanoseconds: 100_000_000)
            if rModel.originalDoc != nil && rModel.translatedDoc != nil && rModel.pageMetas[1] != nil { break }
        }
        await rModel.loadMetasConcurrently(pages: Array(1...min(rModel.pageCount, 6)))

        let stage = BilingualStageNSView()
        stage.model = rModel
        let stageWindow = NSWindow(contentRect: NSRect(origin: NSPoint(x: -8000, y: -8000), size: NSSize(width: 1440, height: 900)), styleMask: [.borderless], backing: .buffered, defer: false)
        stageWindow.isReleasedWhenClosed = false
        stageWindow.contentView = stage
        stage.frame = stageWindow.contentView!.bounds
        stage.syncDocuments()
        stage.syncPageMetas()
        stage.needsLayout = true
        stage.layoutSubtreeIfNeeded()
        stage.displayIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(1.5))

        let leftCount = stage.debugMountedLeftCount()
        print("Mounted left views initially: \(leftCount), rows: \(stage.debugContentRowCount())")
        await expect(leftCount >= 2 && leftCount <= 10, "stage mounts windowed page views (>=2 and <=10, not all 15 pages)")

        // Snapshot 3: Reader via ReaderView (with toolbar, zoom capsule, status bar) around real stage?
        // Render the stage NSView directly with toolbar composed above it for crisp native check.
        snapshotView(stage, size: CGSize(width: 1440, height: 880), to: outDir.appendingPathComponent("03-reader-bilingual-stage.png"), settleSeconds: 1.0)
        print("Saved 03-reader-bilingual-stage.png")

        // Hover test: find a translated box on page 1 and hover its center
        if let meta1 = rModel.pageMetas[1],
           let item = meta1.items.first(where: { !(meta1.translatedBoxes[$0.id]?.isEmpty ?? true) && $0.translation.contains(where: { ch in ch.unicodeScalars.contains(where: { scalar in scalar.value >= 0x4E00 }) }) }),
           let box = meta1.translatedBoxes[item.id]?.first {
            // Compute center in PDFKit page space on right page
            if let rvIndex = stage.debugLeftViewFrame(0), let rPage = rModel.translatedDoc?.page(at: 0) {
                _ = rvIndex
                let boxH = rPage.bounds(for: .cropBox).height
                let pdfCenter = CoordinateMath.pdfKitRect(fromPyMuPDF: box, pageHeight: boxH, pageOrigin: rPage.bounds(for: .cropBox).origin)!.centerPoint()
                // Convert from right PDF page -> right PDFView -> stage contentView via stage layout frames
                // Use internal content conversion: compute point inside rightFrame proportionally
                // Easier: find via py point ratio inside rightFrame rect
                if let metaW = Optional(meta1.pageWidth), metaW > 0 {
                    let rowW = meta1.pageWidth
                    let rowH = meta1.pageHeight
                    // Find rightFrame of row 0 by using debug hook on right view frame:
                    if let rightFrame = stage.debugRightViewFrame(0) {
                        let fx = box[0] + (box[2] - box[0]) / 2
                        let fy = box[1] + (box[3] - box[1]) / 2
                        // Account for PDFKit PDFView autoScales letterbox (aspect identical so fills exactly)
                        let px = rightFrame.minX + (fx / CGFloat(rowW)) * rightFrame.width
                        let py = rightFrame.minY + (fy / CGFloat(rowH)) * rightFrame.height
                        _ = pdfCenter
                        _ = rPage
                        stage.debugHoverAtContentPoint(CGPoint(x: px, y: py))
                        let counts = stage.debugOverlayRects()
                        print("Hover overlay counts:", counts, "tooltip visible:", stage.debugTooltipVisible())
                        expect(counts.primary > 0 && counts.linked > 0, "hover on translated sentence draws BOTH linked highlight rects")
                        expect(stage.debugTooltipVisible(), "hover shows tooltip card without clicking")
                        snapshotView(stage, size: CGSize(width: 1440, height: 880), to: outDir.appendingPathComponent("04-reader-hover.png"), settleSeconds: 0.8)
                        print("Saved 04-reader-hover.png")
                    }
                }
            }
        }

        // Cursor-anchored zoom accuracy test on real NSClipView
        stage.fitWidth()
        RunLoop.current.run(until: Date().addingTimeInterval(0.3))
        let cursorStagePt = CGPoint(x: 720, y: 450)
        let contentUnderCursor = stage.debugContentPointForStagePoint(cursorStagePt)
        let beforeStagePt = stage.debugStagePointForContentPoint(contentUnderCursor)
        let mapped = stage.debugPerformZoomAtContentAnchor(2.0, contentAnchor: contentUnderCursor) ?? contentUnderCursor
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let afterStagePt = stage.debugStagePointForContentPoint(mapped)
        let dx = abs(afterStagePt.x - beforeStagePt.x)
        let dy = abs(afterStagePt.y - beforeStagePt.y)
        print(String(format: "Cursor anchor drift after 2x zoom: dx=%.3f pt, dy=%.3f pt", dx, dy))
        expect(dx < 1.0 && dy < 1.0, "cursor-anchored zoom keeps point under cursor stationary (< 1pt drift on real NSScrollView)")

        snapshotView(stage, size: CGSize(width: 1440, height: 880), to: outDir.appendingPathComponent("05-reader-zoomed.png"), settleSeconds: 0.8)

        // ---------- Snapshot 6: Inline edit card view ----------
        if let meta1 = rModel.pageMetas[1], let item = meta1.items.first {
            let editView = SentenceInlineEditorView(model: rModel, initialTarget: .group(item), onClose: {})
                .frame(width: 420)
            let editHost = NSHostingView(rootView: editView)
            editHost.layoutSubtreeIfNeeded()
            let fitting = editHost.fittingSize
            snapshotView(editHost, size: CGSize(width: 440, height: max(300, fitting.height + 10)), to: outDir.appendingPathComponent("06-edit-popover.png"), settleSeconds: 0.4)
            print("Saved 06-edit-popover.png")
        }

        // ---------- Snapshot 7: Settings (third-party API) ----------
        let extHost = NSHostingView(rootView: ExternalAPISettingsSection(appState: libState).frame(width: 620, height: 540))
        snapshotView(extHost, size: CGSize(width: 620, height: 540), to: outDir.appendingPathComponent("07-settings-external.png"), settleSeconds: 0.5)
        print("Saved 07-settings-external.png")

        // ---------- Snapshot 7b: Settings (default CTranslate2 + OPUS-MT local NMT) ----------
        let nmtHost = NSHostingView(rootView: NMTSettingsSection(appState: libState).frame(width: 620, height: 660))
        snapshotView(nmtHost, size: CGSize(width: 620, height: 660), to: outDir.appendingPathComponent("07b-settings-nmt.png"), settleSeconds: 0.6)
        print("Saved 07b-settings-nmt.png")

        // ---------- Snapshot 8: Full RootView with open tabs over reader ----------
        let rootState = AppState()
        rootState.startSidecarIfNeeded()
        rootState.folders = (try? await api.fetchFolders()) ?? folders ?? []
        rootState.documents = docsForLib
        // Connect naturally through sidecar instance-info reuse, then open tabs.
        for _ in 0..<200 {
            try? await Task.sleep(nanoseconds: 100_000_000)
            if rootState.api != nil { break }
        }
        await rootState.refreshLibrary()
        for _ in 0..<50 {
            if !rootState.documents.isEmpty { break }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        let fullAttOpt = try? await api.getDecoded(DocumentItem.self, "/api/documents/\(attDoc.id)")
        if let fullAtt = fullAttOpt {
            rootState.openDocument(fullAtt)
        }
        if let fullB = rootState.documents.first(where: { $0.id == bDoc.id }),
           let fullC = rootState.documents.first(where: { $0.id == cDoc.id }) {
            rootState.openDocument(fullAttOpt ?? attDoc)
            rootState.openDocument(fullB)
            rootState.openDocument(fullC)
            rootState.openDocument(fullAttOpt ?? attDoc)
        }
        for _ in 0..<150 {
            try? await Task.sleep(nanoseconds: 100_000_000)
            if let m0 = rootState.readerModel(for: attDoc.id), m0.originalDoc != nil && m0.translatedDoc != nil && m0.pageMetas[1] != nil { break }
        }
        RunLoop.current.run(until: Date().addingTimeInterval(1.2))
        let rootHost = NSHostingView(rootView: RootView(appState: rootState).frame(width: 1440, height: 900))
        snapshotView(rootHost, size: CGSize(width: 1440, height: 900), to: outDir.appendingPathComponent("08-full-app-window.png"), settleSeconds: 1.2)
        print("Saved 08-full-app-window.png")

        stage.teardown()
        stageWindow.contentView = nil
        stageWindow.close()
        await sidecar.stopAsync(timeout: 10)
        try? fm.removeItem(at: workRoot)
    }
}

private extension CGRect {
    func centerPoint() -> CGPoint { CGPoint(x: midX, y: midY) }
}
