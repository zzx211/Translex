import * as React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import App from "../App";
import { installFakeFetch, makeModelStatus, makeSettings } from "./fakeFetch";
import type { AlignmentItem } from "../types";

describe("Data migration trash_old option UI", () => {
  it("lets user opt into moving old copy to Trash and shows trash result instead of old backup text", async () => {
    const migrateBodies: any[] = [];
    installFakeFetch(async (method, path, _q, body) => {
      if (path === "/api/settings" && method === "GET") return makeSettings(true);
      if (path === "/api/settings" && method === "PUT") return { settings: makeSettings(true).settings };
      if (path === "/api/model/status") return makeModelStatus({ state: "stopped", server_running: false, verified: true });
      if (path === "/api/library/summary") return { all: 0, recent: 0, uncategorized: 0, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/data/storage") {
        return {
          data_dir: "/tmp/OldATData", pdf_dir: "/tmp/OldATData/pdfs", backup_dir: "/tmp/OldATData/backups",
          size_bytes: { total: 1000, pdfs: 500, models: 0, backups: 200, database: 300 },
          disk: { total_bytes: 100000, free_bytes: 50000, used_percent: 50 },
          counts: { documents: 1, folders: 0, sentences: 10, edit_history: 0 },
          locked_by_env: false, maintenance_active: false, maintenance_reason: null, last_operation: null, health: { ok: true, errors: [] },
        };
      }
      if (path === "/api/data/backups" && method === "GET") return { items: [] };
      if (path === "/api/data/migrate" && method === "POST") {
        migrateBodies.push(body);
        return {
          migrated: true, previous_data_dir: "/tmp/OldATData", new_data_dir: body.target_dir,
          old_moved_to_trash: body.trash_old === true, old_location_preserved: body.trash_old !== true,
          trash_path: body.trash_old ? "/Users/test/.Trash/AcademicTranslator-OldATData" : null,
          message: body.trash_old ? "原位置副本已移入废纸篓" : "原位置保留",
        };
      }
      return {};
    });

    window.history.pushState({}, "", "/settings");
    render(<App />);

    fireEvent.click(await screen.findByRole("tab", { name: "数据与存储" }));
    const input = await screen.findByLabelText("新数据目录路径");
    fireEvent.change(input, { target: { value: "/tmp/NewATData" } });

    // Check trash_old checkbox (default unchecked).
    const checkbox = screen.getByLabelText(/把原位置副本移入 macOS 废纸篓/) as HTMLInputElement;
    expect(checkbox.checked).toBe(false);
    fireEvent.click(checkbox);
    expect(checkbox.checked).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /开始安全迁移/ }));
    // Confirm dialog appears with clear explanation.
    const confirmBtn = await screen.findByRole("button", { name: "开始复制与验证迁移" }, { timeout: 3000 });
    fireEvent.click(confirmBtn);

    await waitFor(() => expect(migrateBodies.length).toBe(1), { timeout: 3000 });
    expect(migrateBodies[0]).toEqual({ target_dir: "/tmp/NewATData", include_models: true, trash_old: true });
    const hits = await screen.findAllByText(/原位置副本已移入废纸篓/);
    expect(hits.length).toBeGreaterThan(0);
    expect(screen.queryByText(/旧副本仍保留在/)).toBeNull();
  });
});

function group(id: string, sids: string[], src: string, zh: string, extra: Partial<AlignmentItem> = {}): AlignmentItem {
  const pn = (extra.page_number as number) || 1;
  return {
    id, sentence_ids: sids, page_number: pn, paragraph_id: "p1", kind: "paragraph",
    source_text: src,
    source_parts: [{ sentence_id: sids[0], text: src, source_page: pn, bbox: [50, 100, 520, 122] }],
    translation: zh, machine_translation: zh, custom_translation: null, is_group: false, is_split: false,
    is_manually_edited: false, translation_status: "completed", revision: 1, warning: null,
    updated_at: "2026-01-01T00:00:00Z", ...extra,
  };
}

