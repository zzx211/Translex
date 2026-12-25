import SwiftUI
import AppKit
import PDFKit

// MARK: - Pure vector NSView page renderer (NO nested PDFView / nested NSScrollView!)

/// Renders a PDFPage directly via CoreGraphics into its layer-backed NSView.
/// Only ONE NSScrollView exists in the hierarchy (the outer stage scroll view), so wheel/trackpad
/// scrolling and pinch gestures are never swallowed by internal PDFView scroll views.
final class VectorPageNSView: NSView {
    weak var stage: BilingualStageNSView?
    var side: Int = 0        // 0 = left original, 1 = right translated
    var pageIndex: Int = 0   // 0-based
    var page: PDFPage? { didSet { needsDisplay = true } }

    /// Selection rectangles in PDFKit page coordinates (bottom-left origin)
    var selectionPageRects: [CGRect] = [] { didSet { needsDisplay = true } }

    override var isFlipped: Bool { false } // standard bottom-left PDF coordinate system

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layerContentsRedrawPolicy = .onSetNeedsDisplay
        layer?.backgroundColor = NSColor.white.cgColor
        layer?.shadowColor = NSColor.black.cgColor
        layer?.shadowOpacity = 0.09
        layer?.shadowRadius = 7
        layer?.shadowOffset = NSSize(width: 0, height: -2)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func viewDidChangeBackingProperties() {
        super.viewDidChangeBackingProperties()
        updateContentsScale()
        needsDisplay = true
    }

    private func updateContentsScale() {
        let s = window?.backingScaleFactor ?? NSScreen.main?.backingScaleFactor ?? 2.0
        layer?.contentsScale = s
    }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        updateContentsScale()
    }

    private struct Mapping {
        let s: CGFloat
        let ox: CGFloat
        let oy: CGFloat
        let pageW: CGFloat
        let pageH: CGFloat
        let boxMinX: CGFloat
        let boxMinY: CGFloat
    }

    private func mapping() -> Mapping? {
        guard let page else { return nil }
        let b = page.bounds(for: .cropBox)
        guard b.width > 0, b.height > 0, bounds.width > 0, bounds.height > 0 else { return nil }
        let s = min(bounds.width / b.width, bounds.height / b.height)
        let dw = b.width * s, dh = b.height * s
        return Mapping(s: s, ox: (bounds.width - dw) / 2, oy: (bounds.height - dh) / 2,
                       pageW: b.width, pageH: b.height, boxMinX: b.minX, boxMinY: b.minY)
    }

    /// View point (bottom-left NSView coords) -> PyMuPDF top-left page point
    func pyPoint(fromViewPoint v: CGPoint) -> CGPoint {
        guard let m = mapping() else { return .zero }
        let x = (v.x - m.ox) / m.s
        let yTop = m.pageH - (v.y - m.oy) / m.s
        return CGPoint(x: x, y: yTop)
    }

    /// PyMuPDF top-left rect [x0,y0,x1,y1] -> view rect (bottom-left NSView coords)
    func viewRect(fromPyRect r: [CGFloat]) -> CGRect? {
        guard r.count >= 4, let m = mapping() else { return nil }
        let x0 = min(r[0], r[2]), x1 = max(r[0], r[2])
        let y0 = min(r[1], r[3]), y1 = max(r[1], r[3])
        return CGRect(x: m.ox + x0 * m.s, y: m.oy + (m.pageH - y1) * m.s, width: (x1 - x0) * m.s, height: (y1 - y0) * m.s)
    }

    /// View point (bottom-left NSView coords) -> PDFKit page coordinate point (for PDFSelection / annotations)
    func pdfKitPagePoint(fromViewPoint v: CGPoint) -> CGPoint {
        guard let m = mapping() else { return .zero }
        return CGPoint(x: m.boxMinX + (v.x - m.ox) / m.s, y: m.boxMinY + (v.y - m.oy) / m.s)
    }

    /// PDFKit page rect -> view rect (bottom-left NSView coords)
    func viewRect(fromPDFKitPageRect r: CGRect) -> CGRect? {
        guard let m = mapping() else { return nil }
        return CGRect(x: m.ox + (r.minX - m.boxMinX) * m.s, y: m.oy + (r.minY - m.boxMinY) * m.s, width: r.width * m.s, height: r.height * m.s)
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        NSColor.white.setFill()
        bounds.fill()

        guard let page, let m = mapping(), let ctx = NSGraphicsContext.current?.cgContext else { return }
        ctx.saveGState()
        ctx.translateBy(x: m.ox, y: m.oy)
        ctx.scaleBy(x: m.s, y: m.s)
        page.draw(with: .cropBox, to: ctx)
        ctx.restoreGState()

        // Draw reading-mode selection highlights on top (only when selection changes)
        if !selectionPageRects.isEmpty {
            NSColor(srgbRed: 0.15, green: 0.42, blue: 0.92, alpha: 0.26).setFill()
            for r in selectionPageRects {
                if let vr = viewRect(fromPDFKitPageRect: r) {
                    NSBezierPath(rect: vr).fill()
                }
            }
        }
    }

    // Event forwarding to single outer stage
    override func scrollWheel(with event: NSEvent) {
        if stage?.handleModifierWheelZoom(event) == true { return }
        nextResponder?.scrollWheel(with: event)
    }

    override func magnify(with event: NSEvent) {
        stage?.handleMagnifyGesture(event)
    }

    override func smartMagnify(with event: NSEvent) {
        stage?.handleSmartMagnify(event)
    }

    override func mouseDown(with event: NSEvent) {
        stage?.handleMouseDownInPage(self, event: event)
    }

    override func mouseDragged(with event: NSEvent) {
        stage?.handleMouseDraggedInPage(self, event: event)
    }

    override func mouseUp(with event: NSEvent) {
        stage?.handleMouseUpInPage(self, event: event)
    }
}

