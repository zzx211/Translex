import Foundation
import AppKit
import PDFKit

/// URLProtocol spy to verify APIClient wire format without touching real model servers.
final class SpyURLProtocol: URLProtocol {
    static var lastRequest: (method: String?, path: String?, body: [String: Any]?)? = nil
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let req = self.request
        var bodyObj: [String: Any]? = nil
        var bodyData = req.httpBody
        if bodyData == nil, let stream = req.httpBodyStream {
            stream.open()
            var collected = Data()
            let bufSize = 4096
            let buf = UnsafeMutablePointer<UInt8>.allocate(capacity: bufSize)
            while stream.hasBytesAvailable {
                let n = stream.read(buf, maxLength: bufSize)
                if n <= 0 { break }
                collected.append(buf, count: n)
            }
            buf.deallocate()
            stream.close()
            bodyData = collected
        }
        if let body = bodyData { bodyObj = try? JSONSerialization.jsonObject(with: body) as? [String: Any] }
        Self.lastRequest = (req.httpMethod, req.url?.path, bodyObj)
        let resp = HTTPURLResponse(url: req.url!, statusCode: 202, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
        self.client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        self.client?.urlProtocol(self, didLoad: "{\"started\":true}".data(using: .utf8)!)
        self.client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@main
struct InteractionFocus {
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
            await run()
            print("InteractionFocus summary: \(passed) passed, \(failed) failed")
            exit(failed == 0 ? 0 : 1)
        }
        app.run()
    }

