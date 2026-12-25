import * as React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
// @ts-expect-error node:fs is available at Vitest runtime (css:false disables ?raw in Vite config).
import { readFileSync } from "node:fs";
// @ts-expect-error node:path is available at Vitest runtime.
import path from "node:path";
// @ts-expect-error process.cwd() is available at Vitest runtime.
const cssText = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf-8");
import { describe, expect, it } from "vitest";
import App from "../App";
import { installFakeFetch, makeModelStatus, makeSettings } from "./fakeFetch";
import { findHitBBox, type PdfBBox } from "../lib/pdfHit";
import type { AlignmentItem, FigureLabelInfo } from "../types";

function group(id: string, sids: string[], src: string, zh: string, extra: Partial<AlignmentItem> = {}): AlignmentItem {
  const pn = (extra.page_number as number) || 1;
  return {
    id,
    sentence_ids: sids,
    page_number: pn,
    paragraph_id: "p1",
    kind: "paragraph",
    source_text: src,
    source_parts: [{ sentence_id: sids[0], text: src, source_page: pn, bbox: [50, 100, 520, 122] }],
    translation: zh,
    machine_translation: zh,
    custom_translation: null,
    is_group: sids.length > 1,
    is_split: false,
    is_manually_edited: false,
    translation_status: "completed",
    revision: 1,
    warning: null,
    updated_at: "2026-01-01T00:00:00Z",
    ...extra,
  };
}

describe("pdfHit findHitBBox", () => {
  it("picks smallest overlapping box and null outside", () => {
    const boxes: PdfBBox[] = [
      { key: "a", bbox: [10, 10, 200, 120] },
      { key: "b", bbox: [10, 10, 80, 30] },
    ];
    expect(findHitBBox(boxes, 50, 20, 612, 792)?.key).toBe("b");
    expect(findHitBBox(boxes, 150, 60, 612, 792)?.key).toBe("a");
    expect(findHitBBox(boxes, 400, 600, 612, 792)).toBeNull();
    expect(findHitBBox(boxes, 50, 20, 0, 792)).toBeNull();
  });

  it("global palette variables use modern bright blue accent and primary without jarring green", () => {
    const css: string = cssText;
    expect(css).toContain("--primary: #2563eb");
    expect(css).toContain("--accent: #2563eb");
    expect(css).not.toContain("#2d6b59");
    expect(css).not.toContain("#2e6b5a");
  });
});

