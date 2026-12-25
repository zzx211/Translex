import Foundation
import CoreGraphics

@main
struct CoreLogicTests {
    static var passed = 0
    static var failures: [String] = []

    static func expect(_ condition: Bool, _ message: String) {
        if condition {
            passed += 1
        } else {
            failures.append(message)
            print("FAIL: \(message)")
        }
    }

    static func approx(_ a: CGFloat, _ b: CGFloat, tolerance: CGFloat = 0.001) -> Bool {
        abs(a - b) <= tolerance
    }

    static func main() {
        testTabs()
        testCoordinates()
        testJSONDecoding()
        print("CoreLogicTests: \(passed) assertions passed, \(failures.count) failed")
        if !failures.isEmpty {
            exit(1)
        }
    }

    static func testTabs() {
        var t = TabCollection()
        expect(t.tabs.count == 1 && t.selectedID == TabCollection.homeID, "initial home tab selected")
        t.closeTab(id: TabCollection.homeID)
        expect(t.tabs.count == 1, "home tab cannot be closed")

        let a = t.openDocument(docId: "a", title: "A2S-v3")
        let b = t.openDocument(docId: "b", title: "A2S-v2")
        let c = t.openDocument(docId: "c", title: "1-s2.0-S095070512500")
        let d = t.openDocument(docId: "d", title: "A_Visual_Representation")
        expect(t.documentTabs.count == 4 && t.selectedID == d, "4 docs open, newest active")
        expect(a != b && b != c && c != d, "distinct tab ids")

        let aAgain = t.openDocument(docId: "a", title: "A2S-v3-updated")
        expect(aAgain == a && t.documentTabs.count == 4 && t.selectedID == a, "reopening same doc reuses existing tab and selects it")
        expect(t.tabs.first(where: { $0.id == a })?.title == "A2S-v3-updated", "title refreshed on reopen")

        // Pin B -> moves ahead of unpinned A,C,D, after home
        t.togglePin(id: b)
        expect(t.tabs.map { $0.id } == [TabCollection.homeID, b, a, c, d], "pinned tab moves right after home")
        expect(t.tabs[1].isPinned, "pin flag set")

        // Pin C too -> pinned order B, C
        t.togglePin(id: c)
        expect(t.tabs.map { $0.id } == [TabCollection.homeID, b, c, a, d], "second pinned tab appended to pinned group stably")

        // Close active B -> selection moves to valid remaining neighbor
        t.select(b)
        t.closeTab(id: b)
        expect(!t.tabs.contains(where: { $0.id == b }) && t.selectedID != b && t.tabs.contains(where: { $0.id == t.selectedID }), "closing active pinned tab selects valid neighbor")

        // Close other unpinned keeping C (C pinned stays, A and D unpinned close)
        t.select(c)
        t.closeOtherTabs(keeping: c)
        expect(t.tabs.contains(where: { $0.id == c }) && !t.tabs.contains(where: { $0.id == a }) && !t.tabs.contains(where: { $0.id == d }) && t.tabs.contains(where: { $0.id == TabCollection.homeID }), "close others keeps home + pinned + target")

        // Close right of home closes unpinned right tabs but keeps pinned
        let e = t.openDocument(docId: "e", title: "E")
        _ = e
        t.closeTabsToRight(of: TabCollection.homeID)
        // e is unpinned after pinned C; C pinned remains
        expect(t.tabs.contains(where: { $0.id == c }) && !t.tabs.contains(where: { $0.id == e }), "close right preserves pinned tabs")

        t.closeAllDocuments()
        expect(t.tabs.count == 1 && t.selectedID == TabCollection.homeID, "close all docs leaves only home selected")
    }