// MARK: - Hover highlight overlay (passes all hits through)

final class HoverOverlayNSView: NSView {
    var primaryRects: [CGRect] = []
    var linkedRects: [CGRect] = []

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.backgroundColor = NSColor.clear.cgColor
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        for r in linkedRects {
            let inset = r.insetBy(dx: -1.2, dy: -1.5)
            let path = NSBezierPath(roundedRect: inset, xRadius: 2.5, yRadius: 2.5)
            NSColor(srgbRed: 0.15, green: 0.42, blue: 0.92, alpha: 0.15).setFill()
            path.fill()
            NSColor(srgbRed: 0.15, green: 0.42, blue: 0.92, alpha: 0.34).setStroke()
            path.lineWidth = 0.6
            path.stroke()
        }
        for r in primaryRects {
            let inset = r.insetBy(dx: -1.2, dy: -1.5)
            let path = NSBezierPath(roundedRect: inset, xRadius: 2.5, yRadius: 2.5)
            NSColor(srgbRed: 0.15, green: 0.42, blue: 0.92, alpha: 0.24).setFill()
            path.fill()
            NSColor(srgbRed: 0.15, green: 0.42, blue: 0.92, alpha: 0.52).setStroke()
            path.lineWidth = 0.8
            path.stroke()
        }
    }
}

// MARK: - Floating hover tooltip card

final class HoverTooltipNSView: NSView {
    private let titleField = NSTextField(labelWithString: "")
    private let bodyField = NSTextField(wrappingLabelWithString: "")

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.backgroundColor = NSColor.white.withAlphaComponent(0.98).cgColor
        layer?.cornerRadius = 8
        layer?.borderColor = NSColor(srgbRed: 0.80, green: 0.85, blue: 0.92, alpha: 1).cgColor
        layer?.borderWidth = 0.8
        layer?.shadowColor = NSColor.black.cgColor
        layer?.shadowOpacity = 0.13
        layer?.shadowRadius = 12
        layer?.shadowOffset = NSSize(width: 0, height: -3)

        titleField.font = NSFont.systemFont(ofSize: 10.5, weight: .semibold)
        titleField.textColor = NSColor(srgbRed: 0.36, green: 0.45, blue: 0.55, alpha: 1)
        addSubview(titleField)

        bodyField.font = NSFont.systemFont(ofSize: 12.5, weight: .regular)
        bodyField.textColor = NSColor(srgbRed: 0.10, green: 0.12, blue: 0.16, alpha: 1)
        bodyField.lineBreakMode = .byWordWrapping
        bodyField.maximumNumberOfLines = 7
        bodyField.isSelectable = false
        addSubview(bodyField)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    func configure(title: String, body: String) -> CGSize {
        let width: CGFloat = 380
        titleField.stringValue = title
        var clean = body.trimmingCharacters(in: .whitespacesAndNewlines)
        if clean.count > 620 { clean = String(clean.prefix(620)) + " …" }
        bodyField.stringValue = clean.isEmpty ? "（暂无对应文本）" : clean

        titleField.frame = CGRect(x: 13, y: 9, width: width - 26, height: 15)
        let maxBodyW = width - 26
        let font = NSFont.systemFont(ofSize: 12.5, weight: .regular)
        let style = NSMutableParagraphStyle()
        style.lineBreakMode = .byWordWrapping
        let attrs: [NSAttributedString.Key: Any] = [.font: font, .paragraphStyle: style]
        let measured = (bodyField.stringValue as NSString).boundingRect(
            with: NSSize(width: maxBodyW, height: 500),
            options: [.usesLineFragmentOrigin, .usesFontLeading],
            attributes: attrs
        )
        let bodyH = ceil(min(175, max(18, measured.height)))
        bodyField.frame = CGRect(x: 13, y: 28, width: maxBodyW, height: bodyH)
        return CGSize(width: width, height: bodyH + 40)
    }
}

final class FlippedStageContentView: NSView {
    override var isFlipped: Bool { true }
}

// MARK: - Main bilingual stage (single NSScrollView, pure vector views)

final class BilingualStageNSView: NSView {
    var model: ReaderTabModel?

