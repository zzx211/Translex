import * as React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import App from "../App";
import { installFakeFetch, makeModelStatus, makeSettings } from "./fakeFetch";

describe("SettingsPage unified six categories and data management", () => {
  it("shows unified tabs, route-isolated advanced OCR, persists preferences and handles backups", async () => {
    const envelope = makeSettings(true) as any;
    envelope.app.supports_llama = true;
    let settings = envelope;
    settings.settings.translation.ocr_enabled_nmt = false;
    settings.settings.translation.ocr_enabled_llama = true;
    settings.settings.translation.ocr_enabled_api = true;

    const puts: any[] = [];
    const restoreCalls: string[] = [];

    installFakeFetch(async (method, path, _q, body) => {
      if (path === "/api/settings" && method === "GET") return settings;
      if (path === "/api/settings" && method === "PUT") {
        puts.push(body);
        for (const [group, vals] of Object.entries(body)) {
          (settings.settings as any)[group] = { ...((settings.settings as any)[group] as Record<string, any>), ...(vals as Record<string, any>) };
        }
        return { settings: settings.settings };
      }
      if (path === "/api/settings/onboarding/complete") return { onboarding_completed: true };
      if (path === "/api/model/status") return makeModelStatus({ provider: "ct2_nmt", nmt_installed: true });
      if (path === "/api/library/summary") return { all: 0, recent: 0, uncategorized: 0, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/ocr/runtime/status") {
        return { installed: false, installing: false, progress: {}, glm: { installed: false, download: { active: false } } };
      }
      if (path === "/api/data/storage") {
        return {
          data_dir: "/tmp/ATData",
          pdf_dir: "/tmp/ATData/pdfs",
          backup_dir: "/tmp/ATData/backups",
          size_bytes: { total: 1000, pdfs: 500, models: 0, backups: 200, database: 300 },
          disk: { total_bytes: 100000, free_bytes: 50000, used_percent: 50 },
          counts: { documents: 3, folders: 1, sentences: 120, edit_history: 5 },
          locked_by_env: false,
          maintenance_active: false,
          maintenance_reason: null,
          last_operation: null,
          health: { ok: true, errors: [] },
        };
      }
      if (path === "/api/data/backups" && method === "GET") {
        return {
          items: [
            { filename: "academic-translator-backup-20261223.zip", size_bytes: 204800, modified_at: "2026-12-23T01:00:00", created_at: "2026-12-23T01:00:00", document_count: 3, sentence_count: 120, is_pre_restore: false },
          ],
        };
      }
      if (path === "/api/data/backups/verify" && method === "POST") return { ok: true, file_count: 3, counts: { documents: 3 } };
      if (path === "/api/data/backups/restore" && method === "POST") {
        restoreCalls.push(body.filename);
        return { restored: true, message: "已恢复 3 篇文献" };
      }
      return {};
    });

    window.history.pushState({}, "", "/settings");
    render(<App />);

    // Six unified categories, in the exact shared order.
    const tabs = await screen.findAllByRole("tab");
    await waitFor(() => expect(screen.getAllByRole("tab").map((t) => t.getAttribute("aria-label"))).toEqual([
      "本地机翻", "本地大模型", "第三方 API", "翻译偏好", "数据与存储", "高级",
    ]));
    expect(tabs.length).toBe(6);
    expect(screen.queryByRole("tab", { name: "阅读体验" })).toBeNull();

    // Standalone settings page uses a left vertical function rail with search.
    expect(screen.getByRole("tablist").getAttribute("aria-orientation")).toBe("vertical");
    const navSearch = screen.getByLabelText("搜索设置");
    fireEvent.change(navSearch, { target: { value: "备份" } });
    expect(screen.getByRole("tab", { name: "数据与存储" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "本地机翻" })).toBeNull();
    fireEvent.change(navSearch, { target: { value: "" } });
    expect(screen.getByRole("tab", { name: "本地机翻" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "返回" })).toBeInTheDocument();

    // Open settings sections: no bordered/shadowed card boxes around sections.
    document.querySelectorAll("main section").forEach((sec) => {
      expect(sec.className).toBe("w-full");
    });

    // NMT route advanced OCR is collapsed by default, isolated flag, verified state visible.
    const summaryEl = screen.getByText("高级设置");
    const detailsEl = summaryEl.closest("details")!;
    expect(detailsEl.open).toBe(false);
    expect(screen.getAllByText("已通过自检").length).toBeGreaterThan(0);

    fireEvent.click(summaryEl);
    const nmtOcrSwitch = await screen.findByRole("switch", { name: "启用本路线的图内文字识别" });
    expect(nmtOcrSwitch).toHaveAttribute("data-state", "unchecked");
    fireEvent.click(nmtOcrSwitch);
    await waitFor(() => expect(puts.some((p) => p.translation?.ocr_enabled_nmt === true)).toBe(true));
    const ocrPuts = puts.filter((p) => Object.keys(p).includes("translation") && Object.keys(p.translation).some((k) => k.startsWith("ocr_enabled")));
    expect(ocrPuts).toHaveLength(1);
    expect(ocrPuts[0]).toEqual({ translation: { ocr_enabled_nmt: true } });
    // Other routes' flags remain untouched in settings state.
    expect(settings.settings.translation.ocr_enabled_llama).toBe(true);
    expect(settings.settings.translation.ocr_enabled_api).toBe(true);

    // Translation preferences: preserve_references persists, style dead radio removed.
    fireEvent.click(screen.getByRole("tab", { name: "翻译偏好" }));
    const preserveSwitch = await screen.findByRole("switch", { name: "参考文献列表默认保留原文" });
    expect(preserveSwitch).toHaveAttribute("data-state", "checked");
    expect(screen.queryByText(/学术严谨/)).toBeNull();
    fireEvent.click(preserveSwitch);
    await waitFor(() => expect(puts.some((p) => p.translation?.preserve_references === false)).toBe(true));

    // Data management: storage info, backup verify, restore with confirm.
    fireEvent.click(screen.getByRole("tab", { name: "数据与存储" }));
    expect(await screen.findByText("/tmp/ATData")).toBeInTheDocument();
    expect(screen.getByText("数据库完整性检查通过")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "校验" }));
    expect(await screen.findByText(/校验通过：3 个 PDF/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /恢复$/ }));
    expect(await screen.findByText("从此备份恢复数据？")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("confirm-modal-confirm"));
    await waitFor(() => expect(restoreCalls).toEqual(["academic-translator-backup-20261223.zip"]));
  });

  it("provides working theme and hover-highlight controls in reader toolbar after removing dead reading sliders", async () => {
    const settingsEnv = makeSettings(true) as any;
    const puts: any[] = [];
    const docObj = {
      id: "docT", folder_id: null, folder_name: null, title: "Theme Paper", original_filename: "t.pdf", file_size: 1024, sha256: "abc",
      page_count: 1, status: "completed", parse_status: "ready", error_message: null, notes: "", authors: "Tester", doi: "",
      toc: [], total_sentences: 1, translated_sentences: 1, completed_pages: 1, failed_pages: 0,
      last_page: 1, scroll_ratio: 0, last_read_at: null, deleted_at: null, created_at: "2026-01-01", updated_at: "2026-01-01", progress: 100,
    };
    const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);

    installFakeFetch(async (method, path, _q, body) => {
      if (path === "/api/settings" && method === "PUT") {
        puts.push(body);
        if (body.reading) settingsEnv.settings.reading = { ...settingsEnv.settings.reading, ...body.reading };
        return { settings: settingsEnv.settings };
      }
      if (path.match(/^\/api\/documents\/docT\/(translated-)?pages\/\d+\/image$/)) {
        return new Response(jpeg, { status: 200, headers: { "Content-Type": "image/jpeg" } });
      }
      if (path === "/api/settings" && method === "GET") return settingsEnv;
      if (path === "/api/model/status") return makeModelStatus({ state: "stopped", server_running: false, provider: "ct2_nmt" });
      if (path === "/api/library/summary") return { all: 1, recent: 0, uncategorized: 1, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/documents/docT" && method === "GET") return docObj;
      if (path === "/api/documents/docT/pages") {
        return { items: [{ page_number: 1, page_id: "pg1", status: "completed", sentence_count: 1, completed_sentences: 1, width: 612, height: 792 }] };
      }
      if (path === "/api/documents/docT/pages/1") {
        return {
          document_id: "docT", page_id: "pg1", page_number: 1, page_count: 1,
          page: { page_id: "pg1", page_number: 1, status: "completed", sentence_count: 1, completed_sentences: 1, error_message: null, width: 612, height: 792 },
          items: [{
            id: "g1", sentence_ids: ["s1"], page_number: 1, paragraph_id: "p1", kind: "paragraph",
            source_text: "Hello world.", source_parts: [{ sentence_id: "s1", text: "Hello world.", source_page: 1, bbox: [50, 100, 520, 122] }],
            translation: "你好，世界。", machine_translation: "你好，世界。", custom_translation: null,
            is_group: false, is_split: false, is_manually_edited: false, translation_status: "completed", revision: 1, warning: null, updated_at: "2026-01-01",
          }],
          sentence_bboxes: { s1: [[50, 100, 520, 122]] },
          translated_boxes: { g1: [[50, 100, 520, 122]] },
          figure_labels: [], layout_flags: { ocr_running: false, ocr_done: true, ocr_needed: false },
          continuations: [], document: docObj, task: null,
        };
      }
      if (path.includes("reading-position")) return { ok: true };
      return {};
    });

    window.history.pushState({}, "", "/reader/docT");
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "阅读显示设置" }, { timeout: 5000 }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "深色" }));
    await waitFor(() => expect(puts.some((p) => p.reading?.theme === "dark")).toBe(true));
    await waitFor(() => expect(document.documentElement.classList.contains("dark")).toBe(true));

    fireEvent.click(screen.getByRole("menuitem", { name: "悬停联动高亮与译文浮窗" }));
    await waitFor(() => expect(puts.some((p) => p.reading?.highlight_active === false)).toBe(true));

    document.documentElement.classList.remove("dark");
  });
});
