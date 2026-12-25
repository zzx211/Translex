import * as React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import App from "../App";
import { installFakeFetch, jsonError, makeModelStatus, makeSettings } from "./fakeFetch";

function setupLibraryServer() {
  const folders = [
    { id: "f1", name: "机器学习", sort_order: 10, created_at: "2026-01-01", updated_at: "2026-01-01", document_count: 2 },
    { id: "f2", name: "计算生物", sort_order: 20, created_at: "2026-01-02", updated_at: "2026-01-02", document_count: 0 },
  ];
  const docs: any[] = [
    {
      id: "d1", folder_id: "f1", folder_name: "机器学习", title: "Attention Is All You Need", original_filename: "attention.pdf",
      file_size: 102400, sha256: "abc", page_count: 12, status: "completed", parse_status: "ready", error_message: null,
      notes: "", authors: "Vaswani", doi: "", total_sentences: 100, translated_sentences: 100, completed_pages: 12,
      failed_pages: 0, last_page: 3, scroll_ratio: 0, last_read_at: new Date().toISOString(), deleted_at: null,
      created_at: "2026-01-03T00:00:00Z", updated_at: "2026-01-03T00:00:00Z", progress: 100,
    },
    {
      id: "d2", folder_id: "f1", folder_name: "机器学习", title: "Protein Folding Study", original_filename: "protein.pdf",
      file_size: 204800, sha256: "def", page_count: 20, status: "translating", parse_status: "ready", error_message: null,
      notes: "结构预测", authors: "Chen", doi: "10.1234/x", total_sentences: 200, translated_sentences: 50, completed_pages: 5,
      failed_pages: 0, last_page: 1, scroll_ratio: 0, last_read_at: null, deleted_at: null,
      created_at: "2026-01-04T00:00:00Z", updated_at: "2026-01-04T00:00:00Z", progress: 25,
    },
    {
      id: "d3", folder_id: null, folder_name: null, title: "Quantum Error Correction", original_filename: "qec.pdf",
      file_size: 300000, sha256: "ghi", page_count: 30, status: "not_started", parse_status: "ready", error_message: null,
      notes: "", authors: "Li", doi: "", total_sentences: 300, translated_sentences: 0, completed_pages: 0,
      failed_pages: 0, last_page: 1, scroll_ratio: 0, last_read_at: null, deleted_at: null,
      created_at: "2026-01-05T00:00:00Z", updated_at: "2026-01-05T00:00:00Z", progress: 0,
    },
  ];
  let settings = makeSettings(true);
  const calls: Array<{ method: string; path: string; body: any }> = [];

  const syncCounts = () => {
    folders.forEach((f) => {
      f.document_count = docs.filter((d) => d.folder_id === f.id && !d.deleted_at).length;
    });
  };

  installFakeFetch(async (method, path, query, body) => {
    calls.push({ method, path, body });
    if (path === "/api/settings" && method === "GET") return settings;
    if (path === "/api/settings" && method === "PUT") {
      settings = { ...settings, settings: { ...settings.settings, ...Object.fromEntries(Object.entries(body).map(([k, v]) => [k, { ...((settings.settings as any)[k] as Record<string, any>), ...(v as Record<string, any>) }])) } };
      return { settings: settings.settings };
    }
    if (path === "/api/model/status") return makeModelStatus();
    if (path === "/api/tasks/active") return { items: [] };
    if (path === "/api/library/summary") {
      syncCounts();
      return {
        all: docs.filter((d) => !d.deleted_at).length,
        recent: docs.filter((d) => !d.deleted_at && d.last_read_at).length,
        uncategorized: docs.filter((d) => !d.deleted_at && !d.folder_id).length,
        trash: docs.filter((d) => d.deleted_at).length,
        folders: [...folders],
      };
    }
    if (path === "/api/folders" && method === "POST") {
      if (folders.some((f) => f.name.toLowerCase() === body.name.toLowerCase())) return jsonError(409, `文件夹“${body.name}”已存在，请换一个名称。`, "DUPLICATE_FOLDER_NAME");
      const f = { id: `f${Date.now()}`, name: body.name, sort_order: (folders.length + 1) * 10, created_at: "2026-01-06", updated_at: "2026-01-06", document_count: 0 };
      folders.push(f);
      return { __status: 201, body: f };
    }
    if (path.startsWith("/api/folders/") && method === "PATCH") {
      const id = path.split("/").pop();
      const f = folders.find((x) => x.id === id);
      f!.name = body.name;
      return f;
    }
    if (path.startsWith("/api/folders/") && method === "DELETE") {
      const id = path.split("/").pop();
      docs.forEach((d) => { if (d.folder_id === id) d.folder_id = null; });
      const idx = folders.findIndex((x) => x.id === id);
      folders.splice(idx, 1);
      return { deleted: true };
    }
    if (path === "/api/documents" && method === "GET") {
      let list = [...docs];
      const view = query.get("view") || "all";
      if (view === "trash") list = list.filter((d) => d.deleted_at);
      else {
        list = list.filter((d) => !d.deleted_at);
        if (view === "folder") list = list.filter((d) => d.folder_id === query.get("folder_id"));
        if (view === "uncategorized") list = list.filter((d) => !d.folder_id);
        if (view === "recent") list = list.filter((d) => d.last_read_at);
      }
      const s = query.get("search");
      if (s) list = list.filter((d) => d.title.includes(s) || d.original_filename.includes(s) || d.notes.includes(s));
      const st = query.get("status_filter");
      if (st && st !== "all") list = list.filter((d) => d.status === st);
      return { items: list, total: list.length, limit: 50, offset: 0 };
    }
    if (path === "/api/documents/batch" && method === "POST") {
      const ids = new Set(body.document_ids);
      for (const d of docs) {
        if (!ids.has(d.id)) continue;
        if (body.action === "move") d.folder_id = body.folder_id;
        if (body.action === "uncategorize") d.folder_id = null;
        if (body.action === "trash") d.deleted_at = new Date().toISOString();
        if (body.action === "restore") d.deleted_at = null;
        if (body.action === "delete_permanently") d.id = "deleted-" + d.id;
      }
      const active = docs.filter((d) => !d.id.startsWith("deleted-"));
      docs.splice(0, docs.length, ...active);
      return { changed_ids: body.document_ids, skipped: [] };
    }
    if (path.startsWith("/api/documents/") && method === "PATCH") {
      const id = path.split("/").pop();
      const d = docs.find((x) => x.id === id);
      Object.assign(d, body);
      d.folder_name = folders.find((f) => f.id === d.folder_id)?.name || null;
      return d;
    }
    if (path.match(/^\/api\/documents\/[^/]+\/permanent$/) && method === "DELETE") {
      const id = path.split("/")[3];
      const idx = docs.findIndex((x) => x.id === id);
      if (idx >= 0) docs.splice(idx, 1);
      return { ok: true };
    }
    if (path.match(/^\/api\/documents\/[^/]+$/) && method === "DELETE") {
      const id = path.split("/").pop();
      const d = docs.find((x) => x.id === id);
      if (d) d.deleted_at = new Date().toISOString();
      return { ok: true };
    }
    if (path.match(/\/api\/documents\/[^/]+\/restore$/) && method === "POST") {
      const id = path.split("/")[3];
      const d = docs.find((x) => x.id === id);
      if (d) d.deleted_at = null;
      return { ok: true };
    }
    return {};
  });

  return { calls, docs, folders };
}