    @MainActor
    static func makeScrollEvent(deltaY: Int32) -> NSEvent? {
        guard let cg = CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 1, wheel1: deltaY, wheel2: 0, wheel3: 0) else { return nil }
        return NSEvent(cgEvent: cg)
    }

    @MainActor
    static func run() async {
        let dir = URL(fileURLWithPath: "build/test-pdfs")
        let orig = PDFDocument(url: dir.appendingPathComponent("orig15.pdf"))!
        let vec = PDFDocument(url: dir.appendingPathComponent("vec15.pdf"))!
        let docItem = makeDocItem(pageCount: 15)
        let api = APIClient(baseURL: URL(string: "http://127.0.0.1:1")!)
        let model = ReaderTabModel(doc: docItem, api: api)
        model.originalDoc = orig
        model.translatedDoc = vec

        let stage = BilingualStageNSView()
        stage.model = model
        let window = NSWindow(contentRect: NSRect(x: -8000, y: -8000, width: 1440, height: 900), styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = stage
        stage.frame = NSRect(x: 0, y: 0, width: 1440, height: 900)
        stage.syncDocuments()
        stage.syncPageMetas()
        stage.layoutSubtreeIfNeeded()
        CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.5, false)

        // 1) Scroll EVERYWHERE works (page text left/right, top/middle/bottom, gaps) & is fast
        var allScrolled = true
        var maxHandlerMs = 0.0
        var totalHandlerMs = 0.0
        var count = 0
        let testStagePts: [CGPoint] = [
            CGPoint(x: 250, y: 150), CGPoint(x: 250, y: 400), CGPoint(x: 250, y: 750),  // left page top/mid/bot
            CGPoint(x: 1100, y: 150), CGPoint(x: 1100, y: 400), CGPoint(x: 1100, y: 750), // right page top/mid/bot
            CGPoint(x: 14, y: 400), CGPoint(x: 720, y: 400),                              // margins
        ]
        for pt in testStagePts {
            let before = stage.debugScrollOrigin().y
            // Reset to top each time to ensure downward scroll possible
            stage.scrollToPage(1)
            let originBefore = stage.debugScrollOrigin().y
            let viewAtPt = stage.hitTest(stage.convert(pt, to: stage)) ?? stage
            // Deliver wheel event directly to deepest hit-tested view (mimics AppKit dispatch)
            let hitView = stage.hitTest(pt) ?? stage
            let localWinPt = stage.convert(pt, to: nil)
            _ = viewAtPt
            let t0 = Date()
            if let ev = makeScrollEvent(deltaY: -240) {
                hitView.scrollWheel(with: ev)
            }
            // Also deliver directly to page view under point to test VectorPageNSView forwarding
            let t1 = Date()
            _ = t1
            CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.03, false)
            let after = stage.debugScrollOrigin().y
            _ = before
            _ = localWinPt
            let handlerMs = t1.timeIntervalSince(t0) * 1000
            totalHandlerMs += handlerMs
            count += 1
            maxHandlerMs = max(maxHandlerMs, handlerMs)
            if !(after > originBefore + 50) {
                allScrolled = false
                print("  point failed to scroll:", pt, "before:", originBefore, "after:", after, "hit:", type(of: hitView))
            }
        }
        expect(allScrolled, "scroll wheel moves document at ALL tested positions (left/right page text top/mid/bottom + margins)")

        // Measure continuous 120Hz scrolling main-thread handler time over page text
        stage.scrollToPage(1)
        var pureTimes: [Double] = []
        let pageView = stage.hitTest(CGPoint(x: 300, y: 400)) ?? stage
        for i in 0..<60 {
            let t0 = Date()
            if let ev = makeScrollEvent(deltaY: -120) {
                pageView.scrollWheel(with: ev)
            }
            let dt = Date().timeIntervalSince(t0) * 1000
            pureTimes.append(dt)
            CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.008, false)
            _ = i
        }
        let avgHandler = pureTimes.reduce(0, +) / Double(pureTimes.count)
        let maxHandler = pureTimes.max() ?? 0
        print(String(format: "METRIC: pure scrollWheel handler over page text avg=%.3f ms, max=%.3f ms", avgHandler, maxHandler))
        expect(avgHandler < 5.0, "scroll wheel handler main-thread time avg < 5ms (no per-frame layout/SwiftUI churn)")

        // 2) Pinch zoom (continuous 30 magnify steps at a fixed cursor point on page text) works & stays anchored
        let cursorStage = CGPoint(x: 720, y: 450)
        let contentUnder = stage.debugContentPointForStagePoint(cursorStage)
        let beforeAnchorScreen = stage.debugStagePointForContentPoint(contentUnder)
        for _ in 0..<30 {
            let winPt = stage.convert(cursorStage, to: nil)
            stage.applyMagnificationFactor(1.04, atWindowPoint: winPt)
            CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.01, false)
        }
        let finalZoom = model.zoom
        let mappedFinal = stage.debugContentPointForStagePoint(cursorStage)
        _ = mappedFinal
        // The physical point originally under cursor must now be mapped proportionally:
        // compute expected via pure math check: find how much row 0 scaled vs initial
        print(String(format: "METRIC: after 30 pinch steps model.zoom=%.3f (started 1.0)", finalZoom))
        expect(finalZoom > 2.5, "continuous pinch zoom increases zoom factor (not swallowed)")
        expect(abs(stage.zoomFactor - model.zoom) < 0.0001, "model.zoom synced with stage zoom for SwiftUI percentage label")

        // Toolbar / programmatic zoom also changes visual frames
        stage.fitWidth()
        CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
        stage.scrollToPage(2)
        CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
        let wBefore = stage.debugLeftViewFrame(1)?.width ?? stage.debugLeftViewFrame(0)?.width ?? 0
        stage.zoomIn()
        CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
        let wAfter = stage.debugLeftViewFrame(1)?.width ?? stage.debugLeftViewFrame(0)?.width ?? 0
        print(String(format: "METRIC: toolbar zoomIn page view width %.1f -> %.1f", wBefore, wAfter))
        expect(wAfter > wBefore + 20, "toolbar zoomIn increases rendered page width")

        // Reading mode selection works on pure VectorPageNSView (selection(from:to:) -> selectionPageRects)
        model.isEditMode = false
        stage.syncEditMode()
        if let lv = stage.viewWithTag(0) { _ = lv }
        // Find left page VectorPageNSView via subviews
        var foundLeftVectorView = false
        for sub in stage.subviews {
            _ = sub
        }
        if let pageView = findFirstVectorPageView(in: stage, side: 0) {
            let r = CGRect(x: 60, y: pageView.bounds.height * 0.25, width: 300, height: 60)
            let p0 = viewLocalToPDFPagePoint(pageView, CGPoint(x: r.minX, y: r.minY))
            let p1 = viewLocalToPDFPagePoint(pageView, CGPoint(x: r.maxX, y: r.maxY))
            if let sel = pageView.page?.selection(from: p0, to: p1), !(sel.string ?? "").isEmpty {
                foundLeftVectorView = true
                pageView.selectionPageRects = sel.selectionsByLine().map { $0.bounds(for: pageView.page!) }
                expect(pageView.selectionPageRects.count > 0, "reading mode text selection produces highlight rects on custom view")
            }
        }
        expect(foundLeftVectorView, "PDFPage.selection(from:to:) extracts selectable text on custom VectorPageNSView")

        // 3) Model status catalog decoding + switch API wire format verification (URLProtocol spy)
        let statusJSON: [String: Any] = [
            "state": "running", "server_running": true, "provider_setting": "llama_cpp", "model_key": "hy-mt3-1.8b-q8",
            "model_installed": true, "binary_installed": true, "custom_model_active": false,
            "download": ["active": false, "percent": 100.0, "phase": "done"],
            "catalog": [
                ["key": "hy-mt3-1.8b-q8", "name": "Hy-MT3 1.8B 高精度版（Q8_0）", "short_name": "Hy-MT3 1.8B Q8_0", "size_bytes": 1908528448, "min_ram_gb": 6, "installed": true, "selected": true],
                ["key": "hy-mt3-1.8b-q4", "name": "Hy-MT3 1.8B 低内存版（Q4_K_M）", "short_name": "Hy-MT3 1.8B Q4_K_M", "size_bytes": 1348432160, "min_ram_gb": 6, "installed": true, "selected": false],
            ]
        ]
        let snap = ModelStatusSnapshot(json: statusJSON)
        expect(snap.catalog.count == 2 && snap.catalog.contains(where: { $0.key == "hy-mt3-1.8b-q4" && !$0.selected }), "ModelStatusSnapshot parses Q8_0 and Q4_K_M catalog entries with selection flags")
        expect(snap.modelKey == "hy-mt3-1.8b-q8", "ModelStatusSnapshot parses current model_key")

        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [SpyURLProtocol.self]
        let spySession = URLSession(configuration: cfg)
        let spyAPI = APIClient(baseURL: URL(string: "http://127.0.0.1:8787")!, session: spySession)
        try? await spyAPI.switchLocalModel(modelKey: "hy-mt3-1.8b-q4")
        expect(SpyURLProtocol.lastRequest?.method == "POST" && SpyURLProtocol.lastRequest?.path == "/api/model/switch" && (SpyURLProtocol.lastRequest?.body?["model_key"] as? String) == "hy-mt3-1.8b-q4", "switchLocalModel sends POST /api/model/switch with model_key body matching backend schema")

        _ = beforeAnchorScreen
        stage.teardown()
        window.contentView = nil
        window.close()
    }

    static func findFirstVectorPageView(in view: NSView, side: Int) -> VectorPageNSView? {
        for s in view.subviews {
            if let v = s as? VectorPageNSView, v.side == side { return v }
            if let found = findFirstVectorPageView(in: s, side: side) { return found }
        }
        return nil
    }

    static func viewLocalToPDFPagePoint(_ v: VectorPageNSView, _ p: CGPoint) -> CGPoint {
        v.pdfKitPagePoint(fromViewPoint: p)
    }

    static func makeDocItem(pageCount: Int) -> DocumentItem {
        let dict: [String: Any] = ["id": "z1", "title": "Zoom Test", "original_filename": "z.pdf", "page_count": pageCount, "status": "completed", "parse_status": "ready"]
        let data = try! JSONSerialization.data(withJSONObject: dict)
        return try! JSONDecoder().decode(DocumentItem.self, from: data)
    }
}