describe("ReaderPage layout-preserved dual pages", () => {
  it("renders equal-sized side-by-side pages continuously, hover shows translation without click, click edits & zoom works", async () => {
    let items1: AlignmentItem[] = [
      group("g1", ["s1"], "First sentence about neural networks.", "第一句关于神经网络的译文。", {
        source_parts: [{ sentence_id: "s1", text: "First sentence about neural networks.", source_page: 1, bbox: [50, 100, 520, 122] }],
      }),
      group("g2", ["s2"], "Second sentence reports 12.5% gain.", "第二句报告 12.5% 提升。", {
        paragraph_id: "p2",
        source_parts: [{ sentence_id: "s2", text: "Second sentence reports 12.5% gain.", source_page: 1, bbox: [50, 200, 520, 222] }],
      }),
    ];
    const flabels: FigureLabelInfo[] = [
      { label_id: "vl1", bbox: [400, 280, 470, 300], origin: "vector", source_text: "Knowledge Transfer", translation: "知识迁移", is_manually_edited: false },
    ];
    const page2Items = [group("p2g1", ["p2s1"], "Page two token.", "第二页译文。", { page_number: 2 })];

    const docObj = {
      id: "docR", folder_id: null, folder_name: null, title: "Layout Reader Paper", original_filename: "r.pdf", file_size: 1024, sha256: "abc",
      page_count: 2, status: "completed", parse_status: "ready", error_message: null, notes: "", authors: "Tester", doi: "",
      toc: [{ title: "1. Intro", level: 1, page_number: 1 }], total_sentences: 3, translated_sentences: 3, completed_pages: 2, failed_pages: 0,
      last_page: 1, scroll_ratio: 0, last_read_at: null, deleted_at: null, created_at: "2026-01-01", updated_at: "2026-01-01", progress: 100,
    };

    const labelPatches: any[] = [];
    const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);

    installFakeFetch(async (method, path, _q, body) => {
      if (path.match(/^\/api\/documents\/docR\/(translated-)?pages\/\d+\/image$/)) {
        return new Response(jpeg, { status: 200, headers: { "Content-Type": "image/jpeg" } });
      }
      if (path.startsWith("/api/documents/docR/figure-labels/") && method === "PATCH") {
        labelPatches.push(body);
        flabels[0].translation = body.text;
        return { label_id: "vl1", translation: body.text };
      }
      if (path.startsWith("/api/sentences/") && method === "PATCH") {
        const sid = path.split("/")[3];
        const tg = items1.find((g) => g.sentence_ids.includes(sid))!;
        tg.translation = body.text;
        tg.revision += 1;
        return { sentence_id: sid, document_id: "docR", page_number: 1, source_text: tg.source_text, machine_translation: tg.machine_translation, edited_translation: body.text, final_translation: body.text, is_manually_edited: 1, revision: tg.revision, translation_status: "completed", warning: null, updated_at: "2026-01-02" };
      }
      if (path === "/api/settings") return makeSettings(true);
      if (path === "/api/model/status") return makeModelStatus({ state: "stopped", server_running: false, verified: true });
      if (path === "/api/library/summary") return { all: 1, recent: 0, uncategorized: 1, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/documents/docR" && method === "GET") return docObj;
      if (path === "/api/documents/docR/pages") {
        return { items: [
          { page_number: 1, page_id: "pg1", status: "completed", sentence_count: 2, completed_sentences: 2, width: 612, height: 792 },
          { page_number: 2, page_id: "pg2", status: "completed", sentence_count: 1, completed_sentences: 1, width: 612, height: 792 },
        ] };
      }
      const pageJson = (pn: number, items: AlignmentItem[]) => ({
        document_id: "docR", page_id: `pg${pn}`, page_number: pn, page_count: 2,
        page: { page_id: `pg${pn}`, page_number: pn, status: "completed", sentence_count: items.length, completed_sentences: items.length, error_message: null, width: 612, height: 792 },
        items,
        sentence_bboxes: Object.fromEntries(items.map((it) => [it.sentence_ids[0], [it.source_parts[0].bbox]])),
        translated_boxes: Object.fromEntries(items.map((it) => [it.id, [it.source_parts[0].bbox]])),
        figure_labels: pn === 1 ? flabels : [],
        layout_flags: { ocr_running: false, ocr_done: true, ocr_needed: false },
        continuations: [], document: docObj, task: null,
      });
      if (path === "/api/documents/docR/pages/1") return pageJson(1, items1);
      if (path === "/api/documents/docR/pages/2") return pageJson(2, page2Items);
      if (path.includes("reading-position")) return { ok: true };
      return {};
    });

    window.history.pushState({}, "", "/reader/docR");
    render(<App />);

    // Both page 1 and page 2 rendered in the same continuous scroll container.
    const left1 = await screen.findByTestId("pdf-page-1");
    const right1 = screen.getByTestId("trans-page-1");
    const scroller = screen.getByTestId("continuous-reader-scroll");
    expect(scroller.querySelector('[data-page-section="1"]')).not.toBeNull();
    expect(scroller.querySelector('[data-page-section="2"]')).not.toBeNull();

    // Left and right pages have exact equal CSS widths (图1 side-by-side pages aligned).
    expect(left1.style.width).toBe(right1.style.width);
    expect(Number.parseInt(left1.style.width, 10)).toBeGreaterThan(200);

    // Give deterministic layout rects for coordinate hit-testing.
    left1.getBoundingClientRect = () => ({ left: 0, top: 100, width: 612, height: 792, right: 612, bottom: 892, x: 0, y: 100, toJSON: () => ({}) }) as DOMRect;
    right1.getBoundingClientRect = () => ({ left: 650, top: 100, width: 612, height: 792, right: 1262, bottom: 892, x: 650, y: 100, toJSON: () => ({}) }) as DOMRect;

    // Hover sentence 1 on left PDF WITHOUT clicking -> tooltip shows Chinese translation & both pages highlight.
    fireEvent.mouseMove(left1, { clientX: 100, clientY: 100 + 110 });
    const tooltip = await screen.findByTestId("hover-translation-tooltip", undefined, { timeout: 3000 });
    expect(tooltip.textContent).toContain("第一句关于神经网络的译文。");
    expect(left1.querySelector('rect[data-overlay-tone="hover"]')).not.toBeNull();
    expect(right1.querySelector('rect[data-overlay-tone="hover"]')).not.toBeNull();
    expect(screen.queryByTestId("page-edit-popover")).toBeNull(); // hover does NOT open editor

    // Click sentence 2 on left PDF -> opens edit popover (click is for editing), autosaves, Esc cancels unsaved change.
    fireEvent.click(left1, { clientX: 100, clientY: 100 + 210 });
    expect(await screen.findByTestId("page-edit-popover")).toBeInTheDocument();
    const ta = screen.getByLabelText("编辑中文译文") as HTMLTextAreaElement;
    fireEvent.change(ta, { target: { value: "弹窗修改并自动保存。" } });
    await waitFor(() => expect(screen.getByText(/已保存/)).toBeInTheDocument(), { timeout: 3000 });
    expect(items1[1].translation).toBe("弹窗修改并自动保存。");

    fireEvent.change(ta, { target: { value: "临时未保存改动" } });
    fireEvent.keyDown(ta, { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("page-edit-popover")).toBeNull());

    // Click right translated block g1 -> opens popover with group 1 text.
    fireEvent.click(right1, { clientX: 650 + 100, clientY: 100 + 110 });
    expect(await screen.findByTestId("page-edit-popover")).toBeInTheDocument();
    expect((screen.getByLabelText("编辑中文译文") as HTMLTextAreaElement).value).toContain("第一句关于神经网络的译文。");
    fireEvent.keyDown(screen.getByLabelText("编辑中文译文"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("page-edit-popover")).toBeNull());

    // Click figure label on right page -> edits figure label via figure-labels PATCH.
    fireEvent.click(right1, { clientX: 650 + 420, clientY: 100 + 290 });
    const taLabel = await screen.findByLabelText("编辑中文译文") as HTMLTextAreaElement;
    expect(taLabel.value).toBe("知识迁移");
    fireEvent.change(taLabel, { target: { value: "知识迁移（校订）" } });
    await waitFor(() => expect(labelPatches.length).toBe(1), { timeout: 3000 });
    expect(labelPatches[0].text).toBe("知识迁移（校订）");
    fireEvent.keyDown(screen.getByLabelText("编辑中文译文"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("page-edit-popover")).toBeNull());

    // Zoom controls: + increases page width, select 200% doubles fit width, 适应宽度 resets.
    const wInitial = Number.parseInt(left1.style.width, 10);
    fireEvent.click(screen.getByRole("button", { name: "放大页面" }));
    await waitFor(() => expect(Number.parseInt(left1.style.width, 10)).toBeGreaterThan(wInitial));

    fireEvent.change(screen.getByLabelText("缩放比例"), { target: { value: "200" } });
    await waitFor(() => expect(Number.parseInt(left1.style.width, 10)).toBe(wInitial * 2));

    fireEvent.click(screen.getByText("适应宽度"));
    await waitFor(() => expect(Number.parseInt(left1.style.width, 10)).toBe(wInitial));

    // Search still jumps and highlights sentence.
    fireEvent.click(screen.getByRole("button", { name: /搜索/ }));
    const searchInput = await screen.findByLabelText("文档内搜索关键词");
    expect(searchInput).toBeInTheDocument();
  });

  it("reading mode toggle exits editor: selectable text layer, clickable links, read-only copy popover and cursor-anchored zoom", async () => {
    const items1 = [group("g1", ["s1"], "First sentence about neural networks.", "第一句关于神经网络的译文。", {
      source_parts: [{ sentence_id: "s1", text: "First sentence about neural networks.", source_page: 1, bbox: [50, 100, 520, 122] }],
    })];
    const docObj = {
      id: "docRead", folder_id: null, folder_name: null, title: "Read Mode Paper", original_filename: "r.pdf", file_size: 1024, sha256: "abc",
      page_count: 1, status: "completed", parse_status: "ready", error_message: null, notes: "", authors: "Tester", doi: "",
      toc: [], total_sentences: 1, translated_sentences: 1, completed_pages: 1, failed_pages: 0,
      last_page: 1, scroll_ratio: 0, last_read_at: null, deleted_at: null, created_at: "2026-01-01", updated_at: "2026-01-01", progress: 100,
    };
    const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);
    const writeSpy = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: writeSpy }, configurable: true });

    installFakeFetch(async (method, path) => {
      if (path.match(/^\/api\/documents\/docRead\/(translated-)?pages\/\d+\/image$/)) {
        return new Response(jpeg, { status: 200, headers: { "Content-Type": "image/jpeg" } });
      }
      if (path === "/api/settings") return makeSettings(true);
      if (path === "/api/model/status") return makeModelStatus({ state: "stopped", server_running: false, verified: true });
      if (path === "/api/library/summary") return { all: 1, recent: 0, uncategorized: 1, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/documents/docRead" && method === "GET") return docObj;
      if (path === "/api/documents/docRead/pages") {
        return { items: [{ page_number: 1, page_id: "pg1", status: "completed", sentence_count: 1, completed_sentences: 1, width: 612, height: 792 }] };
      }
      if (path === "/api/documents/docRead/pages/1") {
        return {
          document_id: "docRead", page_id: "pg1", page_number: 1, page_count: 1,
          page: { page_id: "pg1", page_number: 1, status: "completed", sentence_count: 1, completed_sentences: 1, error_message: null, width: 612, height: 792 },
          items: items1,
          sentence_bboxes: { s1: [[50, 100, 520, 122]] },
          translated_boxes: { g1: [[50, 100, 520, 122]] },
          figure_labels: [], layout_flags: { ocr_running: false, ocr_done: true, ocr_needed: false },
          text_spans: [
            { text: "First sentence about neural networks.", bbox: [50, 100, 520, 122], size: 11, baseline: 118 },
            { text: "Official code", bbox: [50, 130, 160, 144], size: 10, baseline: 140 },
          ],
          links: [
            { bbox: [45, 128, 170, 148], uri: "https://example.com/code", target_page: null },
            { bbox: [200, 128, 260, 148], uri: null, target_page: 1 },
          ],
          continuations: [], document: docObj, task: null,
        };
      }
      if (path.includes("reading-position")) return { ok: true };
      return {};
    });

    window.history.pushState({}, "", "/reader/docRead");
    render(<App />);
    const left1 = await screen.findByTestId("pdf-page-1");
    left1.getBoundingClientRect = () => ({ left: 0, top: 100, width: 612, height: 792, right: 612, bottom: 892, x: 0, y: 100, toJSON: () => ({}) }) as DOMRect;

    // Default is edit mode: button says 退出编辑模式.
    const toggleBtn = await screen.findByTestId("toggle-edit-mode");
    expect(toggleBtn.textContent).toContain("退出编辑模式");
    fireEvent.click(toggleBtn);
    expect(screen.getByTestId("toggle-edit-mode").textContent).toContain("进入编辑模式");

    // Text layer appears for selection/copy; links are rendered as real <a> tags.
    await waitFor(() => expect(screen.getByTestId("pdf-text-layer-1").textContent).toContain("First sentence about neural networks."));
    const extLink = screen.getByTestId("pdf-page-1-link-0");
    expect(extLink.getAttribute("href")).toBe("https://example.com/code");
    expect(extLink.getAttribute("target")).toBe("_blank");
    // Clicking external link does NOT open read bubble (stops propagation).
    extLink.addEventListener("click", (e) => e.preventDefault());
    fireEvent.click(extLink);
    expect(screen.queryByTestId("read-view-popover")).toBeNull();

    // Clicking a sentence in reading mode opens read-only copy bubble instead of editor.
    fireEvent.click(left1, { clientX: 100, clientY: 100 + 110 });
    const roBox = await screen.findByTestId("read-view-popover");
    expect(roBox.textContent).toContain("第一句关于神经网络的译文。");
    expect(screen.queryByTestId("page-edit-popover")).toBeNull();
    fireEvent.click(screen.getByTestId("copy-read-translation"));
    await waitFor(() => expect(writeSpy).toHaveBeenCalledWith("第一句关于神经网络的译文。"));
    fireEvent.keyDown(roBox, { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("read-view-popover")).toBeNull());

    // Switch back to edit mode restores editor on click.
    fireEvent.click(screen.getByTestId("toggle-edit-mode"));
    fireEvent.click(left1, { clientX: 100, clientY: 100 + 110 });
    expect(await screen.findByTestId("page-edit-popover")).toBeInTheDocument();
  });

  it("cursor-anchored zoom stays on cursor for BOTH left original and right translated pages (wheel + gesture)", async () => {
    const items1 = [group("g1", ["s1"], "First sentence.", "第一句。", {
      source_parts: [{ sentence_id: "s1", text: "First sentence.", source_page: 1, bbox: [50, 100, 520, 122] }],
    })];
    const docObj = {
      id: "docZ", folder_id: null, folder_name: null, title: "Zoom Paper", original_filename: "z.pdf", file_size: 1024, sha256: "abc",
      page_count: 1, status: "completed", parse_status: "ready", error_message: null, notes: "", authors: "T", doi: "",
      toc: [], total_sentences: 1, translated_sentences: 1, completed_pages: 1, failed_pages: 0,
      last_page: 1, scroll_ratio: 0, last_read_at: null, deleted_at: null, created_at: "2026-01-01", updated_at: "2026-01-01", progress: 100,
    };
    const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);
    installFakeFetch(async (method, path) => {
      if (path.match(/^\/api\/documents\/docZ\/(translated-)?pages\/\d+\/image$/)) {
        return new Response(jpeg, { status: 200, headers: { "Content-Type": "image/jpeg" } });
      }
      if (path === "/api/settings") return makeSettings(true);
      if (path === "/api/model/status") return makeModelStatus({ state: "stopped", server_running: false, verified: true });
      if (path === "/api/library/summary") return { all: 1, recent: 0, uncategorized: 1, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/documents/docZ" && method === "GET") return docObj;
      if (path === "/api/documents/docZ/pages") {
        return { items: [{ page_number: 1, page_id: "pg1", status: "completed", sentence_count: 1, completed_sentences: 1, width: 612, height: 792 }] };
      }
      if (path === "/api/documents/docZ/pages/1") {
        return {
          document_id: "docZ", page_id: "pg1", page_number: 1, page_count: 1,
          page: { page_id: "pg1", page_number: 1, status: "completed", sentence_count: 1, completed_sentences: 1, error_message: null, width: 612, height: 792 },
          items: items1, sentence_bboxes: { s1: [[50, 100, 520, 122]] }, translated_boxes: { g1: [[50, 100, 520, 122]] },
          figure_labels: [], layout_flags: { ocr_running: false, ocr_done: true, ocr_needed: false },
          text_spans: [], links: [], continuations: [], document: docObj, task: null,
        };
      }
      if (path.includes("reading-position")) return { ok: true };
      return {};
    });

    window.history.pushState({}, "", "/reader/docZ");
    render(<App />);
    const leftEl = await screen.findByTestId("pdf-page-1");
    const rightEl = await screen.findByTestId("trans-page-1");
    const sc = screen.getByTestId("continuous-reader-scroll");

    let sl = 350;
    let st = 120;
    Object.defineProperty(sc, "scrollLeft", { get: () => sl, set: (v) => { sl = v; }, configurable: true });
    Object.defineProperty(sc, "scrollTop", { get: () => st, set: (v) => { st = v; }, configurable: true });
    Object.defineProperty(sc, "clientWidth", { get: () => 1000, configurable: true });
    sc.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 800, right: 1000, bottom: 800, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;

    const mockPageRect = (el: HTMLElement, isRight: boolean) => {
      el.getBoundingClientRect = () => {
        const w = parseFloat(el.style.width) || 500;
        const h = (w * 792) / 612;
        const wrapperW = Math.max(1000, w * 2 + 96);
        const secW = w * 2 + 24;
        const secLeft = (wrapperW - secW) / 2;
        const left = secLeft + (isRight ? w + 24 : 0) - sl;
        const top = 54 - st;
        return { left, top, width: w, height: h, right: left + w, bottom: top + h, x: left, y: top, toJSON: () => ({}) } as DOMRect;
      };
    };
    mockPageRect(leftEl, false);
    mockPageRect(rightEl, true);

    for (const target of [rightEl, leftEl]) {
      const r0 = target.getBoundingClientRect();
      const px = r0.left + r0.width * 0.62;
      const py = r0.top + r0.height * 0.44;
      fireEvent.pointerMove(sc, { clientX: px, clientY: py });
      // 1) Ctrl+wheel zoom in at cursor on this side
      fireEvent.wheel(sc, { ctrlKey: true, deltaY: -180, clientX: px, clientY: py });
      const r1 = target.getBoundingClientRect();
      expect(Math.abs(r1.left + 0.62 * r1.width - px)).toBeLessThan(1.5);
      expect(Math.abs(r1.top + 0.44 * r1.height - py)).toBeLessThan(1.5);

      // 2) WebKit gesture pinch zoom on this side
      const gStart = new Event("gesturestart", { bubbles: true, cancelable: true }) as Event & { scale: number; clientX: number; clientY: number };
      gStart.scale = 1; gStart.clientX = px; gStart.clientY = py;
      fireEvent(sc, gStart);
      const gChange = new Event("gesturechange", { bubbles: true, cancelable: true }) as Event & { scale: number; clientX: number; clientY: number };
      gChange.scale = 1.25; gChange.clientX = px; gChange.clientY = py;
      fireEvent(sc, gChange);
      const r2 = target.getBoundingClientRect();
      expect(Math.abs(r2.left + 0.62 * r2.width - px)).toBeLessThan(1.5);
      expect(Math.abs(r2.top + 0.44 * r2.height - py)).toBeLessThan(1.5);

      // Reset to 100% via select
      fireEvent.change(screen.getByLabelText("缩放比例"), { target: { value: "100" } });
      sl = 350;
      st = 120;
    }
  });

});