    static func testCoordinates() {
        let pageH: CGFloat = 800
        let origin = CGPoint(x: 0, y: 0)
        let py: [CGFloat] = [50, 100, 200, 120]
        guard let pdfR = CoordinateMath.pdfKitRect(fromPyMuPDF: py, pageHeight: pageH, pageOrigin: origin) else {
            expect(false, "pdfKitRect non-nil")
            return
        }
        expect(approx(pdfR.origin.y, 680) && approx(pdfR.size.height, 20) && approx(pdfR.origin.x, 50), "PyMuPDF top-left maps to PDFKit bottom-left correctly")
        let centerPDF = CGPoint(x: pdfR.midX, y: pdfR.midY)
        let back = CoordinateMath.pyMuPDFPoint(fromPDFKit: centerPDF, pageHeight: pageH, pageOrigin: origin)
        expect(approx(back.x, 125) && approx(back.y, 110), "round-trip PDFKit -> PyMuPDF point exact")

        // Offset page origin support
        let originOffset = CGPoint(x: 10, y: 20)
        let pdfR2 = CoordinateMath.pdfKitRect(fromPyMuPDF: py, pageHeight: pageH, pageOrigin: originOffset)!
        expect(approx(pdfR2.origin.x, 60) && approx(pdfR2.origin.y, 700), "page origin offset respected")

        // Tightest match: small label rect inside big paragraph rect
        let hit = CoordinateMath.tightestMatch(in: [
            ("big", [[40, 90, 300, 200]]),
            ("small", [[45, 95, 70, 108]]),
        ], point: CGPoint(x: 55, y: 100))
        expect(hit == "small", "tightest rect match picks label over enclosing paragraph")

        // Rows & anchor mapping at zoom 1 -> 2.5 with centering
        let oldRows = CoordinateMath.computeRows(
            leftAspects: Array(repeating: 1.29, count: 10),
            rightAspects: Array(repeating: 1.29, count: 10),
            colWidth: 500, colGap: 20, rowGap: 22, outerPadding: 26, topPadding: 20, viewportWidth: 900
        )
        let newRows = CoordinateMath.computeRows(
            leftAspects: Array(repeating: 1.29, count: 10),
            rightAspects: Array(repeating: 1.29, count: 10),
            colWidth: 1250, colGap: 20, rowGap: 22, outerPadding: 26, topPadding: 20, viewportWidth: 900
        )
        // Choose anchor inside row 2 left column at fraction (0.37, 0.44)
        let r2 = oldRows[2].frame
        let anchorOld = CGPoint(x: r2.minX + r2.width * 0.37, y: r2.minY + r2.height * 0.44)
        let anchorNew = CoordinateMath.mappedAnchorPoint(anchorInOld: anchorOld, oldRows: oldRows, newRows: newRows)
        let expectedNew = newRows[2].frame
        expect(approx(anchorNew.x, expectedNew.minX + expectedNew.width * 0.37) && approx(anchorNew.y, expectedNew.minY + expectedNew.height * 0.44),
               "anchor maps proportionally inside exact row & side at higher zoom")

        // Verify newClipBoundsOrigin math puts anchor at desired viewport offset
        let currentOrigin = CGPoint(x: 80, y: 400)
        let desiredInClip = CGPoint(x: 310, y: 260)
        let newOrigin = CoordinateMath.newClipBoundsOrigin(currentOrigin: currentOrigin, anchorAfterInClip: CGPoint(x: 400, y: 650), desiredInClip: desiredInClip)
        expect(approx(newOrigin.x - currentOrigin.x, 90) && approx(newOrigin.y - currentOrigin.y, 390), "scroll origin delta formula exact")

        expect(CoordinateMath.clampedZoom(0.01) == CoordinateMath.minZoom && CoordinateMath.clampedZoom(100) == CoordinateMath.maxZoom, "zoom clamped to bounds")
    }

    static func testJSONDecoding() {
        let json = """
        {
          "page_number": 2,
          "page_count": 15,
          "page": {"width": 612, "height": 792},
          "items": [{
            "id": "grp_abc-def",
            "sentence_ids": ["s1_abc", "s2_def"],
            "page_number": 2,
            "source_text": "Original sentence.",
            "translation": "中文翻译句子。",
            "is_group": true,
            "is_split": false,
            "is_manually_edited": false,
            "translation_status": "completed",
            "revision": 3,
            "kind": "paragraph",
            "bbox": [50, 100, 300, 140]
          }],
          "sentence_bboxes": {"s1_abc": [[50, 100, 200, 112]], "s2_def": [[50, 115, 220, 128]]},
          "translated_boxes": {"grp_abc-def": [[52, 100, 190, 113]]},
          "figure_labels": [{
            "label_id": "lbl_1", "bbox": [300, 400, 380, 420],
            "source_text": "Encoder", "translation": "编码器"
          }],
          "layout_flags": {"ocr_running": false, "ocr_done": true, "ocr_needed": false}
        }
        """.data(using: .utf8)!

        do {
            let meta = try JSONDecoder().decode(PageMeta.self, from: json)
            expect(meta.pageNumber == 2 && meta.pageCount == 15, "PageMeta numbers decoded")
            expect(meta.items.count == 1 && meta.items[0].isCustomGroup, "SentenceGroup decoded with snake_case keys")
            expect(meta.translatedBoxes["grp_abc-def"] != nil, "translated_boxes dictionary key NOT mutated by snake case converter")
            expect(meta.sentenceBboxes["s1_abc"]?.count == 1, "sentence_bboxes keys preserved")
            expect(meta.figureLabels.first?.id == "fl:lbl_1", "figure label id prefixed fl:")
            expect(meta.pageWidth == 612 && meta.pageHeight == 792, "page width/height extracted from page block")

            let docJSON = """
            {"id":"d1","title":"Attention Is All You Need","original_filename":"1706.03762v7.pdf","page_count":15,"completed_pages":15,"status":"failed","parse_status":"ready","total_sentences":100,"translated_sentences":95,"sentence_coverage":95.0,"progress":100.0}
            """.data(using: .utf8)!
            let doc = try JSONDecoder().decode(DocumentItem.self, from: docJSON)
            expect(doc.displayTitle == "Attention Is All You Need" && doc.statusText == "已完成" && !doc.needsReview, "coverage >=90% normalizes to calm 已完成")
        } catch {
            expect(false, "JSON decode threw: \(error)")
        }
    }
}
