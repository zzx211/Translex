import * as React from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  BookOpen,
  CheckCircle2,
  Clock,
  Folder,
  FolderOpen,
  Layers,
  Loader2,
  MoreHorizontal,
  Plus,
  Settings2,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { useApp } from "../context/AppContext";
import { api, ApiError } from "../lib/api";
import { formatBytes } from "../lib/format";
import { Menu, MenuItem, ProgressBar } from "./ui/primitives";
import { useConfirm, usePrompt } from "./ui/modals";
import { useToast } from "./ui/toast";

export function Shell({ children }: { children: React.ReactNode }) {
  const {
    summary,
    refreshSummary,
    modelStatus,
    settings,
    appInfo,
    sseConnected,
    maintenanceReason,
    uploadItems,
    clearFinishedUploads,
    cancelUpload,
    enqueueFiles,
  } = useApp();
  const location = useLocation();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const confirm = useConfirm();
  const prompt = usePrompt();
  const { toast } = useToast();

  const [dragActive, setDragActive] = React.useState(false);
  const dragDepth = React.useRef(0);
  const [sidebarOpenMobile, setSidebarOpenMobile] = React.useState(false);

  const isSettingsRoute = location.pathname === "/settings";
  const view = isSettingsRoute ? "settings" : params.get("view") || "all";
  const folderIdParam = params.get("folder_id");
  const initialUploadFolder = view === "folder" && folderIdParam ? folderIdParam : null;

  // Global drag-and-drop PDF import.
  React.useEffect(() => {
    const hasFiles = (e: DragEvent) => Array.from(e.dataTransfer?.types || []).includes("Files");
    const onEnter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth.current += 1;
      setDragActive(true);
    };
    const onOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    };
    const onLeave = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (dragDepth.current === 0) setDragActive(false);
    };
    const onDrop = (e: DragEvent) => {
      e.preventDefault();
      dragDepth.current = 0;
      setDragActive(false);
      const files = Array.from(e.dataTransfer?.files || []);
      if (files.length) enqueueFiles(files, initialUploadFolder);
    };
    window.addEventListener("dragenter", onEnter);
    window.addEventListener("dragover", onOver);
    window.addEventListener("dragleave", onLeave);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("dragenter", onEnter);
      window.removeEventListener("dragover", onOver);
      window.removeEventListener("dragleave", onLeave);
      window.removeEventListener("drop", onDrop);
    };
  }, [enqueueFiles, initialUploadFolder]);

  const handleCreateFolder = async () => {
    const name = await prompt({ title: "新建文件夹", placeholder: "例如：深度学习、组会论文、博士阶段", maxLength: 80 });
    if (!name) return;
    try {
      const f = (await api.createFolder(name)) as { id: string };
      await refreshSummary();
      navigate(`/?view=folder&folder_id=${f.id}`);
    } catch (err) {
      toast({
        type: "error",
        title: "创建文件夹失败",
        description: err instanceof ApiError ? err.message : "名称可能重复。",
      });
    }
  };

  const handleRenameFolder = async (id: string, oldName: string) => {
    const name = await prompt({ title: "重命名文件夹", defaultValue: oldName, maxLength: 80 });
    if (!name || name === oldName) return;
    try {
      await api.updateFolder(id, name);
      await refreshSummary();
      toast({ type: "success", title: "文件夹已重命名" });
    } catch (err) {
      toast({
        type: "error",
        title: "重命名失败",
        description: err instanceof ApiError ? err.message : undefined,
      });
    }
  };

  const handleDeleteFolder = async (id: string, name: string, count: number) => {
    const ok = await confirm({
      title: `删除文件夹“${name}”？`,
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
      await api.deleteFolder(id);
      await refreshSummary();
      if (view === "folder" && folderIdParam === id) navigate("/?view=uncategorized");
      toast({ type: "success", title: "文件夹已删除", description: "其中的文献已移至未分类文献。" });
    } catch (err) {
      toast({ type: "error", title: "删除失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const handleMoveFolderOrder = async (id: string, delta: number) => {
    const folders = summary?.folders || [];
    const idx = folders.findIndex((f) => f.id === id);
    const swap = idx + delta;
    if (idx < 0 || swap < 0 || swap >= folders.length) return;
    const ids = folders.map((f) => f.id);
    [ids[idx], ids[swap]] = [ids[swap], ids[idx]];
    try {
      await api.reorderFolders(ids);
      await refreshSummary();
    } catch (err) {
      toast({ type: "error", title: "调整顺序失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const navItem = (
    href: string,
    label: string,
    active: boolean,
    icon: React.ReactNode,
    count?: number
  ) => (
    <Link
      to={href}
      aria-current={active ? "page" : undefined}
      onClick={() => setSidebarOpenMobile(false)}
      className={`flex items-center justify-between gap-2 rounded-[7px] px-2.5 py-2 text-[13px] font-medium transition-colors ${
        active ? "bg-accent-soft text-ink" : "text-secondary hover:bg-surface-hover/70 hover:text-ink"
      }`}
    >
      <span className="flex items-center gap-2 min-w-0 truncate">
        {icon}
        <span className="truncate">{label}</span>
      </span>
      {typeof count === "number" && count > 0 && (
        <span
          className={`inline-flex h-5 min-w-[20px] shrink-0 items-center justify-center rounded-full px-1.5 text-[11px] font-medium leading-none tabular-nums ${
            active ? "bg-surface text-ink shadow-[0_1px_2px_rgba(20,30,45,0.08)]" : "bg-surface-hover text-secondary"
          }`}
        >
          {count}
        </span>
      )}
    </Link>
  );

  const isExternalProvider = modelStatus?.provider === "external_api";
  const modelRunning = modelStatus?.state === "running" && modelStatus?.server_running;
  let providerOk = false;
  let providerDetail = "";
  if (!modelStatus) {
    providerDetail = "正在检测翻译模型状态…";
  } else if (isExternalProvider) {
    providerOk = Boolean(modelStatus.external_api?.reachable && modelStatus.external_api?.model_present !== false);
    providerDetail = providerOk
      ? `第三方 API 已连接（${modelStatus.external_api?.model || modelStatus.model_name}）`
      : `第三方 API 未连接${modelStatus.external_api?.detail ? `：${modelStatus.external_api.detail}` : ""}`;
  } else if (modelStatus.provider === "ct2_nmt") {
    providerOk = Boolean(modelStatus.nmt_installed || modelStatus.nmt?.installed || modelStatus.state === "running");
    providerDetail = providerOk ? "CTranslate2 + OPUS-MT 本地机翻已就绪" : "本地机翻模型未下载（首次翻译将自动下载）";
  } else if (modelStatus.provider === "ollama") {
    providerOk = Boolean(modelStatus.server_reachable);
    providerDetail = providerOk ? "Ollama 服务正常" : "Ollama 服务未连接";
  } else {
    providerOk = Boolean(modelRunning);
    providerDetail = providerOk ? "本地翻译模型运行中" : "本地翻译模型未运行";
  }
  const statusNormal = Boolean(sseConnected && providerOk);
  const [tipPos, setTipPos] = React.useState<{ left: number; bottom: number; maxHeight: number } | null>(null);
  const openStatusTip = (e: React.SyntheticEvent<HTMLElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const vw = window.innerWidth || 1024;
    const vh = window.innerHeight || 800;
    const width = 252;
    const left = Math.min(Math.max(8, rect.left - 150), Math.max(8, vw - width - 8));
    const bottom = Math.max(8, vh - rect.top + 8);
    const maxHeight = Math.max(80, rect.top - 16);
    setTipPos({ left, bottom, maxHeight });
  };
  React.useEffect(() => {
    setTipPos(null);
  }, [isSettingsRoute]);

  const sidebarContent = (
    <div className="flex h-full flex-col bg-surface-subtle border-r border-border w-[208px] shrink-0">
      <div className="px-4 pt-5 pb-4 flex items-center gap-3">
        <div className="h-10 w-10 rounded-[11px] bg-[#5f7d99] dark:bg-[#47637e] text-white flex items-center justify-center shrink-0 shadow-sm" data-testid="brand-logo">
          <BookOpen className="h-5 w-5" strokeWidth={1.9} />
        </div>
        <div className="min-w-0 text-[17px] font-semibold text-ink tracking-tight leading-6 whitespace-nowrap">Translex</div>
      </div>

      <nav className="flex-1 overflow-y-auto px-2.5 pb-3" aria-label="资料库导航">
        <div className="space-y-0.5">
          {navItem("/?view=all", "全部文献", view === "all" || (location.pathname === "/" && !params.get("view")), <Layers className="h-4 w-4 shrink-0" />, summary?.all)}
          {navItem("/?view=recent", "最近阅读", view === "recent", <Clock className="h-4 w-4 shrink-0" />, summary?.recent)}
          {navItem("/?view=uncategorized", "未分类文献", view === "uncategorized", <FolderOpen className="h-4 w-4 shrink-0" />, summary?.uncategorized)}
        </div>

        <div className="mx-2 my-3 border-t border-dashed border-[#b8c5d2] dark:border-slate-600" aria-hidden="true" />

        <div className="pb-1 px-2.5 flex items-center justify-between">
          <span className="text-xs font-medium text-muted">我的文件夹</span>
          <button
            type="button"
            onClick={handleCreateFolder}
            aria-label="新建文件夹"
            title="新建文件夹"
            className="rounded-[6px] p-1 text-muted transition-colors hover:text-ink hover:bg-surface-hover focus-visible:outline-none focus-visible:shadow-focus"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="space-y-0.5">
        {(summary?.folders || []).map((f, idx, arr) => {
          const active = view === "folder" && folderIdParam === f.id;
          return (
            <div
              key={f.id}
              className={`group flex items-center rounded-[7px] pr-1 transition-colors ${
                active ? "bg-accent-soft text-ink" : "text-secondary hover:bg-surface-hover/70 hover:text-ink"
              }`}
            >
              <Link
                to={`/?view=folder&folder_id=${f.id}`}
                aria-current={active ? "page" : undefined}
                onClick={() => setSidebarOpenMobile(false)}
                className={`flex-1 min-w-0 flex items-center justify-between gap-2 px-2.5 py-2 text-[13px] font-medium ${
                  active ? "text-ink" : "text-secondary group-hover:text-ink"
                }`}
              >
                <span className="flex items-center gap-2 min-w-0 truncate">
                  <Folder className="h-4 w-4 shrink-0" />
                  <span className="truncate" title={f.name}>{f.name}</span>
                </span>
                <span
                  className={`inline-flex h-5 min-w-[20px] shrink-0 items-center justify-center rounded-full px-1.5 text-[11px] font-medium leading-none tabular-nums ${
                    active ? "bg-surface text-ink shadow-[0_1px_2px_rgba(20,30,45,0.08)]" : "bg-surface-hover text-secondary"
                  }`}
                >
                  {f.document_count ?? 0}
                </span>
              </Link>
              <Menu
                label={`文件夹 ${f.name} 操作`}
                trigger={({ toggle }) => (
                  <button
                    type="button"
                    aria-label={`文件夹 ${f.name} 更多操作`}
                    onClick={toggle}
                    className="rounded-[5px] p-1 text-muted opacity-60 group-hover:opacity-100 hover:text-ink hover:bg-surface-hover focus:opacity-100"
                  >
                    <MoreHorizontal className="h-3.5 w-3.5" />
                  </button>
                )}
              >
                {(close) => (
                  <>
                    <MenuItem onClick={() => { close(); handleRenameFolder(f.id, f.name); }}>重命名</MenuItem>
                    <MenuItem disabled={idx === 0} onClick={() => { close(); handleMoveFolderOrder(f.id, -1); }}>上移</MenuItem>
                    <MenuItem disabled={idx === arr.length - 1} onClick={() => { close(); handleMoveFolderOrder(f.id, 1); }}>下移</MenuItem>
                    <div className="my-1 border-t border-border" />
                    <MenuItem danger onClick={() => { close(); handleDeleteFolder(f.id, f.name, f.document_count || 0); }}>
                      删除文件夹
                    </MenuItem>
                  </>
                )}
              </Menu>
            </div>
          );
        })}
        {summary && summary.folders.length === 0 && (
          <div className="px-2.5 py-1.5 text-xs text-muted">点击 + 创建分类文件夹</div>
        )}
        </div>

        <div className="mx-2 my-3 border-t border-dashed border-[#b8c5d2] dark:border-slate-600" aria-hidden="true" />
        {navItem("/?view=trash", "回收站", view === "trash", <Trash2 className="h-4 w-4 shrink-0" />, summary?.trash)}
      </nav>

      {/* Bottom: settings entry + single health dot */}
      <div className="px-2.5 pt-1 pb-3">
        <div
          className={`flex items-center justify-between rounded-[7px] pr-1.5 transition-colors ${
            view === "settings" ? "bg-accent-soft text-ink" : "text-secondary hover:bg-surface-hover/70 hover:text-ink"
          }`}
        >
          <Link
            to="/settings"
            state={{ from: `${location.pathname}${location.search}${location.hash}` }}
            aria-current={view === "settings" ? "page" : undefined}
            onClick={() => setSidebarOpenMobile(false)}
            className="flex-1 flex items-center gap-2 px-2 py-2 text-[13px] font-medium"
          >
            <Settings2 className="h-4 w-4 shrink-0" />
            <span>设置</span>
          </Link>
          <button
            type="button"
            onClick={() => {
              setTipPos(null);
              const p = (modelStatus?.provider || (settings as any)?.model?.provider || "ct2_nmt") as string;
              const supportsLlama = (appInfo as any)?.supports_llama ?? true;
              const target = p === "external_api" ? "external" : p === "llama_cpp" && supportsLlama ? "llm" : "nmt";
              navigate(`/settings?tab=${target}`);
            }}
            onMouseEnter={openStatusTip}
            onMouseLeave={() => setTipPos(null)}
            onFocus={openStatusTip}
            onBlur={() => setTipPos(null)}
            aria-label={`服务与模型状态：${statusNormal ? "正常" : "异常"}`}
            data-testid="sidebar-health-dot"
            data-normal={statusNormal ? "true" : "false"}
            className="flex h-6 w-6 items-center justify-center rounded-full hover:bg-surface/80 focus-visible:outline-none focus-visible:shadow-focus"
          >
            <span className={`h-2.5 w-2.5 rounded-full ${statusNormal ? "bg-accent" : "bg-[#9aa5b1]"}`} />
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className={`h-screen w-screen flex overflow-hidden ${isSettingsRoute ? "bg-surface" : "bg-desk"}`}>
      {/* Mobile sidebar toggle */}
      {!isSettingsRoute && (
        <button
          type="button"
          aria-label="打开导航"
          onClick={() => setSidebarOpenMobile(true)}
          className="md:hidden fixed bottom-4 left-4 z-40 rounded-[8px] bg-surface border border-border-strong shadow-soft px-3.5 py-2.5 text-xs font-medium text-ink"
        >
          导航
        </button>
      )}

      {!isSettingsRoute && <aside className="hidden md:block h-full shrink-0">{sidebarContent}</aside>}
      {!isSettingsRoute && sidebarOpenMobile && (
        <div className="fixed inset-0 z-50 flex md:hidden" style={{ backgroundColor: "var(--backdrop)" }} onClick={() => setSidebarOpenMobile(false)}>
          <div onClick={(e) => e.stopPropagation()}>
            {sidebarContent}
          </div>
        </div>
      )}

      <main className="flex-1 min-w-0 h-full flex flex-col overflow-hidden relative">
        {maintenanceReason && (
          <div className="bg-surface-subtle text-ink border-b border-border px-4 py-2 text-xs font-medium flex items-center gap-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            数据维护中：{maintenanceReason}。完成后界面会自动恢复，请勿关闭页面。
          </div>
        )}
        {children}
      </main>

      {/* Global upload tray */}
      {uploadItems.length > 0 && (
        <div className={`fixed bottom-4 right-4 md:right-auto z-40 w-[min(90vw,340px)] rounded-[10px] border border-border-strong bg-surface shadow-modal overflow-hidden ${isSettingsRoute ? "md:left-4" : "md:left-[224px]"}`}>
          <div className="flex items-center justify-between px-3.5 py-2.5 border-b border-border bg-surface-subtle">
            <span className="text-xs font-semibold text-ink">
              导入与解析任务（{uploadItems.filter((u) => u.status === "uploading" || u.status === "parsing").length} 进行中）
            </span>
            <button type="button" onClick={clearFinishedUploads} className="text-[11px] text-secondary hover:text-ink">
              清除已完成
            </button>
          </div>
          <div className="max-h-56 overflow-y-auto divide-y divide-border">
            {uploadItems.slice(0, 8).map((u) => (
              <div key={u.id} className="px-3.5 py-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-medium text-ink" title={u.fileName}>{u.fileName}</span>
                  {u.status === "uploading" && (
                    <button
                      type="button"
                      aria-label={`取消上传 ${u.fileName}`}
                      onClick={() => cancelUpload(u.id)}
                      className="text-muted hover:text-ink shrink-0"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  )}
                  {u.status === "done" && <CheckCircle2 className="h-3.5 w-3.5 text-accent shrink-0" />}
                  {(u.status === "parsing") && <Loader2 className="h-3.5 w-3.5 animate-spin text-accent shrink-0" />}
                </div>
                <div className="mt-1 text-[11px] text-secondary">
                  {u.status === "uploading" && `正在上传 ${u.progress.toFixed(0)}%（${formatBytes(u.fileSize)}）`}
                  {u.status === "parsing" && "正在后台解析页面、段落与句子…"}
                  {u.status === "done" && "解析完成，已自动加入后台翻译队列"}
                  {u.status === "cancelled" && <span className="text-muted">已取消上传</span>}
                  {u.status === "error" && <span className="text-ink line-clamp-2" title={u.error}>{u.error}</span>}
                </div>
                {u.status === "uploading" && <ProgressBar value={u.progress} className="mt-1.5" />}
                {u.status === "parsing" && <ProgressBar value={40} indeterminate className="mt-1.5" />}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Status dot custom tooltip: anchored above dot, clamped to viewport so it never clips past bottom/top */}
      {tipPos && (
        <div
          role="tooltip"
          data-testid="sidebar-status-tooltip"
          className="fixed z-[120] w-[252px] rounded-[10px] border border-border bg-surface px-3.5 py-3 shadow-modal text-xs overflow-y-auto pointer-events-none"
          style={{ left: tipPos.left, bottom: tipPos.bottom, maxHeight: tipPos.maxHeight }}
        >
          <div className="flex items-center gap-2 font-semibold text-ink">
            <span className={`h-2 w-2 rounded-full shrink-0 ${statusNormal ? "bg-accent" : "bg-[#9aa5b1]"}`} />
            <span>{statusNormal ? "运行状态正常" : "服务未就绪"}</span>
          </div>
          <div className="mt-2 text-secondary">本地服务：{sseConnected ? "已连接" : "未连接（正在重连）"}</div>
          <div className="mt-1 text-secondary leading-relaxed break-words">{providerDetail}</div>
          {isExternalProvider && modelStatus?.external_api?.base_url && (
            <div className="mt-1.5 pt-1.5 border-t border-border/70 text-[11px] text-muted break-all">{modelStatus.external_api.base_url}</div>
          )}
        </div>
      )}

      {/* Full-window drop overlay */}
      {dragActive && (
        <div className="fixed inset-0 z-[95] bg-surface/85 backdrop-blur-sm flex items-center justify-center p-8 pointer-events-none">
          <div className="w-full max-w-lg rounded-[12px] border-2 border-dashed border-accent-border bg-surface p-12 text-center shadow-modal">
            <Upload className="h-8 w-8 text-accent mx-auto mb-4" strokeWidth={1.5} />
            <div className="text-xl font-semibold text-ink">松开鼠标即可导入 PDF</div>
            <div className="mt-1.5 text-sm text-secondary">
              将保存到 {initialUploadFolder ? "当前文件夹" : "未分类文献"}，导入后自动解析与后台翻译。
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
