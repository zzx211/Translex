import Foundation
import CoreGraphics

enum CoordinateMath {
    /// Convert a PyMuPDF top-left rectangle [x0, y0, x1, y1] to PDFKit page space (bottom-left origin).
    static func pdfKitRect(fromPyMuPDF r: [CGFloat], pageHeight: CGFloat, pageOrigin: CGPoint = .zero) -> CGRect? {
        guard r.count >= 4 else { return nil }
        let x0 = min(r[0], r[2]), x1 = max(r[0], r[2])
        let y0 = min(r[1], r[3]), y1 = max(r[1], r[3])
        guard x1 - x0 > 0, y1 - y0 > 0 else { return nil }
        return CGRect(
            x: pageOrigin.x + x0,
            y: pageOrigin.y + pageHeight - y1,
            width: x1 - x0,
            height: y1 - y0
        )
    }

    /// Convert a PDFKit page-space point (bottom-left origin) back to PyMuPDF top-left coordinates.
    static func pyMuPDFPoint(fromPDFKit p: CGPoint, pageHeight: CGFloat, pageOrigin: CGPoint = .zero) -> CGPoint {
        CGPoint(x: p.x - pageOrigin.x, y: pageHeight - (p.y - pageOrigin.y))
    }

    static func rectContains(_ r: [CGFloat], point: CGPoint, padding: CGFloat = 1.5) -> Bool {
        guard r.count >= 4 else { return false }
        let x0 = min(r[0], r[2]) - padding, x1 = max(r[0], r[2]) + padding
        let y0 = min(r[1], r[3]) - padding, y1 = max(r[1], r[3]) + padding
        return point.x >= x0 && point.x <= x1 && point.y >= y0 && point.y <= y1
    }

    static func rectArea(_ r: [CGFloat]) -> CGFloat {
        guard r.count >= 4 else { return .greatestFiniteMagnitude }
        return abs(r[2] - r[0]) * abs(r[3] - r[1])
    }

    /// Given candidate boxes (id, rects), return the id of the smallest-area rect containing the point.
    static func tightestMatch(in candidates: [(id: String, rects: [[CGFloat]])], point: CGPoint) -> String? {
        var best: String? = nil
        var bestArea = CGFloat.greatestFiniteMagnitude
        for c in candidates {
            for r in c.rects where rectContains(r, point: point) {
                let area = rectArea(r)
                if area < bestArea {
                    bestArea = area
                    best = c.id
                }
            }
        }
        return best
    }

    /// Normalized page zoom bounds (zoom 1.0 = fit width of two pages side-by-side).
    static let minZoom: CGFloat = 0.25
    static let maxZoom: CGFloat = 5.0

    static func clampedZoom(_ z: CGFloat) -> CGFloat {
        min(max(z, minZoom), maxZoom)
    }

    static func zoomedScale(_ baseScale: CGFloat, zoom: CGFloat) -> CGFloat {
        baseScale * clampedZoom(zoom)
    }

    /// Compute page-row geometry inside the single outer content view.
    /// `pageAspects` is height/width ratio for each page row.
    struct LayoutRow {
        let index: Int
        let frame: CGRect          // Row bounds in contentView coordinates (isFlipped = true)
        let leftFrame: CGRect      // Left PDF view frame inside contentView
        let rightFrame: CGRect     // Right PDF view frame inside contentView
    }

    static func computeRows(
        leftAspects: [CGFloat],
        rightAspects: [CGFloat],
        colWidth: CGFloat,
        colGap: CGFloat,
        rowGap: CGFloat,
        outerPadding: CGFloat,
        topPadding: CGFloat,
        viewportWidth: CGFloat
    ) -> [LayoutRow] {
        let contentPairW = colWidth * 2 + colGap
        let minContentW = contentPairW + outerPadding * 2
        let contentViewW = max(minContentW, viewportWidth)
        let originX = (contentViewW - contentPairW) / 2
        var y = topPadding
        var rows: [LayoutRow] = []
        for i in leftAspects.indices {
            let la = (leftAspects[i].isFinite && leftAspects[i] > 0.05) ? leftAspects[i] : 1.294
            let raRaw = i < rightAspects.count ? rightAspects[i] : la
            let ra = (raRaw.isFinite && raRaw > 0.05) ? raRaw : la
            let leftH = colWidth * la
            let rightH = colWidth * ra
            let rowH = max(leftH, rightH)
            let leftF = CGRect(x: originX, y: y, width: colWidth, height: leftH)
            let rightF = CGRect(x: originX + colWidth + colGap, y: y, width: colWidth, height: rightH)
            rows.append(LayoutRow(index: i, frame: CGRect(x: originX, y: y, width: contentPairW, height: rowH), leftFrame: leftF, rightFrame: rightF))
            y += rowH + rowGap
        }
        return rows
    }

    static func totalContentHeight(rows: [LayoutRow], bottomPadding: CGFloat, topPadding: CGFloat) -> CGFloat {
        (rows.last.map { $0.frame.maxY } ?? topPadding) + bottomPadding
    }

    /// Exact cursor-anchored zoom: maps an anchor point given in old contentView coordinates to its
    /// position in new contentView coordinates by interpolating within the containing row.
    static func mappedAnchorPoint(
        anchorInOld: CGPoint,
        oldRows: [LayoutRow],
        newRows: [LayoutRow]
    ) -> CGPoint {
        guard !oldRows.isEmpty, oldRows.count == newRows.count else { return anchorInOld }
        // Find containing row (or nearest row above if in a gap).
        var rowIdx = 0
        for r in oldRows {
            if anchorInOld.y <= r.frame.maxY {
                rowIdx = r.index
                break
            }
            rowIdx = r.index
        }
        rowIdx = max(0, min(rowIdx, oldRows.count - 1))
        let oldR = oldRows[rowIdx]
        let newR = newRows[rowIdx]
        let fx = (anchorInOld.x - oldR.frame.minX) / max(1, oldR.frame.width)
        let fy = (anchorInOld.y - oldR.frame.minY) / max(1, oldR.frame.height)
        return CGPoint(x: newR.frame.minX + fx * newR.frame.width, y: newR.frame.minY + fy * newR.frame.height)
    }

    /// Given the anchor's position in clipView coordinates after relayout and where it should stay
    /// in clipView coordinates (its pre-zoom viewport position), return the new clipView bounds origin.
    static func newClipBoundsOrigin(
        currentOrigin: CGPoint,
        anchorAfterInClip: CGPoint,
        desiredInClip: CGPoint
    ) -> CGPoint {
        CGPoint(
            x: currentOrigin.x + (anchorAfterInClip.x - desiredInClip.x),
            y: currentOrigin.y + (anchorAfterInClip.y - desiredInClip.y)
        )
    }
}