    private let scrollView = NSScrollView()
    private let contentView = FlippedStageContentView()
    private let overlay = HoverOverlayNSView()
    private let tooltip = HoverTooltipNSView()
    private lazy var copyButton: NSButton = {
        let b = NSButton(title: "复制选中文字", target: self, action: #selector(copySelectionClicked))
        b.bezelStyle = .rounded
        b.controlSize = .small
        b.font = NSFont.systemFont(ofSize: 11, weight: .medium)
        b.isHidden = true
        return b
    }()

    private var leftViews: [Int: VectorPageNSView] = [:]
    private var rightViews: [Int: VectorPageNSView] = [:]
    private var currentRows: [CoordinateMath.LayoutRow] = []
    private var lastSyncedOriginalDoc: PDFDocument?
    private var lastSyncedTranslatedDoc: PDFDocument?
    private var lastVisibleWindow: ClosedRange<Int>?

    var zoomFactor: CGFloat = 1.0
    private var trackingAreaRef: NSTrackingArea?
    private var hoverTarget: EditTarget?
    private var lockedEditTarget: EditTarget?
    private var positionObserver: NSObjectProtocol?
    private var scrollReportPending = false
    private var lastMouseWindowPoint: NSPoint?

    // Reading-mode drag selection state
    private var dragStartContentPt: CGPoint?
    private var dragStartPDFPage: PDFPage?
    private var dragStartSide: Int = 0
    private var activeSelectionString: String = ""

    private let colGap: CGFloat = 20
    private let rowGap: CGFloat = 22
    private let outerPadding: CGFloat = 26
    private let topPadding: CGFloat = 20
    private let bottomPadding: CGFloat = 34

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.backgroundColor = Brand.stageBackground.cgColor

        scrollView.borderType = .noBorder
        scrollView.drawsBackground = true
        scrollView.backgroundColor = Brand.stageBackground
        scrollView.hasVerticalScroller = true
        scrollView.hasHorizontalScroller = true
        scrollView.autohidesScrollers = true
        scrollView.scrollerStyle = .overlay
        scrollView.allowsMagnification = false
        scrollView.contentView.postsBoundsChangedNotifications = true
        scrollView.documentView = contentView
        addSubview(scrollView)

        contentView.addSubview(overlay, positioned: .above, relativeTo: nil)
        tooltip.isHidden = true
        addSubview(tooltip, positioned: .above, relativeTo: nil)
        addSubview(copyButton, positioned: .above, relativeTo: nil)

        positionObserver = NotificationCenter.default.addObserver(
            forName: NSView.boundsDidChangeNotification,
            object: scrollView.contentView,
            queue: .main
        ) { [weak self] _ in
            self?.handleScrollBoundsChanged()
        }
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func layout() {
        super.layout()
        scrollView.frame = bounds
        relayoutPreservingViewportTopLeft()
        updateTrackingAreas()
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let existing = trackingAreaRef { removeTrackingArea(existing) }
        let area = NSTrackingArea(
            rect: bounds,
            options: [.mouseMoved, .mouseEnteredAndExited, .activeInKeyWindow, .inVisibleRect],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(area)
        trackingAreaRef = area
    }

    override func scrollWheel(with event: NSEvent) {
        if handleModifierWheelZoom(event) { return }
        super.scrollWheel(with: event)
    }

    override func magnify(with event: NSEvent) {
        handleMagnifyGesture(event)
    }

    override func smartMagnify(with event: NSEvent) {
        handleSmartMagnify(event)
    }

    // MARK: - Document & metadata sync

    func syncDocuments() {
        if let doc = model?.originalDoc, doc !== lastSyncedOriginalDoc {
            lastSyncedOriginalDoc = doc
            refreshPDFPagesOnMountedViews()
            relayoutPreservingViewportTopLeft()
        }
        if let doc = model?.translatedDoc, doc !== lastSyncedTranslatedDoc {
            lastSyncedTranslatedDoc = doc
            refreshPDFPagesOnMountedViews()
            relayoutPreservingViewportTopLeft()
        }
    }

    func syncPageMetas() {
        updateVisibleViews()
        if hoverTarget != nil { recomputeHoverOverlay() }
    }

    func syncEditorHighlight() {
        let cur = model?.editingTarget
        if cur?.id != lockedEditTarget?.id {
            lockedEditTarget = cur
            recomputeHoverOverlay()
        }
    }

    func syncEditMode() {
        if model?.isEditMode != true {
            clearSelection()
        }
        refreshPDFPagesOnMountedViews()
    }

    private func pageCount() -> Int {
        guard let m = model else { return 1 }
        let c = m.doc.pageCount > 0 ? m.doc.pageCount : (m.originalDoc?.pageCount ?? 1)
        return max(1, c)
    }

    private func leftAspect(for index: Int) -> CGFloat {
        guard let m = model else { return 1.294 }
        if let page = m.originalDoc?.page(at: index) {
            let b = page.bounds(for: .cropBox)
            if b.width > 0, b.height > 0 { return b.height / b.width }
        }
        if let meta = m.pageMetas[index + 1], meta.pageWidth > 0, meta.pageHeight > 0 {
            return CGFloat(meta.pageHeight / meta.pageWidth)
        }
        return 1.294
    }

    private func rightAspect(for index: Int) -> CGFloat {
        if let page = model?.rightPDFPage(at: index) {
            let b = page.bounds(for: .cropBox)
            if b.width > 0, b.height > 0 { return b.height / b.width }
        }
        return leftAspect(for: index)
    }

    private func fitColumnWidth(viewportWidth: CGFloat) -> CGFloat {
        let vw = max(320, viewportWidth)
        return max(150, (vw - outerPadding * 2 - colGap) / 2)
    }

    private func computeCurrentRows(colWidth: CGFloat, viewportWidth: CGFloat) -> [CoordinateMath.LayoutRow] {
        let n = pageCount()
        let la = (0..<n).map { leftAspect(for: $0) }
        let ra = (0..<n).map { rightAspect(for: $0) }
        return CoordinateMath.computeRows(
            leftAspects: la,
            rightAspects: ra,
            colWidth: colWidth,
            colGap: colGap,
            rowGap: rowGap,
            outerPadding: outerPadding,
            topPadding: topPadding,
            viewportWidth: viewportWidth
        )
    }

    @discardableResult
    private func performRelayout(anchorContentOld: CGPoint?, anchorInStageBefore: CGPoint? = nil) -> CGPoint? {
        let clip = scrollView.contentView
        let viewportW = clip.bounds.width > 10 ? clip.bounds.width : max(400, bounds.width - 30)

        let oldRows = currentRows
        var anchorOld = anchorContentOld
        var desiredStage: CGPoint?
        if anchorOld == nil, !oldRows.isEmpty, viewportW > 10 {
            let tlStage = convert(scrollView.bounds.origin, from: scrollView)
            anchorOld = contentView.convert(tlStage, from: self)
            desiredStage = tlStage
        } else if let a = anchorOld {
            desiredStage = anchorInStageBefore ?? convert(a, from: contentView)
        }

        let colWidth = fitColumnWidth(viewportWidth: viewportW) * zoomFactor
        let newRows = computeCurrentRows(colWidth: colWidth, viewportWidth: viewportW)
        let contentW = max(viewportW, (colWidth * 2 + colGap) + outerPadding * 2)
        let contentH = CoordinateMath.totalContentHeight(rows: newRows, bottomPadding: bottomPadding, topPadding: topPadding)
        contentView.frame = CGRect(x: 0, y: 0, width: contentW, height: contentH)
        currentRows = newRows
        lastVisibleWindow = nil

        updateVisibleViews()
        for (i, lv) in leftViews where i < newRows.count { lv.frame = newRows[i].leftFrame; lv.needsDisplay = true }
        for (i, rv) in rightViews where i < newRows.count { rv.frame = newRows[i].rightFrame; rv.needsDisplay = true }
        overlay.frame = CGRect(x: 0, y: 0, width: contentW, height: contentH)

        var mappedResult: CGPoint? = nil
        if let oldA = anchorOld, let wantStage = desiredStage, !oldRows.isEmpty {
            let newAnchorInContent = CoordinateMath.mappedAnchorPoint(anchorInOld: oldA, oldRows: oldRows, newRows: newRows)
            mappedResult = newAnchorInContent
            applyAnchorCorrection(newAnchorInContent: newAnchorInContent, desiredInStage: wantStage)
        }
        recomputeHoverOverlay()
        scheduleScrollPositionReport()
        return mappedResult
    }

    private func relayoutPreservingViewportTopLeft() {
        performRelayout(anchorContentOld: nil, anchorInStageBefore: nil)
    }

    private func clampedClipOrigin(_ p: CGPoint) -> CGPoint {
        let clip = scrollView.contentView
        guard let doc = scrollView.documentView else { return p }
        let maxX = max(0, doc.frame.width - clip.bounds.width)
        let maxY = max(0, doc.frame.height - clip.bounds.height)
        return CGPoint(x: min(max(p.x, 0), maxX), y: min(max(p.y, 0), maxY))
    }

    private func applyAnchorCorrection(newAnchorInContent: CGPoint, desiredInStage: CGPoint) {
        let clip = scrollView.contentView
        for _ in 0..<3 {
            let nowInStage = convert(newAnchorInContent, from: contentView)
            let delta = CGPoint(x: nowInStage.x - desiredInStage.x, y: nowInStage.y - desiredInStage.y)
            if abs(delta.x) < 0.3 && abs(delta.y) < 0.3 { break }
            let wantOrigin = clampedClipOrigin(CGPoint(x: clip.bounds.origin.x + delta.x, y: clip.bounds.origin.y + delta.y))
            clip.scroll(wantOrigin)
            scrollView.reflectScrolledClipView(clip)
        }
    }

    // MARK: - Virtualized page views (±3 pages window)

    private func updateVisibleViews() {
        guard !currentRows.isEmpty else { return }
        let clip = scrollView.contentView
        let visibleRectInDoc = contentView.convert(clip.bounds, from: clip)
        var firstIdx = 0
        var lastIdx = currentRows.count - 1
        for r in currentRows {
            if r.frame.maxY >= visibleRectInDoc.minY { firstIdx = r.index; break }
            firstIdx = r.index
        }
        for r in currentRows.reversed() {
            if r.frame.minY <= visibleRectInDoc.maxY { lastIdx = r.index; break }
            lastIdx = r.index
        }
        let low = max(0, firstIdx - 3)
        let high = min(currentRows.count - 1, lastIdx + 3)
        let windowRange = low...high
        if lastVisibleWindow == windowRange {
            return // Nothing changed -> zero frame/layout work during scrolling!
        }
        lastVisibleWindow = windowRange
        let keep = Set(windowRange)

        for idx in leftViews.keys.filter({ !keep.contains($0) }) {
            leftViews[idx]?.removeFromSuperview()
            leftViews.removeValue(forKey: idx)
        }
        for idx in rightViews.keys.filter({ !keep.contains($0) }) {
            rightViews[idx]?.removeFromSuperview()
            rightViews.removeValue(forKey: idx)
        }

        for idx in windowRange {
            if leftViews[idx] == nil, let lv = makeVectorView(side: 0, pageIndex: idx) {
                leftViews[idx] = lv
                contentView.addSubview(lv, positioned: .below, relativeTo: overlay)
            }
            if rightViews[idx] == nil, let rv = makeVectorView(side: 1, pageIndex: idx) {
                rightViews[idx] = rv
                contentView.addSubview(rv, positioned: .below, relativeTo: overlay)
            }
        }
        for (i, lv) in leftViews where i < currentRows.count { lv.frame = currentRows[i].leftFrame }
        for (i, rv) in rightViews where i < currentRows.count { rv.frame = currentRows[i].rightFrame }
    }

    private func makeVectorView(side: Int, pageIndex: Int) -> VectorPageNSView? {
        guard let m = model else { return nil }
        let frame = currentRows.indices.contains(pageIndex)
            ? (side == 0 ? currentRows[pageIndex].leftFrame : currentRows[pageIndex].rightFrame)
            : .zero
        let v = VectorPageNSView(frame: frame)
        v.stage = self
        v.side = side
        v.pageIndex = pageIndex
        v.page = side == 0 ? m.originalDoc?.page(at: pageIndex) : m.rightPDFPage(at: pageIndex)
        return v
    }

    private func refreshPDFPagesOnMountedViews() {
        guard let m = model else { return }
        for (idx, lv) in leftViews {
            let p = m.originalDoc?.page(at: idx)
            if lv.page !== p { lv.page = p }
        }
        for (idx, rv) in rightViews {
            let p = m.rightPDFPage(at: idx)
            if rv.page !== p { rv.page = p }
        }
        lastVisibleWindow = nil
        updateVisibleViews()
    }

    // MARK: - Zoom (cursor-anchored)

    func handleMagnifyGesture(_ event: NSEvent) {
        guard abs(event.magnification) > 0.0001 else { return }
        applyMagnificationFactor(1.0 + event.magnification, atWindowPoint: event.locationInWindow)
    }

    func applyMagnificationFactor(_ factorRaw: CGFloat, atWindowPoint windowPt: NSPoint) {
        let factor = max(0.5, factorRaw)
        let newZoom = CoordinateMath.clampedZoom(zoomFactor * factor)
        let anchorInContent = contentView.convert(windowPt, from: nil)
        let anchorInStage = convert(windowPt, from: nil)
        zoomFactor = newZoom
        performRelayout(anchorContentOld: anchorInContent, anchorInStageBefore: anchorInStage)
        syncModelZoom()
    }

    func handleSmartMagnify(_ event: NSEvent) {
        let target: CGFloat = zoomFactor > 1.15 ? 1.0 : 2.0
        let anchorInContent = contentView.convert(event.locationInWindow, from: nil)
        let anchorInStage = convert(event.locationInWindow, from: nil)
        zoomFactor = target
        performRelayout(anchorContentOld: anchorInContent, anchorInStageBefore: anchorInStage)
        syncModelZoom()
    }

    func handleModifierWheelZoom(_ event: NSEvent) -> Bool {
        let mods = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let isZoomModifier = mods.contains(.command) || mods.contains(.control) || mods.contains(.option)
        guard isZoomModifier, abs(event.scrollingDeltaY) > 0.01 else { return false }
        let sensitivity: CGFloat = event.hasPreciseScrollingDeltas ? 0.012 : 0.08
        let factor = exp(event.scrollingDeltaY * sensitivity)
        let anchorInContent = contentView.convert(event.locationInWindow, from: nil)
        let anchorInStage = convert(event.locationInWindow, from: nil)
        zoomFactor = CoordinateMath.clampedZoom(zoomFactor * factor)
        performRelayout(anchorContentOld: anchorInContent, anchorInStageBefore: anchorInStage)
        syncModelZoom()
        return true
    }

    func setZoomFactor(_ value: CGFloat, anchorWindowPoint: NSPoint? = nil) {
        let anchorInStage: CGPoint
        if let wp = anchorWindowPoint {
            anchorInStage = convert(wp, from: nil)
        } else {
            let clip = scrollView.contentView
            anchorInStage = convert(CGPoint(x: clip.bounds.midX, y: clip.bounds.midY), from: clip)
        }
        let anchorInContent = contentView.convert(anchorInStage, from: self)
        zoomFactor = CoordinateMath.clampedZoom(value)
        performRelayout(anchorContentOld: anchorInContent, anchorInStageBefore: anchorInStage)
        syncModelZoom()
    }

    private func syncModelZoom() {
        model?.updateZoom(zoomFactor)
    }

    func zoomIn() { setZoomFactor(zoomFactor * 1.2) }
    func zoomOut() { setZoomFactor(zoomFactor / 1.2) }
    func fitWidth() { setZoomFactor(1.0) }

    // MARK: - Scrolling & page indicator (throttled, no per-frame SwiftUI churn)

    private func handleScrollBoundsChanged() {
        updateVisibleViews()
        scheduleScrollPositionReport()
    }

    private func scheduleScrollPositionReport() {
        guard !scrollReportPending else { return }
        scrollReportPending = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) { [weak self] in
            guard let self else { return }
            self.scrollReportPending = false
            self.reportScrollPositionNow()
        }
    }

    private func reportScrollPositionNow() {
        guard let m = model, !currentRows.isEmpty else { return }
        let clip = scrollView.contentView
        let visibleDoc = contentView.convert(clip.bounds, from: clip)
        var topIdx = 0
        for r in currentRows {
            if r.frame.maxY > visibleDoc.minY + 10 { topIdx = r.index; break }
            topIdx = r.index
        }
        let totalH = max(1, (currentRows.last?.frame.maxY ?? 1) - topPadding)
        let ratio = min(1, max(0, (visibleDoc.minY - topPadding) / totalH))
        m.recordScroll(page: topIdx + 1, ratio: ratio)
    }

    func scrollToPage(_ pageNumber: Int) {
        guard pageNumber >= 1, pageNumber <= currentRows.count else { return }
        let targetRow = currentRows[pageNumber - 1]
        let docTop = CGPoint(x: 0, y: max(0, targetRow.frame.minY - topPadding * 0.6))
        let targetStageNow = convert(docTop, from: contentView)
        let desiredStage = convert(scrollView.bounds.origin, from: scrollView)
        let delta = CGPoint(x: targetStageNow.x - desiredStage.x, y: targetStageNow.y - desiredStage.y)
        let clip = scrollView.contentView
        clip.scroll(clampedClipOrigin(CGPoint(x: clip.bounds.origin.x + delta.x, y: clip.bounds.origin.y + delta.y)))
        scrollView.reflectScrolledClipView(clip)
        reportScrollPositionNow()
    }

    // MARK: - Hover correspondence & highlight

    override func mouseMoved(with event: NSEvent) {
        lastMouseWindowPoint = event.locationInWindow
        updateHover(atWindowPoint: event.locationInWindow)
        updateLinkCursor(atWindowPoint: event.locationInWindow)
    }

    override func mouseExited(with event: NSEvent) {
        clearHover()
        NSCursor.arrow.set()
    }

    private func updateLinkCursor(atWindowPoint windowPt: NSPoint) {
        guard model?.isEditMode == false else { NSCursor.arrow.set(); return }
        if findLinkAnnotation(atWindowPoint: windowPt) != nil {
            NSCursor.pointingHand.set()
        } else {
            NSCursor.arrow.set()
        }
    }

    private func updateHover(atWindowPoint windowPt: NSPoint) {
        guard model != nil else { clearHover(); return }
        let ptContent = contentView.convert(windowPt, from: nil)
        guard let row = currentRows.first(where: { ptContent.y >= $0.frame.minY - 4 && ptContent.y <= $0.frame.maxY + 4 }) else {
            clearHover()
            return
        }
        let isLeft: Bool
        if ptContent.x >= row.leftFrame.minX - 4 && ptContent.x <= row.leftFrame.maxX + 4 {
            isLeft = true
        } else if ptContent.x >= row.rightFrame.minX - 4 && ptContent.x <= row.rightFrame.maxX + 4 {
            isLeft = false
        } else {
            clearHover()
            return
        }
        guard let view = (isLeft ? leftViews[row.index] : rightViews[row.index]), view.page != nil else {
            clearHover()
            return
        }
        let local = view.convert(windowPt, from: nil)
        let pyPoint = view.pyPoint(fromViewPoint: local)
        guard let target = findTarget(metaPage: row.index + 1, isLeft: isLeft, pyPoint: pyPoint) else {
            clearHover()
            return
        }
        hoverTarget = target
        recomputeHoverOverlay()

        let title: String
        let body: String
        if let item = target.item {
            if isLeft {
                title = item.translationStatus == "preserved" ? "保留原文" : "对应译文"
                body = item.translation.isEmpty ? item.sourceText : item.translation
            } else {
                title = "对应原文"
                body = item.sourceText
            }
        } else if let label = target.label {
            title = isLeft ? "图内文字译文" : "图内原文"
            body = isLeft ? label.translation : label.sourceText
        } else {
            clearHover()
            return
        }
        let size = tooltip.configure(title: title, body: body)
        let locStage = convert(windowPt, from: nil)
        var x = locStage.x + 16
        if x + size.width > bounds.width - 8 { x = locStage.x - size.width - 14 }
        x = max(8, min(bounds.width - size.width - 8, x))
        var y = locStage.y - size.height - 14
        if y < 8 { y = locStage.y + 22 }
        y = max(8, min(bounds.height - size.height - 8, y))
        tooltip.frame = CGRect(x: x, y: y, width: size.width, height: size.height)
        if tooltip.superview !== self || tooltip.isHidden {
            addSubview(tooltip, positioned: .above, relativeTo: nil)
        }
        tooltip.isHidden = false
    }

    private func clearHover() {
        hoverTarget = nil
        tooltip.isHidden = true
        recomputeHoverOverlay()
    }

    private func findTarget(metaPage pageNum: Int, isLeft: Bool, pyPoint: CGPoint) -> EditTarget? {
        guard let meta = model?.pageMetas[pageNum] else { return nil }
        var best: EditTarget?
        var bestArea = CGFloat.greatestFiniteMagnitude

        for item in meta.items {
            let rects: [[CGFloat]]
            if isLeft {
                var r = item.sentenceIds.flatMap { meta.sentenceBboxes[$0] ?? [] }
                if r.isEmpty, let b = item.bbox { r = [b] }
                rects = r
            } else {
                let t = meta.translatedBoxes[item.id] ?? []
                if t.isEmpty, let b = item.bbox { rects = [b] } else { rects = t }
            }
            for r in rects where CoordinateMath.rectContains(r, point: pyPoint) {
                let area = CoordinateMath.rectArea(r)
                if area < bestArea {
                    bestArea = area
                    best = .group(item)
                }
            }
        }

        for label in meta.figureLabels where label.bbox.count >= 4 {
            let rects: [[CGFloat]]
            if isLeft {
                rects = [label.bbox]
            } else {
                let t = meta.translatedBoxes[label.id] ?? []
                rects = t.isEmpty ? [label.bbox] : t
            }
            for r in rects where CoordinateMath.rectContains(r, point: pyPoint) {
                let area = CoordinateMath.rectArea(r)
                if area < bestArea {
                    bestArea = area
                    best = .figure(label, page: pageNum)
                }
            }
        }
        return best
    }

    private func convertPyRect(_ r: [CGFloat], toOverlayVia view: VectorPageNSView) -> CGRect? {
        guard let vr = view.viewRect(fromPyRect: r) else { return nil }
        return overlay.convert(vr, from: view)
    }

    private func recomputeHoverOverlay() {
        let drawTarget = hoverTarget ?? lockedEditTarget
        guard let target = drawTarget, let meta = model?.pageMetas[target.page] else {
            overlay.primaryRects = []
            overlay.linkedRects = []
            overlay.needsDisplay = true
            return
        }
        let idx = target.page - 1
        guard let lv = leftViews[idx], let rv = rightViews[idx] else {
            overlay.primaryRects = []
            overlay.linkedRects = []
            overlay.needsDisplay = true
            return
        }

        var leftPyRects: [[CGFloat]] = []
        var rightPyRects: [[CGFloat]] = []
        if let item = target.item {
            var r = item.sentenceIds.flatMap { meta.sentenceBboxes[$0] ?? [] }
            if r.isEmpty, let b = item.bbox { r = [b] }
            leftPyRects = r
            let tr = meta.translatedBoxes[item.id] ?? []
            rightPyRects = tr.isEmpty ? (item.bbox.map { [$0] } ?? []) : tr
        } else if let label = target.label {
            if label.bbox.count >= 4 { leftPyRects = [label.bbox] }
            let tr = meta.translatedBoxes[label.id] ?? []
            rightPyRects = tr.isEmpty ? (label.bbox.count >= 4 ? [label.bbox] : []) : tr
        }

        let leftViewRects = leftPyRects.compactMap { convertPyRect($0, toOverlayVia: lv) }
        let rightViewRects = rightPyRects.compactMap { convertPyRect($0, toOverlayVia: rv) }

        if hoverTarget == nil {
            overlay.primaryRects = leftViewRects
            overlay.linkedRects = rightViewRects
        } else {
            var isLeftPrimary = true
            if let mouseWin = lastMouseWindowPoint, target.page - 1 < currentRows.count {
                let ptContent = contentView.convert(mouseWin, from: nil)
                isLeftPrimary = ptContent.x < currentRows[target.page - 1].rightFrame.minX
            }
            overlay.primaryRects = isLeftPrimary ? leftViewRects : rightViewRects
            overlay.linkedRects = isLeftPrimary ? rightViewRects : leftViewRects
        }
        overlay.needsDisplay = true
    }

    // MARK: - Mouse: edit click, reading-mode links & text selection

    func handleMouseDownInPage(_ view: VectorPageNSView, event: NSEvent) {
        lastMouseWindowPoint = event.locationInWindow
        guard let m = model else { return }

        if m.isEditMode {
            if view.page != nil {
                let local = view.convert(event.locationInWindow, from: nil)
                let pyPoint = view.pyPoint(fromViewPoint: local)
                if let target = findTarget(metaPage: view.pageIndex + 1, isLeft: view.side == 0, pyPoint: pyPoint) {
                    clearHover()
                    lockedEditTarget = target
                    m.presentInlineEditor(for: target)
                    recomputeHoverOverlay()
                    return
                }
            }
            return
        }

        // Reading mode: link click first
        if let (url, destPageIndex) = findLinkAnnotation(atWindowPoint: event.locationInWindow, preferView: view) {
            clearSelection()
            if let url {
                NSWorkspace.shared.open(url)
            } else if let destPageIndex {
                scrollToPage(destPageIndex + 1)
            }
            return
        }

        // Begin text selection drag on this PDF page
        guard let page = view.page else { return }
        dragStartContentPt = view.convert(event.locationInWindow, from: nil)
        dragStartPDFPage = page
        dragStartSide = view.side
        clearSelection()
    }

    func handleMouseDraggedInPage(_ view: VectorPageNSView, event: NSEvent) {
        guard model?.isEditMode == false, let startV = dragStartContentPt, let page = view.page, view.side == dragStartSide else { return }
        let curV = view.convert(event.locationInWindow, from: nil)
        let p0 = view.pdfKitPagePoint(fromViewPoint: startV)
        let p1 = view.pdfKitPagePoint(fromViewPoint: curV)
        guard let sel = page.selection(from: p0, to: p1) else { return }
        updateSelectionRects(for: sel, onPage: page, pageIndex: view.pageIndex, side: view.side)
        activeSelectionString = sel.string ?? ""
    }

    func handleMouseUpInPage(_ view: VectorPageNSView, event: NSEvent) {
        guard model?.isEditMode == false, let startV = dragStartContentPt else { return }
        defer { dragStartContentPt = nil; dragStartPDFPage = nil }
        let endV = view.convert(event.locationInWindow, from: nil)
        if abs(endV.x - startV.x) < 3 && abs(endV.y - startV.y) < 3 {
            clearSelection()
            return
        }
        guard let sel = view.page?.selection(from: view.pdfKitPagePoint(fromViewPoint: startV), to: view.pdfKitPagePoint(fromViewPoint: endV)) else { return }
        activeSelectionString = sel.string ?? ""
        if activeSelectionString.isEmpty {
            copyButton.isHidden = true
        } else {
            dragStartSide = view.side
            positionCopyButton()
            copyButton.isHidden = false
        }
    }

    private func updateSelectionRects(for sel: PDFSelection, onPage page: PDFPage, pageIndex: Int, side: Int) {
        let pyRects = sel.selectionsByLine().map { $0.bounds(for: page) }
        for (idx, v) in leftViews where idx == pageIndex && side == 0 { v.selectionPageRects = pyRects }
        for (idx, v) in rightViews where idx == pageIndex && side == 1 { v.selectionPageRects = pyRects }
    }

    private func clearSelection() {
        activeSelectionString = ""
        for (_, v) in leftViews { v.selectionPageRects = [] }
        for (_, v) in rightViews { v.selectionPageRects = [] }
        copyButton.isHidden = true
    }

    private func positionCopyButton() {
        let side = dragStartSide
        let views = side == 0 ? leftViews : rightViews
        var unionRect: CGRect?
        for (_, v) in views where !v.selectionPageRects.isEmpty {
            for pr in v.selectionPageRects {
                if let vr = v.viewRect(fromPDFKitPageRect: pr) {
                    let orc = overlay.convert(vr, from: v)
                    unionRect = unionRect.map { $0.union(orc) } ?? orc
                }
            }
        }
        let size = NSSize(width: 104, height: 24)
        let originStage = convert(CGPoint(x: (unionRect?.minX ?? 200) + 8, y: (unionRect?.minY ?? 200) - 32), from: contentView)
        let x = min(max(8, originStage.x), max(8, bounds.width - size.width - 12))
        let y = min(max(8, originStage.y), max(8, bounds.height - size.height - 12))
        copyButton.frame = CGRect(x: x, y: y, width: size.width, height: size.height)
        addSubview(copyButton, positioned: .above, relativeTo: nil)
    }

    @objc private func copySelectionClicked() {
        copyActiveSelection()
    }

    private func copyActiveSelection() {
        guard !activeSelectionString.isEmpty else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(activeSelectionString, forType: .string)
        model?.showStatus("已复制选中原文（\(activeSelectionString.count) 字符）")
        clearSelection()
    }

    override func keyDown(with event: NSEvent) {
        if event.modifierFlags.intersection(.deviceIndependentFlagsMask).contains(.command),
           event.charactersIgnoringModifiers?.lowercased() == "c", !activeSelectionString.isEmpty {
            copyActiveSelection()
            return
        }
        if event.keyCode == 53 {
            clearHover()
            if model?.editingTarget != nil { dismissInlineEditor(); return }
            clearSelection()
        }
        if [126, 125, 116, 121].contains(event.keyCode) {
            scrollView.keyDown(with: event)
            return
        }
        super.keyDown(with: event)
    }

    private func findLinkAnnotation(atWindowPoint windowPt: NSPoint, preferView: VectorPageNSView? = nil) -> (URL?, Int?)? {
        guard model?.isEditMode == false else { return nil }
        var views: [VectorPageNSView] = []
        if let pv = preferView {
            views = [pv]
        } else {
            views = Array(leftViews.values) + Array(rightViews.values)
        }
        for v in views where v.isHidden == false {
            guard let page = v.page else { continue }
            let local = v.convert(windowPt, from: nil)
            guard local.x >= 0, local.x <= v.bounds.width, local.y >= 0, local.y <= v.bounds.height else { continue }
            let pdfPt = v.pdfKitPagePoint(fromViewPoint: local)
            for a in page.annotations {
                if a.bounds.insetBy(dx: -1, dy: -1).contains(pdfPt) {
                    if let act = a.action as? PDFActionURL, let u = act.url {
                        return (u, nil)
                    }
                    if let dest = (a.action as? PDFActionGoTo)?.destination, let dp = dest.page, let doc = page.document {
                        return (nil, doc.index(for: dp))
                    }
                }
            }
        }
        return nil
    }

    // MARK: - Inline editor highlight sync (card rendered in SwiftUI inside main window)

    func dismissInlineEditor() {
        lockedEditTarget = nil
        model?.editingTarget = nil
        recomputeHoverOverlay()
    }

    // MARK: - Test hooks

    func debugContentRowCount() -> Int { currentRows.count }
    func debugMountedLeftCount() -> Int { leftViews.count }
    func debugLeftViewFrame(_ pageIndex: Int) -> CGRect? { leftViews[pageIndex]?.frame }
    func debugRightViewFrame(_ pageIndex: Int) -> CGRect? { rightViews[pageIndex]?.frame }
    func debugWindowPointForContentPoint(_ p: CGPoint) -> NSPoint { convert(p, from: contentView) }
    func debugContentPointForWindowPoint(_ p: NSPoint) -> CGPoint { contentView.convert(p, from: nil) }
    func debugContentPointForStagePoint(_ p: CGPoint) -> CGPoint { contentView.convert(p, from: self) }
    func debugStagePointForContentPoint(_ p: CGPoint) -> CGPoint { convert(p, from: contentView) }
    func debugOverlayConvertTest(_ r: CGRect) -> CGRect { overlay.convert(r, from: contentView) }
    func debugOverlayRects() -> (primary: Int, linked: Int) { (overlay.primaryRects.count, overlay.linkedRects.count) }
    func debugTooltipVisible() -> Bool { !tooltip.isHidden }
    func debugScrollOrigin() -> CGPoint { scrollView.contentView.bounds.origin }
    func debugScrollLimits() -> (maxX: CGFloat, maxY: CGFloat) {
        let clip = scrollView.contentView
        let doc = scrollView.documentView
        return (max(0, (doc?.frame.width ?? 0) - clip.bounds.width), max(0, (doc?.frame.height ?? 0) - clip.bounds.height))
    }

    func debugHoverAtContentPoint(_ ptContent: CGPoint) {
        let ptInStage = contentView.convert(ptContent, to: self)
        let windowPt = convert(ptInStage, to: nil)
        lastMouseWindowPoint = windowPt
        updateHover(atWindowPoint: windowPt)
    }

    @discardableResult
    func debugPerformZoomAtContentAnchor(_ newZoom: CGFloat, contentAnchor: CGPoint) -> CGPoint? {
        let desiredStage = convert(contentAnchor, from: contentView)
        zoomFactor = CoordinateMath.clampedZoom(newZoom)
        let mapped = performRelayout(anchorContentOld: contentAnchor, anchorInStageBefore: desiredStage)
        syncModelZoom()
        return mapped
    }

    func teardown() {
        if let obs = positionObserver {
            NotificationCenter.default.removeObserver(obs)
            positionObserver = nil
        }
        for (_, v) in leftViews { v.removeFromSuperview() }
        for (_, v) in rightViews { v.removeFromSuperview() }
        leftViews.removeAll()
        rightViews.removeAll()
    }
}
