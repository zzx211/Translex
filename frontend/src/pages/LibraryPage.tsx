import * as React from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  BookOpen,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  FileText,
  Folder,
  FolderInput,
  Info,
  MoreHorizontal,
  Play,
  Pause,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { useApp } from "../context/AppContext";
import { api, ApiError } from "../lib/api";
import { documentStatusInfo, formatFullDateTime, formatRelativeTime, isDocumentInProgress } from "../lib/format";
import type { DocumentItem } from "../types";
import { Button } from "../components/ui/button";
import { Badge, EmptyState, Menu, MenuItem, ProgressBar } from "../components/ui/primitives";
import { Select } from "../components/ui/input";
import { useConfirm, usePrompt } from "../components/ui/modals";
import { useToast } from "../components/ui/toast";
import { DocumentDetailsDrawer } from "../components/DocumentDetailsDrawer";
import { UploadDialog } from "../components/UploadDialog";

const PAGE_SIZE = 50;

export function LibraryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const {
    summary,
    refreshSummary,
    modelStatus,
    subscribeEvent,
    activeTasks,
    startModel,
    setOnboardingOpen,
    modelBusyAction,
    enqueueFiles,
  } = useApp();
  const confirm = useConfirm();
  const prompt = usePrompt();
  const { toast } = useToast();

  const view = searchParams.get("view") || "all";
  const folderIdParam = searchParams.get("folder_id") || undefined;

  const [searchInput, setSearchInput] = React.useState("");
  const [search, setSearch] = React.useState("");
  const [sortBy, setSortBy] = React.useState("created_at");
  const [sortOrder, setSortOrder] = React.useState("desc");
  const [statusFilter, setStatusFilter] = React.useState("all");
  const [pageIndex, setPageIndex] = React.useState(0);

  const [items, setItems] = React.useState<DocumentItem[]>([]);
  const [total, setTotal] = React.useState(0);
  const [loading, setLoading] = React.useState(true);
  const [selected, setSelected] = React.useState<Set<string>>(new Set());
  const [detailsDocId, setDetailsDocId] = React.useState<string | null>(null);
  const [uploadOpen, setUploadOpen] = React.useState(false);
  const [bannerDismissed, setBannerDismissed] = React.useState(false);
  const [busyBatch, setBusyBatch] = React.useState(false);

  const searchInputRef = React.useRef<HTMLInputElement>(null);

  // Debounce search input.
  React.useEffect(() => {
    const t = setTimeout(() => {
      setSearch(searchInput.trim());
      setPageIndex(0);
    }, 280);
    return () => clearTimeout(t);
  }, [searchInput]);

  // Reset page & selection on view change.
  React.useEffect(() => {
    setPageIndex(0);
    setSelected(new Set());
  }, [view, folderIdParam]);

  // "/" shortcut to focus global search.
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes((e.target as HTMLElement)?.tagName)) {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const fetchList = React.useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      try {
        const rootBrowse = view === "all" && !search && statusFilter === "all";
        const res = await api.listDocuments({
          view: rootBrowse ? "uncategorized" : view,
          folder_id: view === "folder" ? folderIdParam : undefined,
          search,
          sort_by: view === "recent" ? "last_read_at" : sortBy,
          sort_order: view === "recent" ? "desc" : sortOrder,
          status_filter: statusFilter,
          limit: PAGE_SIZE,
          offset: pageIndex * PAGE_SIZE,
        });
        setItems(Array.isArray(res.items) ? res.items : []);
        setTotal(typeof res.total === "number" ? res.total : 0);
      } catch (err) {
        if (!silent) {
          toast({
            type: "info",
            title: "加载文献列表失败",
            description: err instanceof ApiError ? err.message : undefined,
          });
        }
      } finally {
        setLoading(false);
      }
    },
    [view, folderIdParam, search, sortBy, sortOrder, statusFilter, pageIndex, toast]
  );

  const fetchRef = React.useRef(fetchList);
  fetchRef.current = fetchList;

  React.useEffect(() => {
    fetchList(false);
  }, [fetchList]);

  // Live updates from SSE (throttled refetch).
  React.useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const schedule = () => {
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        fetchRef.current(true);
      }, 500);
    };
    const unsubs = [
      subscribeEvent("document.updated", schedule),
      subscribeEvent("document.parsed", schedule),
      subscribeEvent("page.updated", schedule),
      subscribeEvent("folders.changed", schedule),
      subscribeEvent("library.changed", schedule),
    ];
    return () => {
      if (timer) clearTimeout(timer);
      unsubs.forEach((u) => u());
    };
  }, [subscribeEvent]);

  const currentFolder = summary?.folders.find((f) => f.id === folderIdParam);
  const titleMap: Record<string, string> = {
    all: "全部文献",
    recent: "最近阅读",
    uncategorized: "未分类文献",
    trash: "回收站",
    folder: currentFolder?.name || "文件夹",
  };

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const isRecentView = view === "recent";
  const isAllBrowse = view === "all" && !search && statusFilter === "all";
  const showLastReadCol = isRecentView || sortBy === "last_read_at";
  const timeColLabel = showLastReadCol ? "最近阅读" : "创建时间";
  const inlineFolders = isAllBrowse && pageIndex === 0 ? (summary?.folders || []) : [];
  const allInFoldersOnly = isAllBrowse && items.length === 0 && inlineFolders.length === 0 && (summary?.all ?? 0) > 0;

  const handleTitleHeaderSort = () => {
    if (sortBy !== "name") {
      setSortBy("name");
      setSortOrder("asc");
    } else {
      setSortOrder((o) => (o === "asc" ? "desc" : "asc"));
    }
    setPageIndex(0);
  };

  const handleRenameFolderRow = async (id: string, oldName: string) => {
    const name = await prompt({ title: "重命名文件夹", defaultValue: oldName, maxLength: 80 });
    if (!name || name === oldName) return;
    try {
      await api.updateFolder(id, name);
      await refreshSummary();
      await fetchList(true);
      toast({ type: "success", title: "文件夹已重命名" });
    } catch (err) {
      toast({ type: "info", title: "重命名失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const handleDeleteFolderRow = async (f: { id: string; name: string; document_count?: number }) => {
    const count = f.document_count || 0;
    const ok = await confirm({
      title: `删除文件夹“${f.name}”？`,
      description: (
        <div className="space-y-2">
          <p>这是应用内的虚拟分类，删除后：</p>
          <ul className="list-disc pl-5 space-y-1 text-xs">
            <li>不会删除其中 {count} 篇文献及原始 PDF；</li>
            <li>不会删除任何翻译结果或人工修改记录；</li>
            <li>文献会自动移入“未分类文献”。</li>
          </ul>
        </div>
      ),
      confirmText: "确认删除文件夹",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.deleteFolder(f.id);
      await refreshSummary();
      await fetchList(true);
      toast({ type: "success", title: "文件夹已删除", description: "其中的文献已移至未分类文献。" });
    } catch (err) {
      toast({ type: "info", title: "删除失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const toggleOne = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const pageIds = items.map((d) => d.id);
  const allPageSelected = pageIds.length > 0 && pageIds.every((id) => selected.has(id));
  const somePageSelected = pageIds.some((id) => selected.has(id));
  const selectAllRef = React.useRef<HTMLInputElement>(null);
  React.useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = !allPageSelected && somePageSelected;
  }, [allPageSelected, somePageSelected]);

  const handleBatch = async (
    action: string,
    opts: { folder_id?: string | null; confirmTitle?: string; confirmDesc?: string; requireCheckbox?: string } = {}
  ) => {
    const ids = Array.from(selected);
    if (!ids.length || busyBatch) return;
    if (opts.confirmTitle) {
      const ok = await confirm({
        title: opts.confirmTitle,
        description: opts.confirmDesc || `将对选中的 ${ids.length} 篇文献执行此操作。`,
        confirmText: action === "delete_permanently" ? "永久删除" : "确认",
        danger: action === "delete_permanently" || action === "trash",
        requireCheckbox: opts.requireCheckbox,
      });
      if (!ok) return;
    }
    setBusyBatch(true);
    try {
      const res = await api.batchDocuments({ action, document_ids: ids, folder_id: opts.folder_id });
      setSelected(new Set());
      await fetchList(true);
      await refreshSummary();
      const skippedCount = res.skipped?.length || 0;
      toast({
        type: skippedCount ? "warning" : "success",
        title: `批量操作完成（成功 ${res.changed_ids.length} 篇）`,
        description: skippedCount ? `有 ${skippedCount} 篇因状态不符被跳过。` : undefined,
      });
      if (action === "trash") {
        const deletedIds = res.changed_ids;
        toast({
          type: "info",
          title: `已将 ${deletedIds.length} 篇文献移入回收站`,
          actionLabel: "撤销",
          onAction: async () => {
            await api.batchDocuments({ action: "restore", document_ids: deletedIds });
            fetchRef.current(true);
            refreshSummary();
          },
        });
      }
    } catch (err) {
      toast({
        type: "error",
        title: "批量操作失败",
        description: err instanceof ApiError ? err.message : undefined,
      });
    } finally {
      setBusyBatch(false);
    }
  };

  const handleTrashOne = async (doc: DocumentItem) => {
    try {
      await api.deleteDocument(doc.id, false);
      await fetchList(true);
      await refreshSummary();
      toast({
        type: "info",
        title: `“${doc.title.slice(0, 24)}${doc.title.length > 24 ? "…" : ""}”已移入回收站`,
        description: "原始 PDF、译文与人工修改均已保留。",
        actionLabel: "撤销",
        onAction: async () => {
          await api.restoreDocument(doc.id);
          fetchRef.current(true);
          refreshSummary();
        },
      });
    } catch (err) {
      toast({ type: "error", title: "操作失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const handlePermanentDelete = async (doc: DocumentItem) => {
    const ok = await confirm({
      title: "永久删除这篇文献？",
      description: (
        <div className="space-y-2">
          <p className="font-medium text-ink">{doc.title}</p>
          <p>
            此操作不可撤销，将同时删除本地原始 PDF、全部机器译文、人工修改记录、术语和阅读记录。建议先确认已有备份。
          </p>
        </div>
      ),
      confirmText: "永久删除",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.permanentDeleteDocument(doc.id);
      await fetchList(true);
      await refreshSummary();
      toast({ type: "success", title: "已永久删除" });
    } catch (err) {
      toast({ type: "error", title: "删除失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const handleRenameDoc = async (doc: DocumentItem) => {
    const name = await prompt({ title: "重命名文献标题", defaultValue: doc.title, maxLength: 300 });
    if (!name || name === doc.title) return;
    try {
      await api.updateDocument(doc.id, { title: name });
      await fetchList(true);
    } catch (err) {
      toast({ type: "error", title: "重命名失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const handleMoveOne = async (doc: DocumentItem, folderId: string | null) => {
    try {
      await api.updateDocument(doc.id, { folder_id: folderId });
      await fetchList(true);
      await refreshSummary();
      toast({ type: "success", title: folderId ? "已移动到其他文件夹" : "已移出文件夹" });
    } catch (err) {
      toast({ type: "error", title: "移动失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const handleTaskAction = async (doc: DocumentItem, kind: "pause" | "resume" | "retry") => {
    try {
      if (kind === "pause") await api.pauseTask(doc.id);
      if (kind === "resume") await api.resumeTask(doc.id);
      if (kind === "retry") await api.retryTask(doc.id);
      await fetchList(true);
      refreshSummary();
      toast({
        type: "info",
        title: kind === "pause" ? "已暂停翻译" : kind === "resume" ? "已继续翻译" : "已重新加入失败页翻译",
      });
    } catch (err) {
      toast({ type: "info", title: "任务操作未完成", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const handleConfirmComplete = async (doc: DocumentItem) => {
    try {
      await api.confirmDocumentCompletion(doc.id, true);
      await fetchList(true);
      refreshSummary();
      toast({ type: "info", title: "已标记为已完成" });
    } catch (err) {
      toast({ type: "info", title: "操作未完成", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const autoPausedCount = activeTasks.filter(
    (t) => t.status === "paused" && ["model_unavailable", "model_offline", "low_memory"].includes(t.pause_reason)
  ).length;
  const showModelBanner =
    !bannerDismissed &&
    (autoPausedCount > 0 ||
      (Boolean(modelStatus && !modelStatus.model_installed && modelStatus.provider === "llama_cpp") &&
        (summary?.all || 0) > 0 &&
        (view === "all" || view === "uncategorized")));

  const isTrash = view === "trash";

  const moveMenuItems = (close: () => void, onMove: (fid: string | null) => void) => (
    <div className="max-h-52 overflow-y-auto">
      <div className="px-2.5 pt-1.5 pb-1 text-xs font-medium text-muted text-left">移动到文件夹</div>
      {(summary?.folders || []).map((f) => (
        <MenuItem key={f.id} onClick={() => { close(); onMove(f.id); }}>
          {f.name}
        </MenuItem>
      ))}
      {summary && summary.folders.length === 0 && (
        <div className="px-2.5 py-1.5 text-xs text-muted">暂无文件夹，可先新建</div>
      )}
      <MenuItem onClick={() => { close(); onMove(null); }}>移出文件夹（未分类）</MenuItem>
    </div>
  );

  return (
    <div className="flex flex-col h-full min-h-0 bg-surface">
      {/* Top header */}
      <header className="border-b border-border bg-surface px-4 sm:px-6 pt-5 pb-4 space-y-3.5 shrink-0">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-baseline gap-2.5">
              <h1 className="text-[22px] font-semibold text-ink tracking-tight leading-tight">{titleMap[view] || "文献资料库"}</h1>
              <span className="text-xs text-muted tabular-nums">{isAllBrowse ? (summary?.all ?? total) : total} 篇</span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button variant="default" onClick={() => setUploadOpen(true)}>
              <Upload className="h-4 w-4" />
              上传 PDF
            </Button>
          </div>
        </div>

        {/* Search, filter, sort bar */}
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative w-full sm:w-auto flex-1 min-w-[180px]">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted pointer-events-none" />
            <input
              ref={searchInputRef}
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="搜索标题、原始文件名、作者、备注或 DOI…（按 / 快速聚焦）"
              aria-label="全局搜索文献"
              className="h-9 w-full rounded-[7px] border border-border-strong bg-surface-subtle/70 pl-9 pr-8 text-[13px] text-ink placeholder:text-muted transition-colors hover:border-accent-border focus:bg-surface focus:outline-none focus:border-accent focus:shadow-focus"
            />
            {searchInput && (
              <button
                type="button"
                aria-label="清除搜索"
                onClick={() => setSearchInput("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-muted hover:text-ink"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>

          <Select
            value={statusFilter}
            onChange={(e) => { setStatusFilter(e.target.value); setPageIndex(0); }}
            aria-label="筛选翻译状态"
            className="h-9 text-xs"
          >
            <option value="all">全部状态</option>
            <option value="not_started">未开始</option>
            <option value="parsing">解析中</option>
            <option value="translating">翻译中</option>
            <option value="paused">已暂停</option>
            <option value="completed">已完成</option>
            <option value="needs_review">待确认</option>
          </Select>

          {isRecentView ? (
            <span className="text-xs text-muted px-1">按最近阅读时间排列</span>
          ) : (
            <>
              <Select
                value={sortBy}
                onChange={(e) => { setSortBy(e.target.value); setPageIndex(0); }}
                aria-label="排序方式"
                className="h-9 text-xs shrink-0"
              >
                <option value="created_at">按创建时间</option>
                <option value="name">按名称</option>
                <option value="last_read_at">按最近阅读</option>
                <option value="progress">按翻译进度</option>
              </Select>

              <Button
                variant="outline"
                size="sm"
                className="h-9 shrink-0"
                onClick={() => setSortOrder((o) => (o === "asc" ? "desc" : "asc"))}
                title="切换升序/降序"
              >
                {sortOrder === "asc" ? "升序 ↑" : "降序 ↓"}
              </Button>
            </>
          )}
        </div>

        {showModelBanner && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-border bg-surface-subtle px-3.5 py-2.5 text-xs">
            <div className="flex items-center gap-2 text-ink">
              <Info className="h-4 w-4 text-accent shrink-0" />
              <span>
                {modelStatus && !modelStatus.model_installed && modelStatus.provider === "llama_cpp"
                  ? "本地翻译模型尚未安装。你可以正常整理和阅读文献原文；安装模型后会自动开始翻译。"
                  : `${autoPausedCount} 个翻译任务正在等待本地模型恢复。已翻译内容可正常阅读。`}
              </span>
            </div>
            <div className="flex items-center gap-2">
              {modelStatus?.model_installed && (
                <Button size="xs" variant="default" loading={modelBusyAction === "start"} onClick={startModel}>
                  启动模型
                </Button>
              )}
              <Button size="xs" variant="outline" onClick={() => setOnboardingOpen(true)}>
                模型安装与引导
              </Button>
              <button type="button" aria-label="隐藏提示" onClick={() => setBannerDismissed(true)} className="p-1 text-muted hover:text-ink">
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}

        {/* Batch selection bar */}
        {selected.size > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-accent-border bg-accent-soft px-3.5 py-2 text-xs">
            <div className="flex items-center gap-2">
              <CheckSquare className="h-4 w-4 text-accent" />
              <span className="font-medium text-ink">已选择 {selected.size} 篇</span>
              <button type="button" onClick={() => setSelected(new Set())} className="text-secondary hover:text-ink underline-offset-2 hover:underline ml-1">
                取消选择
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {!isTrash ? (
                <>
                  <Menu
                    label="批量移动到文件夹"
                    align="right"
                    trigger={({ toggle }) => (
                      <Button size="xs" variant="outline" onClick={toggle}>
                        <FolderInput className="h-3.5 w-3.5" />
                        移动到…
                      </Button>
                    )}
                  >
                    {(close) => moveMenuItems(close, (fid) => handleBatch(fid ? "move" : "uncategorize", { folder_id: fid }))}
                  </Menu>
                  <Button size="xs" variant="outline" loading={busyBatch} onClick={() => handleBatch("uncategorize")}>
                    移出文件夹
                  </Button>
                  <Button
                    size="xs"
                    variant="danger-outline"
                    onClick={() =>
                      handleBatch("trash", {
                        confirmTitle: `将 ${selected.size} 篇文献移入回收站？`,
                        confirmDesc: "原始 PDF、译文和人工修改都会保留，之后可随时从回收站恢复。",
                      })
                    }
                  >
                    <Trash2 className="h-3 w-3" />
                    移入回收站
                  </Button>
                </>
              ) : (
                <>
                  <Button size="xs" variant="default" loading={busyBatch} onClick={() => handleBatch("restore")}>
                    <RotateCcw className="h-3 w-3" />
                    批量恢复
                  </Button>
                  <Button
                    size="xs"
                    variant="danger"
                    onClick={() =>
                      handleBatch("delete_permanently", {
                        confirmTitle: `永久删除 ${selected.size} 篇文献？`,
                        confirmDesc: "将彻底删除这些文献的本地原始 PDF、全部译文和人工修改历史，无法撤销。",
                        requireCheckbox: "我确认永久删除所选文献的全部数据",
                      })
                    }
                  >
                    彻底删除
                  </Button>
                </>
              )}
            </div>
          </div>
        )}
      </header>

      {/* List area */}
      <div className="flex-1 overflow-auto bg-surface">
        {loading && items.length === 0 ? (
          <div className="p-6 space-y-3" aria-label="正在加载文献">
            {[1, 2, 3, 4].map((n) => (
              <div key={n} className="h-16 rounded-lg bg-surface animate-pulse-soft border border-border" />
            ))}
          </div>
        ) : items.length === 0 && inlineFolders.length === 0 ? (
          <EmptyState
            icon={isTrash ? <Trash2 className="h-6 w-6" /> : search ? <Search className="h-6 w-6" /> : <BookOpen className="h-7 w-7" />}
            title={
              allInFoldersOnly
                ? "所有文献都已归入文件夹"
                : search
                ? `没有找到匹配“${search}”的文献`
                : isTrash
                ? "回收站是空的"
                : view === "recent"
                ? "还没有阅读记录"
                : view === "folder"
                ? "这个文件夹还没有文献"
                : "开始你的本地学术双语阅读"
            }
            description={
              allInFoldersOnly
                ? "外层只展示未分类文献；你可以点击左侧或上方文件夹查看其中的文献，或搜索标题。"
                : search
                ? "尝试缩短关键词，或清除搜索查看全部文献。"
                : isTrash
                ? "移入回收站的文献会显示在这里，随时可以恢复。"
                : "拖入英文 PDF 即可自动解析并逐页翻译。所有文档、译文和校订记录都保存在本地。"
            }
            actions={
              search ? (
                <Button variant="outline" onClick={() => setSearchInput("")}>清除搜索</Button>
              ) : isTrash ? undefined : (
                <>
                  <Button variant="default" onClick={() => setUploadOpen(true)}>
                    <Upload className="h-4 w-4" />
                    上传 PDF 文献
                  </Button>
                  <Button variant="outline" onClick={() => setOnboardingOpen(true)}>
                    本地模型状态与引导
                  </Button>
                </>
              )
            }
          />
        ) : (
          <div className={`transition-opacity ${loading ? "opacity-60" : "opacity-100"}`}>
            <table className="w-full table-fixed text-left border-collapse" role="grid" aria-label="文献列表">
              <thead>
                <tr className="border-b border-border text-xs text-muted font-medium bg-surface-subtle sticky top-0 z-10">
                  <th className="py-3 pl-4 sm:pl-6 pr-0.5 w-9 sm:w-11">
                    <input
                      ref={selectAllRef}
                      type="checkbox"
                      checked={allPageSelected}
                      onChange={() => {
                        if (allPageSelected) {
                          setSelected((prev) => {
                            const next = new Set(prev);
                            pageIds.forEach((id) => next.delete(id));
                            return next;
                          });
                        } else {
                          setSelected((prev) => new Set([...prev, ...pageIds]));
                        }
                      }}
                      aria-label="选择本页全部文献"
                    />
                  </th>
                  <th className="py-3 pr-2 sm:pr-4 font-medium">
                    <button
                      type="button"
                      onClick={handleTitleHeaderSort}
                      aria-label="按标题排序"
                      className="inline-flex items-center gap-1.5 font-medium text-muted hover:text-ink transition-colors"
                    >
                      <span>文献</span>
                      {sortBy === "name" ? (
                        sortOrder === "asc" ? <ArrowUp className="h-3 w-3 text-accent" /> : <ArrowDown className="h-3 w-3 text-accent" />
                      ) : (
                        <ArrowUpDown className="h-3 w-3 opacity-60" />
                      )}
                    </button>
                  </th>
                  <th className="py-3 px-3 font-medium w-20 sm:w-24 hidden sm:table-cell">页数</th>
                  <th className="py-3 px-1.5 sm:px-3 font-medium w-24 sm:w-48 leading-tight">翻译进度与状态</th>
                  <th className="py-3 px-3 font-medium w-28 xl:w-32 hidden lg:table-cell">{timeColLabel}</th>
                  <th className="py-3 pl-0 pr-4 sm:pr-6 w-12 sm:w-14 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {inlineFolders.map((f) => (
                  <tr
                    key={`folder-${f.id}`}
                    onClick={() => navigate(`/?view=folder&folder_id=${f.id}`)}
                    tabIndex={0}
                    aria-label={`打开文件夹 ${f.name}`}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && e.target === e.currentTarget) {
                        e.preventDefault();
                        navigate(`/?view=folder&folder_id=${f.id}`);
                      }
                    }}
                    className="group cursor-pointer border-b border-border bg-surface hover:bg-surface-subtle transition-colors focus:outline-none focus-visible:bg-accent-soft/40"
                  >
                    <td className="py-3 pl-4 sm:pl-6 pr-0.5" aria-hidden="true" />
                    <td className="py-3.5 pr-2 sm:pr-4">
                      <div className="flex items-center gap-2 sm:gap-3 min-w-0">
                        <div className="flex h-9 w-8 sm:h-10 sm:w-9 shrink-0 items-center justify-center rounded-[8px] bg-[#e8f1ff] dark:bg-[#1b2e4c] text-[#2f7cf6] dark:text-[#6aa6ff]" data-testid="folder-icon-tile">
                          <Folder className="h-[18px] w-[18px]" strokeWidth={1.8} fill="currentColor" fillOpacity={0.2} />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="font-semibold text-[15px] text-ink leading-snug truncate group-hover:text-accent transition-colors" title={f.name}>
                            {f.name}
                          </div>
                          <div className="mt-1 text-xs text-muted">文件夹 · 点击查看其中文献</div>
                        </div>
                      </div>
                    </td>
                    <td className="py-3 px-3 text-xs text-secondary tabular-nums hidden sm:table-cell">{f.document_count ?? 0} 篇</td>
                    <td className="py-3 px-1.5 sm:px-3 text-xs text-muted">
                      <span>-</span>
                    </td>
                    <td className="py-3 px-3 text-xs text-muted hidden lg:table-cell">—</td>
                    <td className="py-3 pl-0 pr-4 sm:pr-6 text-right" onClick={(e) => e.stopPropagation()}>
                      <Menu
                        label={`文件夹 ${f.name} 操作`}
                        trigger={({ toggle }) => (
                          <Button size="icon-sm" variant="ghost" aria-label={`文件夹操作 ${f.name}`} onClick={toggle}>
                            <MoreHorizontal className="h-4 w-4" />
                          </Button>
                        )}
                      >
                        {(close) => (
                          <>
                            <MenuItem onClick={() => { close(); navigate(`/?view=folder&folder_id=${f.id}`); }}>打开文件夹</MenuItem>
                            <MenuItem onClick={() => { close(); handleRenameFolderRow(f.id, f.name); }}>重命名文件夹</MenuItem>
                            <div className="my-1 border-t border-border" />
                            <MenuItem danger icon={<Trash2 />} onClick={() => { close(); handleDeleteFolderRow(f); }}>删除文件夹</MenuItem>
                          </>
                        )}
                      </Menu>
                    </td>
                  </tr>
                ))}
                {items.map((doc) => {
                  const st = documentStatusInfo(doc);
                  const scannedOnly =
                    doc.parse_status === "ready" && (doc.status === "needs_review" || doc.status === "failed") && doc.total_sentences === 0 && Boolean(doc.error_message?.includes("扫描"));
                  const inProgress = isDocumentInProgress(doc);
                  const isSel = selected.has(doc.id);
                  return (
                    <tr
                      key={doc.id}
                      onClick={() => { if (!isTrash) navigate(`/reader/${doc.id}`); }}
                      onDoubleClick={() => setDetailsDocId(doc.id)}
                      tabIndex={0}
                      aria-label={`文献 ${doc.title}`}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && e.target === e.currentTarget && !isTrash) {
                          e.preventDefault();
                          navigate(`/reader/${doc.id}`);
                        }
                      }}
                      className={`group border-b border-border transition-colors focus:outline-none focus-visible:bg-accent-soft/40 ${isTrash ? "" : "cursor-pointer"} ${
                        isSel ? "bg-accent-soft/50" : "bg-surface hover:bg-surface-subtle"
                      }`}
                    >
                      <td className="py-3 pl-4 sm:pl-6 pr-0.5" onClick={(e) => e.stopPropagation()}>
                        <input
                          type="checkbox"
                          checked={isSel}
                          onChange={() => toggleOne(doc.id)}
                          aria-label={`选择文献 ${doc.title}`}
                        />
                      </td>
                      <td className="py-3.5 pr-1.5 sm:pr-4">
                        <div className="flex items-start gap-2 sm:gap-3 min-w-0">
                          <div className="mt-0.5 flex h-9 w-8 sm:h-10 sm:w-9 shrink-0 items-center justify-center rounded-[8px] bg-[#fdeeee] dark:bg-[#3a2226] text-[#dc3d43] dark:text-[#ff757b]" data-testid="pdf-icon-tile">
                            <FileText className="h-[18px] w-[18px]" strokeWidth={1.8} />
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="text-[14.5px] sm:text-[15px] font-semibold text-ink leading-snug tracking-[-0.01em] line-clamp-2 break-anywhere group-hover:text-accent transition-colors" title={doc.title}>
                              {doc.title}
                            </div>
                            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                              <span className="text-secondary">{doc.folder_name || "未分类"}</span>
                              {view !== "folder" && doc.original_filename.toLowerCase() !== doc.title.toLowerCase() && (
                                <span className="truncate max-w-[240px]" title={doc.original_filename}>{doc.original_filename}</span>
                              )}
                              {doc.authors && <span className="truncate max-w-[200px]" title={doc.authors}>{doc.authors}</span>}
                            </div>
                            {/* 失败原因与日志统一放在 设置 → 高级 中查看，列表行不显示任何红色或醒目提示 */}
                          </div>
                        </div>
                      </td>
                      <td className="py-3 px-3 text-xs text-secondary hidden sm:table-cell">
                        {doc.parse_status === "pending" || doc.parse_status === "parsing" ? "解析中…" : `${doc.page_count} 页`}
                      </td>
                      <td className="py-3 px-1.5 sm:px-3" onClick={(e) => e.stopPropagation()} data-testid={`status-cell-${doc.id}`}>
                        <div className="flex items-center gap-2">
                          {scannedOnly ? (
                            <Badge tone="neutral" className="whitespace-normal sm:whitespace-nowrap leading-tight" title={doc.error_message || "扫描版缺少文本层"}>扫描版不支持 OCR</Badge>
                          ) : st.label === "待确认" && view !== "trash" ? (
                            <button
                              type="button"
                              data-testid={`needs-review-badge-${doc.id}`}
                              aria-label={`将 ${doc.title} 确认为已完成`}
                              title="句级覆盖率低于 90%，待你确认。点击可确认视为已完成；重试失败页在右侧更多菜单中。"
                              onClick={() => handleConfirmComplete(doc)}
                              className="inline-flex items-center rounded-[5px] px-2 py-0.5 text-[11px] font-medium leading-4 whitespace-nowrap bg-surface-subtle text-secondary border border-border hover:bg-surface-hover hover:text-ink"
                            >
                              待确认
                            </button>
                          ) : (
                            <Badge tone="neutral">
                              {st.label === "翻译中" && <RefreshCw className="h-2.5 w-2.5 animate-spin text-secondary" />}
                              {st.label}
                            </Badge>
                          )}
                          {doc.status === "paused" && !isTrash && (
                            <button
                              type="button"
                              onClick={() => handleTaskAction(doc, "resume")}
                              className="text-[11px] text-secondary hover:underline"
                            >
                              继续
                            </button>
                          )}
                        </div>
                        {inProgress && view !== "trash" ? (
                          <div className="mt-1.5 flex items-center gap-2" data-testid={`row-page-progress-${doc.id}`}>
                            <ProgressBar
                              value={doc.progress}
                              indeterminate={doc.parse_status === "pending" || doc.parse_status === "parsing"}
                              tone="accent"
                              className="w-10 sm:w-28"
                            />
                            <span className="text-[10px] sm:text-[11px] text-secondary tabular-nums whitespace-nowrap">
                              {doc.parse_status === "ready" ? `${doc.completed_pages}/${doc.page_count} 页` : "—"}
                            </span>
                          </div>
                        ) : null}
                      </td>
                      <td
                        className="py-3 px-3 text-xs text-secondary tabular-nums hidden lg:table-cell"
                        title={`创建时间：${formatFullDateTime(doc.created_at)}${doc.last_read_at ? `\n最近阅读：${formatFullDateTime(doc.last_read_at)}` : ""}`}
                      >
                        {showLastReadCol ? (
                          doc.last_read_at ? formatRelativeTime(doc.last_read_at) : <span className="text-muted">从未阅读</span>
                        ) : (
                          formatRelativeTime(doc.created_at)
                        )}
                      </td>
                      <td className="py-3 pl-0 pr-4 sm:pr-6 text-right" onClick={(e) => e.stopPropagation()}>
                        {isTrash ? (
                          <div className="flex items-center justify-end gap-1">
                            <Button size="icon-sm" variant="ghost" title="恢复文献" aria-label={`恢复 ${doc.title}`} onClick={() => api.restoreDocument(doc.id).then(() => { fetchList(true); refreshSummary(); })}>
                              <RotateCcw className="h-3.5 w-3.5" />
                            </Button>
                            <Button size="icon-sm" variant="ghost" title="永久删除" aria-label={`永久删除 ${doc.title}`} onClick={() => handlePermanentDelete(doc)} className="hover:text-ink">
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        ) : (
                          <Menu
                            label={`文献 ${doc.title} 操作`}
                            widthClass="w-64"
                            trigger={({ toggle }) => (
                              <Button size="icon-sm" variant="ghost" aria-label={`更多操作 ${doc.title}`} onClick={toggle}>
                                <MoreHorizontal className="h-4 w-4" />
                              </Button>
                            )}
                          >
                            {(close) => (
                              <>
                                <div
                                  className="mx-1 mb-1.5 rounded-[7px] border border-border bg-surface-subtle px-2.5 py-2 space-y-1 text-xs text-secondary"
                                  data-testid={`menu-page-progress-${doc.id}`}
                                >
                                  <div className="font-medium text-ink tabular-nums" data-testid={`menu-completed-pages-${doc.id}`}>
                                    已翻译 {doc.completed_pages}/{doc.page_count} 页
                                  </div>
                                  <div className="text-[11px] tabular-nums">
                                    句级覆盖率 {doc.sentence_coverage != null ? doc.sentence_coverage : (doc.total_sentences ? Math.round((doc.translated_sentences * 1000) / doc.total_sentences) / 10 : 100)}%
                                    （{doc.translated_sentences}/{doc.total_sentences} 句）
                                  </div>
                                </div>
                                <MenuItem
                                  icon={<RefreshCw />}
                                  disabled={doc.status === "translating"}
                                  onClick={() => { close(); handleTaskAction(doc, "retry"); }}
                                >
                                  重试失败页
                                </MenuItem>
                                {doc.status === "needs_review" && (
                                  <MenuItem icon={<CheckSquare />} onClick={() => { close(); handleConfirmComplete(doc); }}>
                                    确认视为已完成
                                  </MenuItem>
                                )}
                                <div className="my-1 border-t border-border" />
                                <MenuItem onClick={() => { close(); navigate(`/reader/${doc.id}`); }}>打开阅读</MenuItem>
                                <MenuItem onClick={() => { close(); setDetailsDocId(doc.id); }}>文献详情与阅读记录</MenuItem>
                                <MenuItem onClick={() => { close(); handleRenameDoc(doc); }}>重命名标题</MenuItem>
                                {doc.status === "translating" && (
                                  <MenuItem icon={<Pause />} onClick={() => { close(); handleTaskAction(doc, "pause"); }}>暂停翻译</MenuItem>
                                )}
                                {doc.status === "paused" && (
                                  <MenuItem icon={<Play />} onClick={() => { close(); handleTaskAction(doc, "resume"); }}>继续翻译</MenuItem>
                                )}
                                <div className="my-1 border-t border-border" />
                                {moveMenuItems(close, (fid) => handleMoveOne(doc, fid))}
                                <div className="my-1 border-t border-border" />
                                <MenuItem danger icon={<Trash2 />} onClick={() => { close(); handleTrashOne(doc); }}>移入回收站</MenuItem>
                              </>
                            )}
                          </Menu>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Pagination */}
      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between border-t border-border bg-surface px-6 py-3 text-xs text-secondary shrink-0">
          <span className="flex items-center gap-3 tabular-nums"><span>共 {total} 篇</span><span className="text-muted">第 {pageIndex + 1} / {totalPages} 页</span></span>
          <div className="flex items-center gap-2">
            <Button size="sm" variant="outline" disabled={pageIndex === 0} onClick={() => setPageIndex((p) => Math.max(0, p - 1))}>
              <ChevronLeft className="h-3.5 w-3.5" />
              上一页
            </Button>
            <Button size="sm" variant="outline" disabled={pageIndex >= totalPages - 1} onClick={() => setPageIndex((p) => p + 1)}>
              下一页
              <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      )}

      <UploadDialog open={uploadOpen} onClose={() => setUploadOpen(false)} initialFolderId={view === "folder" ? folderIdParam || null : null} />
      <DocumentDetailsDrawer docId={detailsDocId} onClose={() => setDetailsDocId(null)} onChanged={() => fetchList(true)} />
    </div>
  );
}