describe("LibraryPage CRUD, search, folders and batch workflows", () => {
  it("renders library, filters by folder/search/status, creates folder and handles duplicates", async () => {
    const { docs } = setupLibraryServer();
    window.history.pushState({}, "", "/");
    render(<App />);

    // Root view shows folders + uncategorized docs only (not docs inside folders).
    expect(await screen.findByText("Quantum Error Correction")).toBeInTheDocument();
    expect(screen.queryByText("Attention Is All You Need")).toBeNull();
    expect(screen.getByLabelText("打开文件夹 机器学习")).toBeInTheDocument();

    // Modernized sidebar & clean list header contracts.
    expect(screen.getByTestId("brand-logo").className).toContain("bg-[#5f7d99]");
    expect(screen.getByText("Translex")).toBeInTheDocument();
    expect(screen.queryByText("本地学术双语资料库")).toBeNull();
    const dotBtn = screen.getByTestId("sidebar-health-dot");
    expect(dotBtn).toBeInTheDocument();
    expect(screen.queryByText("本地服务实时连接正常")).toBeNull();
    // Hover on status dot shows custom tooltip with status details; mouse leave hides it.
    fireEvent.mouseEnter(dotBtn);
    expect(screen.getByTestId("sidebar-status-tooltip")).toBeInTheDocument();
    fireEvent.mouseLeave(dotBtn);
    expect(screen.queryByTestId("sidebar-status-tooltip")).toBeNull();
    expect(screen.queryByText(/上方为分类文件夹/)).toBeNull();
    const folderRow = screen.getByLabelText("打开文件夹 机器学习").closest("tr")!;
    expect(within(folderRow).getByText("-")).toBeInTheDocument();
    expect(within(folderRow).queryByText("文件夹", { selector: "span.inline-flex" })).toBeNull();

    // Click inline folder row to enter folder -> only that folder's docs appear.
    fireEvent.click(screen.getByLabelText("打开文件夹 机器学习"));
    await waitFor(() => expect(new URLSearchParams(window.location.search).get("folder_id")).toBe("f1"));
    expect(await screen.findByText("Attention Is All You Need")).toBeInTheDocument();
    expect(screen.getByText("Protein Folding Study")).toBeInTheDocument();
    expect(screen.queryByText("Quantum Error Correction")).toBeNull();

    // Back to 全部文献 root -> global search still finds docs inside folders.
    fireEvent.click(screen.getByRole("link", { name: /全部文献/ }));
    await waitFor(() => expect(screen.getByText("Quantum Error Correction")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("全局搜索文献"), { target: { value: "Attention" } });
    expect(await screen.findByText("Attention Is All You Need")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("全局搜索文献"), { target: { value: "" } });
    await waitFor(() => expect(screen.getByText("Quantum Error Correction")).toBeInTheDocument());

    // Folder filter via sidebar link
    const folderLink = screen.getByRole("link", { name: /机器学习/ });
    fireEvent.click(folderLink);
    await waitFor(() => expect(new URLSearchParams(window.location.search).get("folder_id")).toBe("f1"));

    // Search by notes via global search input
    const search = screen.getByLabelText("全局搜索文献");
    fireEvent.change(search, { target: { value: "结构预测" } });
    await waitFor(() => expect(screen.getByText("Protein Folding Study")).toBeInTheDocument(), { timeout: 2000 });
    fireEvent.change(search, { target: { value: "不存在的词" } });
    await waitFor(() => expect(screen.getByText(/没有找到匹配/)).toBeInTheDocument(), { timeout: 2000 });
    fireEvent.change(search, { target: { value: "" } });

    // Create folder
    fireEvent.click(screen.getByLabelText("新建文件夹"));
    const dialogInput = await screen.findByLabelText("新建文件夹输入框");
    fireEvent.change(dialogInput, { target: { value: "博士论文" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(await screen.findByRole("link", { name: /博士论文/ })).toBeInTheDocument();

    // Duplicate folder error toast
    fireEvent.click(screen.getByLabelText("新建文件夹"));
    const dupInput = await screen.findByLabelText("新建文件夹输入框");
    fireEvent.change(dupInput, { target: { value: "机器学习" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(await screen.findByText(/已存在，请换一个名称/)).toBeInTheDocument();
  });

  it("deletes folder via second confirmation keeping documents and supports batch & undo trash", async () => {
    const { docs, folders } = setupLibraryServer();
    window.history.pushState({}, "", "/?view=all");
    render(<App />);
    await screen.findByText("Quantum Error Correction");
    // Docs inside 机器学习 are not shown in outer root layer yet.
    expect(screen.queryByText("Attention Is All You Need")).toBeNull();

    // Delete folder via its inline row menu
    fireEvent.click(screen.getByLabelText("文件夹操作 机器学习"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "删除文件夹" }));

    // Confirmation modal explains documents not deleted.
    expect(await screen.findByText("删除文件夹“机器学习”？")).toBeInTheDocument();
    expect(screen.getByText(/不会删除其中 2 篇文献/)).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("confirm-modal-confirm"));

    await waitFor(() => expect(folders.length).toBe(1));
    // Documents fall back to uncategorized and appear in root list.
    expect(await screen.findByText("Attention Is All You Need")).toBeInTheDocument();
    expect(screen.getByText("Protein Folding Study")).toBeInTheDocument();
    expect(docs.find((d) => d.id === "d1").folder_id).toBeNull();

    // Select two documents and batch move out of folder.
    fireEvent.click(screen.getByLabelText("选择文献 Attention Is All You Need"));
    fireEvent.click(screen.getByLabelText("选择文献 Protein Folding Study"));
    expect(screen.getByText("已选择 2 篇")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "移出文件夹" }));
    await waitFor(() => expect(docs.filter((d) => !d.folder_id).length).toBeGreaterThanOrEqual(2));

    // Trash one document via row menu and undo via toast action.
    fireEvent.click(screen.getByLabelText("更多操作 Attention Is All You Need"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "移入回收站" }));
    await waitFor(() => expect(docs.find((d) => d.id === "d1")?.deleted_at).toBeTruthy());
    const undoBtn = await screen.findByRole("button", { name: "撤销" });
    fireEvent.click(undoBtn);
    await waitFor(() => expect(docs.find((d) => d.id === "d1")?.deleted_at).toBeNull());

    // Trash view and permanent delete with explicit confirmation.
    fireEvent.click(screen.getByRole("link", { name: /回收站/ }));
    // Put d1 in trash first via menu from all view
    fireEvent.click(screen.getByRole("link", { name: /全部文献/ }));
    await screen.findByText("Attention Is All You Need");
    fireEvent.click(screen.getByLabelText("更多操作 Attention Is All You Need"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "移入回收站" }));
    await waitFor(() => expect(docs.find((d) => d.id === "d1")?.deleted_at).toBeTruthy());

    fireEvent.click(screen.getByRole("link", { name: /回收站/ }));
    await waitFor(() => expect(screen.getByLabelText("永久删除 Attention Is All You Need")).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText("永久删除 Attention Is All You Need"));
    expect(await screen.findByText("永久删除这篇文献？")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("confirm-modal-confirm"));
    await waitFor(() => expect(docs.find((d) => d.id === "d1")).toBeUndefined());
  });
});