describe("Cross-page continuation hover linkage", () => {
  it("hovering continuation segment on right or left side without clicking shows translation tooltip and highlight", async () => {
    const docObj = {
      id: "docC", folder_id: null, folder_name: null, title: "Cross Page Paper", original_filename: "c.pdf", file_size: 1024, sha256: "abc",
      page_count: 2, status: "completed", parse_status: "ready", error_message: null, notes: "", authors: "Tester", doi: "",
      toc: [], total_sentences: 2, translated_sentences: 2, completed_pages: 2, failed_pages: 0,
      last_page: 1, scroll_ratio: 0, last_read_at: null, deleted_at: null, created_at: "2026-01-01", updated_at: "2026-01-01", progress: 100,
    };
    const items1 = [group("g1", ["s1"], "Start sentence on page one.", "第一页起始句译文。", {
      source_parts: [{ sentence_id: "s1", text: "Start sentence on page one.", source_page: 1, bbox: [50, 100, 520, 122] }],
    })];
    const items2 = [group("g2", ["s2"], "Own sentence on page two.", "第二页自身句译文。", {
      page_number: 2,
      source_parts: [{ sentence_id: "s2", text: "Own sentence on page two.", source_page: 2, bbox: [50, 200, 520, 222] }],
    })];
    const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);

    installFakeFetch(async (method, path) => {
      if (path.match(/^\/api\/documents\/docC\/(translated-)?pages\/\d+\/image$/)) {
        return new Response(jpeg, { status: 200, headers: { "Content-Type": "image/jpeg" } });
      }
      if (path === "/api/settings") return makeSettings(true);
      if (path === "/api/model/status") return makeModelStatus({ state: "stopped", server_running: false, verified: true });
      if (path === "/api/library/summary") return { all: 1, recent: 0, uncategorized: 1, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/documents/docC" && method === "GET") return docObj;
      if (path === "/api/documents/docC/pages") {
        return { items: [
          { page_number: 1, page_id: "pg1", status: "completed", sentence_count: 1, completed_sentences: 1, width: 612, height: 792 },
          { page_number: 2, page_id: "pg2", status: "completed", sentence_count: 1, completed_sentences: 1, width: 612, height: 792 },
        ] };
      }
      if (path === "/api/documents/docC/pages/1") {
        return {
          document_id: "docC", page_id: "pg1", page_number: 1, page_count: 2,
          page: { page_id: "pg1", page_number: 1, status: "completed", sentence_count: 1, completed_sentences: 1, error_message: null, width: 612, height: 792 },
          items: items1,
          sentence_bboxes: { s1: [[50, 100, 520, 122]] },
          translated_boxes: { g1: [[50, 100, 520, 122]] },
          figure_labels: [], layout_flags: { ocr_running: false, ocr_done: true, ocr_needed: false },
          continuations: [], document: docObj, task: null,
        };
      }
      if (path === "/api/documents/docC/pages/2") {
        return {
          document_id: "docC", page_id: "pg2", page_number: 2, page_count: 2,
          page: { page_id: "pg2", page_number: 2, status: "completed", sentence_count: 1, completed_sentences: 1, error_message: null, width: 612, height: 792 },
          items: items2,
          sentence_bboxes: { s2: [[50, 200, 520, 222]], crossS: [[50, 60, 420, 82]] },
          translated_boxes: { g2: [[50, 200, 520, 222]], "cont-crossS": [[50, 60, 420, 82]] },
          figure_labels: [], layout_flags: { ocr_running: false, ocr_done: true, ocr_needed: false },
          continuations: [{ sentence_id: "crossS", start_page_number: 1, segment_text: "and continues on page two with final words.", translation: "并在第二页继续完成整句翻译。" }],
          document: docObj, task: null,
        };
      }
      if (path.includes("reading-position")) return { ok: true };
      return {};
    });

    window.history.pushState({}, "", "/reader/docC");
    render(<App />);

    const right2 = await screen.findByTestId("trans-page-2", undefined, { timeout: 4000 });
    right2.getBoundingClientRect = () => ({ left: 650, top: 100, width: 612, height: 792, right: 1262, bottom: 892, x: 650, y: 100, toJSON: () => ({}) }) as DOMRect;
    const left2 = screen.getByTestId("pdf-page-2");
    left2.getBoundingClientRect = () => ({ left: 0, top: 100, width: 612, height: 792, right: 612, bottom: 892, x: 0, y: 100, toJSON: () => ({}) }) as DOMRect;

    // Hover continuation on right translated page (bbox [50,60,420,82]).
    fireEvent.mouseMove(right2, { clientX: 650 + 120, clientY: 100 + 70 });
    const tooltip = await screen.findByTestId("hover-translation-tooltip", undefined, { timeout: 3000 });
    expect(tooltip.textContent).toContain("并在第二页继续完成整句翻译。");
    expect(right2.querySelector('rect[data-overlay-tone="hover"]')).not.toBeNull();
    expect(screen.queryByTestId("page-edit-popover")).toBeNull();

    // Hover continuation on left original page also shows its translation.
    fireEvent.mouseLeave(right2);
    fireEvent.mouseMove(left2, { clientX: 120, clientY: 100 + 70 });
    const tooltip2 = await screen.findByTestId("hover-translation-tooltip", undefined, { timeout: 3000 });
    expect(tooltip2.textContent).toContain("并在第二页继续完成整句翻译。");
  });
});
