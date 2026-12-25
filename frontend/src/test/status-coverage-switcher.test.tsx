import * as React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import App from "../App";
import { installFakeFetch, makeModelStatus, makeSettings } from "./fakeFetch";
import { documentStatusInfo } from "../lib/format";

function makeDoc(overrides: Record<string, any>) {
  return {
    id: "x",
    folder_id: "f1",
    folder_name: "机器学习",
    title: "Paper",
    original_filename: "p.pdf",
    file_size: 1024,
    sha256: "abc",
    page_count: 10,
    status: "completed",
    parse_status: "ready",
    error_message: null,
    notes: "",
    authors: "",
    doi: "",
    total_sentences: 100,
    translated_sentences: 100,
    completed_pages: 10,
    failed_pages: 0,
    sentence_coverage: 100,
    completion_confirmed: 0,
    last_page: 1,
    scroll_ratio: 0,
    last_read_at: null,
    deleted_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    progress: 100,
    ...overrides,
  };
}

describe("New coverage status rules, grey-only prompts, menu progress & retry", () => {
  it("documentStatusInfo never returns danger/warning and maps low coverage to 待确认", () => {
    expect(documentStatusInfo({ status: "completed", parse_status: "ready" })).toEqual({ label: "已完成", tone: "neutral" });
    expect(documentStatusInfo({ status: "needs_review", parse_status: "ready" })).toEqual({ label: "待确认", tone: "neutral" });
    expect(documentStatusInfo({ status: "failed", parse_status: "ready", failed_pages: 1 })).toEqual({ label: "待确认", tone: "neutral" });
    expect(documentStatusInfo({ status: "paused", parse_status: "ready" }).tone).toBe("neutral");
    expect(documentStatusInfo({ status: "translating", parse_status: "ready" }).tone).toBe("neutral");
  });

  it("Library shows grey badges, hides page progress outside in-progress, shows pages & retry in action menu", async () => {
    const docs = [
      makeDoc({ id: "d-hi", title: "高覆盖率论文", status: "completed", page_count: 15, completed_pages: 14, total_sentences: 307, translated_sentences: 306, sentence_coverage: 99.67, failed_pages: 1, error_message: "1 页未完全翻译成功（醒目错误不应在列表出现）" }),
      makeDoc({ id: "d-mid", title: "九成五论文", status: "completed", page_count: 20, completed_pages: 17, total_sentences: 200, translated_sentences: 190, sentence_coverage: 95.0, failed_pages: 3 }),
      makeDoc({ id: "d-low", title: "低覆盖率待确认论文", status: "needs_review", page_count: 10, completed_pages: 4, total_sentences: 80, translated_sentences: 50, sentence_coverage: 62.5, failed_pages: 6 }),
      makeDoc({ id: "d-run", title: "正在翻译论文", status: "translating", page_count: 20, completed_pages: 5, total_sentences: 200, translated_sentences: 50, sentence_coverage: 25.0, progress: 25 }),
    ];
    const calls: Array<{ method: string; path: string; body: any }> = [];

    installFakeFetch(async (method, path, query, body) => {
      calls.push({ method, path, body });
      if (path === "/api/settings") return makeSettings(true);
      if (path === "/api/model/status") return makeModelStatus();
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/library/summary") return { all: 4, recent: 0, uncategorized: 0, trash: 0, folders: [] };
      if (path.endsWith("/confirm-completion") && method === "POST") {
        const id = path.split("/")[3];
        const d = docs.find((x) => x.id === id)!;
        if (body?.confirmed !== false) d.status = "completed";
        return d;
      }
      if (path.endsWith("/task/retry") && method === "POST") return docs.find((x) => path.includes(x.id))!;
      if (path === "/api/documents" && method === "GET") {
        let list = [...docs];
        const st = query.get("status_filter");
        if (st && st !== "all") list = list.filter((d) => d.status === st);
        return { items: list, total: list.length, limit: 50, offset: 0 };
      }
      return {};
    });

    window.history.pushState({}, "", "/");
    render(<App />);

    await screen.findByText("高覆盖率论文");
    expect(screen.queryByText("部分失败")).toBeNull();
    expect(screen.queryByText("翻译失败")).toBeNull();
    // Inline red/yellow error messages must NOT appear on library rows.
    expect(document.body.textContent).not.toContain("醒目错误不应在列表出现");

    // Non-in-progress rows do NOT show page progress bars or X/Y 页; in-progress row DOES.
    expect(screen.queryByTestId("row-page-progress-d-hi")).toBeNull();
    expect(screen.queryByTestId("row-page-progress-d-mid")).toBeNull();
    expect(screen.queryByTestId("row-page-progress-d-low")).toBeNull();
    expect(screen.getByTestId("row-page-progress-d-run").textContent).toContain("5/20 页");

    // Status cells contain only grey neutral classes (no danger/warning colors).
    for (const id of ["d-hi", "d-mid", "d-low", "d-run"]) {
      const html = screen.getByTestId(`status-cell-${id}`).innerHTML;
      expect(html).not.toMatch(/danger|text-warning|bg-warning/);
    }

    // Action menu contains translated page count and 重试失败页 for non-in-progress row.
    fireEvent.click(screen.getByRole("button", { name: "更多操作 高覆盖率论文" }));
    const mp1 = await screen.findByTestId("menu-page-progress-d-hi");
    expect(mp1.textContent).toContain("已翻译 14/15 页");
    const retryItem = screen.getByRole("menuitem", { name: /重试失败页/ });
    expect(retryItem).toBeTruthy();
    fireEvent.click(retryItem);
    await waitFor(() => expect(calls.some((c) => c.path === "/api/documents/d-hi/task/retry" && c.method === "POST")).toBe(true));

    // Low coverage row also shows pages & retry in menu, and menu has 确认视为已完成.
    fireEvent.click(screen.getByRole("button", { name: "更多操作 低覆盖率待确认论文" }));
    const mp2 = await screen.findByTestId("menu-page-progress-d-low");
    expect(mp2.textContent).toContain("已翻译 4/10 页");
    expect(screen.getByRole("menuitem", { name: /确认视为已完成/ })).toBeTruthy();
    // Close menu with Escape.
    fireEvent.keyDown(document, { key: "Escape" });

    // Clicking grey 待确认 badge directly confirms and updates to grey 已完成.
    fireEvent.click(screen.getByTestId("needs-review-badge-d-low"));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/documents/d-low/confirm-completion" && c.method === "POST")).toBe(true));
    await waitFor(() => expect(screen.getByTestId("status-cell-d-low").textContent).toContain("已完成"));
    expect(screen.queryByText("部分失败")).toBeNull();
  });

  it("Settings 高级 tab shows failure reasons and logs in grey only", async () => {
    const retried: string[] = [];
    installFakeFetch(async (method, path, _q, body) => {
      if (path === "/api/settings") return makeSettings(true);
      if (path === "/api/model/status") return makeModelStatus();
      if (path === "/api/library/summary") return { all: 0, recent: 0, uncategorized: 0, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/data/storage") return { health: { ok: true }, size_bytes: {} };
      if (path === "/api/data/backups") return { items: [] };
      if (path === "/api/diagnostics/translation-issues") {
        return {
          items: [
            {
              id: "doc95",
              title: "95% 覆盖率文献",
              status: "completed",
              status_label: "已完成",
              total_sentences: 100,
              translated_sentences: 95,
              incomplete_sentences: 5,
              sentence_coverage: 95.0,
              completed_pages: 9,
              page_count: 10,
              reasons: ["本地模型多次输出未通过完整性检查（遗漏或改动了数值：17）"],
              sample_sentences: [{ page: 3, source_text: "Some untranslated source sentence.", translation_status: "failed", retry_count: 4, warning: "遗漏或改动了数值：17" }],
              page_errors: [{ page: 3, error: "本页有 1 句未翻译成功" }],
              last_task_error: "1 页未完全翻译成功",
              last_task_status: "failed",
            },
          ],
          log_lines: ["2026-12-23 18:00 ERROR 翻译失败重试耗尽：示例日志行XYZ"],
        };
      }
      if (path.endsWith("/task/retry") && method === "POST") {
        retried.push(path);
        return {};
      }
      return {};
    });

    window.history.pushState({}, "", "/settings?tab=advanced");
    render(<App />);

    expect(await screen.findByRole("tab", { name: "高级" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "本地机翻" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "本地大模型" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "第三方 API" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "翻译偏好" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "数据与存储" })).toBeInTheDocument();

    const panel = await screen.findByTestId("advanced-issues-panel");
    expect(screen.getByTestId("issue-item-doc95").textContent).toContain("句级覆盖率 95%");
    expect(screen.getByTestId("issues-log-tail").textContent).toContain("示例日志行XYZ");

    fireEvent.click(screen.getByText(/查看失败原因与未成功句记录/));
    expect(panel.textContent).toContain("遗漏或改动了数值：17");

    // Whole advanced panel uses grey only (zero danger/warning classes).
    expect(panel.innerHTML).not.toMatch(/text-danger|bg-danger|text-warning|bg-warning/);

    fireEvent.click(screen.getByTestId("issues-retry-doc95"));
    await waitFor(() => expect(retried).toContain("/api/documents/doc95/task/retry"));
  });
});

describe("Reader hover on 文献库 quick switcher", () => {
  it("Hovering 文献库 shows recent documents and folders and switches on click", async () => {
    const docs = [
      makeDoc({ id: "docR2", title: "第二篇最新论文", last_read_at: "2026-12-23T12:00:00Z", folder_id: "f1", folder_name: "机器学习" }),
      makeDoc({ id: "docR1", title: "第一篇当前论文", last_read_at: "2026-12-23T11:00:00Z", folder_id: "f1", folder_name: "机器学习" }),
    ];

    const pagePayload = (did: string) => ({
      document_id: did,
      page_id: "pg1",
      page_number: 1,
      page_count: 1,
      page: { page_id: "pg1", page_number: 1, status: "completed", sentence_count: 1, completed_sentences: 1, error_message: null, width: 612, height: 792 },
      items: [{
        id: `g-${did}`,
        sentence_ids: [`s-${did}`],
        page_number: 1,
        paragraph_id: "p1",
        kind: "paragraph",
        source_text: "Hello world sentence.",
        source_parts: [{ sentence_id: `s-${did}`, text: "Hello world sentence.", source_page: 1, bbox: [50, 100, 520, 122] }],
        translation: "你好世界译文。",
        machine_translation: "你好世界译文。",
        custom_translation: null,
        is_group: false,
        is_split: false,
        is_manually_edited: false,
        translation_status: "completed",
        revision: 1,
        warning: null,
        updated_at: "2026-01-01",
      }],
      sentence_bboxes: { [`s-${did}`]: [[50, 100, 520, 122]] },
      translated_boxes: { [`g-${did}`]: [[50, 100, 520, 122]] },
      figure_labels: [],
      layout_flags: { ocr_running: false, ocr_done: true, ocr_needed: false },
      continuations: [],
      document: docs.find((d) => d.id === did),
      task: null,
    });

    installFakeFetch(async (method, path, query) => {
      if (path.match(/^\/api\/documents\/[^/]+\/(translated-)?pages\/1\/image$/)) {
        return new Response(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]), { status: 200, headers: { "Content-Type": "image/jpeg" } });
      }
      if (path === "/api/settings") return makeSettings(true);
      if (path === "/api/model/status") return makeModelStatus({ state: "stopped", server_running: false, verified: true });
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/library/summary") {
        return {
          all: 2, recent: 2, uncategorized: 0, trash: 0,
          folders: [{ id: "f1", name: "机器学习", sort_order: 10, created_at: "2026-01-01", updated_at: "2026-01-01", document_count: 2 }],
        };
      }
      if (path === "/api/documents" && method === "GET") {
        const view = query.get("view");
        let list = docs.filter((d) => !d.deleted_at);
        if (view === "folder") list = list.filter((d) => d.folder_id === query.get("folder_id"));
        return { items: list, total: list.length, limit: 8, offset: 0 };
      }
      const mDoc = path.match(/^\/api\/documents\/(docR\d)$/);
      if (mDoc && method === "GET") return docs.find((d) => d.id === mDoc[1])!;
      const mPages = path.match(/^\/api\/documents\/(docR\d)\/pages$/);
      if (mPages) {
        return { items: [{ page_number: 1, page_id: "pg1", status: "completed", sentence_count: 1, completed_sentences: 1, width: 612, height: 792 }] };
      }
      const mPage = path.match(/^\/api\/documents\/(docR\d)\/pages\/1$/);
      if (mPage) return pagePayload(mPage[1]);
      if (path.includes("reading-position")) return { ok: true };
      return {};
    });

    window.history.pushState({}, "", "/reader/docR1");
    render(<App />);

    await screen.findByTestId("pdf-page-1", {}, { timeout: 5000 });

    // Hover on 文献库 -> popover appears with recent docs & folders.
    fireEvent.mouseEnter(screen.getByTestId("library-hover-entry"));
    const pop = await screen.findByTestId("library-hover-popover", {}, { timeout: 3000 });
    expect(within(pop).getByTestId("recent-doc-docR2").textContent).toContain("第二篇最新论文");
    expect(within(pop).getByTestId("hover-folder-f1").textContent).toContain("机器学习");

    // Click recent doc switches reader to docR2.
    fireEvent.click(within(pop).getByTestId("recent-doc-docR2"));
    await waitFor(() => expect(window.location.pathname).toBe("/reader/docR2"));
    await screen.findByTestId("pdf-page-1", {}, { timeout: 5000 });
    await waitFor(() => expect(screen.getByRole("heading", { level: 1 }).textContent).toContain("第二篇最新论文"));

    // Hover again and click a folder -> navigates back to library filtered by folder.
    fireEvent.mouseLeave(screen.getByTestId("library-hover-entry"));
    fireEvent.mouseEnter(screen.getByTestId("library-hover-entry"));
    const pop2 = await screen.findByTestId("library-hover-popover", {}, { timeout: 3000 });
    fireEvent.click(within(pop2).getByTestId("hover-folder-f1"));
    await waitFor(() => expect(window.location.pathname).toBe("/"));
    expect(window.location.search).toContain("view=folder");
    expect(window.location.search).toContain("folder_id=f1");
  });
});
