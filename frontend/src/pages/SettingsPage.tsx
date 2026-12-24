import * as React from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  Cpu,
  Database,
  Download,
  ExternalLink,
  FolderOpen,
  HardDrive,
  Languages,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Square,
  Upload,
  X,
} from "lucide-react";
import { useApp } from "../context/AppContext";
import { api, ApiError } from "../lib/api";
import { formatBytes, formatFullDateTime } from "../lib/format";
import type { BackupItem, StorageInfo } from "../types";
import { Button } from "../components/ui/button";
import { Input, Select, Textarea, FieldLabel } from "../components/ui/input";
import { Badge, ProgressBar, Switch } from "../components/ui/primitives";
import { useConfirm } from "../components/ui/modals";
import { useToast } from "../components/ui/toast";

function NumberSetting({
  value,
  min,
  max,
  step = 1,
  onCommit,
  suffix,
  ariaLabel,
}: {
  value: number;
  min: number;
  max: number;
  step?: number;
  onCommit: (v: number) => void;
  suffix?: string;
  ariaLabel: string;
}) {
  const [local, setLocal] = React.useState(String(value));
  React.useEffect(() => setLocal(String(value)), [value]);
  const commit = () => {
    const n = Number(local);
    if (!Number.isFinite(n)) {
      setLocal(String(value));
      return;
    }
    const clamped = Math.max(min, Math.min(max, n));
    setLocal(String(clamped));
    if (clamped !== value) onCommit(clamped);
  };
  return (
    <div className="flex items-center gap-2">
      <Input
        type="number"
        value={local}
        min={min}
        max={max}
        step={step}
        aria-label={ariaLabel}
        onChange={(e) => setLocal(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }}
        className="w-28"
      />
      {suffix && <span className="text-xs text-secondary">{suffix}</span>}
    </div>
  );
}

function SectionBlock({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <section className="w-full">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-[15.5px] font-semibold text-ink tracking-tight leading-snug">{title}</h3>
          {description && <p className="mt-1 text-xs text-muted leading-relaxed">{description}</p>}
        </div>
        {actions && <div className="ml-auto flex items-center gap-2 shrink-0">{actions}</div>}
      </div>
      <div className="mt-4 border-t border-border" />
      {children && <div className="pt-1">{children}</div>}
    </section>
  );
}

function AdvancedBox({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <details>
      <summary className="cursor-pointer text-[15.5px] font-semibold text-ink select-none hover:text-accent">{label}</summary>
      <div className="mt-4 pt-5 border-t border-border space-y-4">{children}</div>
    </details>
  );
}

const SETTINGS_NAV = [
  { value: "model", label: "本地模型", icon: Cpu, keywords: "模型 llama api 第三方 接口 外部 下载 启动 停止 密钥 地址 ocr" },
  { value: "translation", label: "翻译偏好", icon: Languages, keywords: "翻译 术语 参考文献 提示词 批次 上下文 glossary" },
  { value: "reading", label: "阅读体验", icon: BookOpen, keywords: "阅读 字体 字号 主题 深色 浅色 缩放 布局" },
  { value: "data", label: "数据管理", icon: Database, keywords: "数据 备份 恢复 迁移 目录 存储 位置 导入" },
  { value: "advanced", label: "高级", icon: SlidersHorizontal, keywords: "高级 参数 日志 失败 超时 token 并发" },
];

export function SettingsPage() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [navQuery, setNavQuery] = React.useState("");
  const tabParam = params.get("tab") || "model";
  const tab = ["model", "translation", "reading", "data", "advanced"].includes(tabParam) ? tabParam : "model";

  const {
    settings,
    updateSettings,
    modelStatus,
    refreshModelStatus,
    startModel,
    stopModel,
    installModel,
    switchModel,
    testModel,
    cancelInstall,
    modelBusyAction,
    setOnboardingOpen,
  } = useApp();
  const confirm = useConfirm();
  const { toast } = useToast();

  const [termSource, setTermSource] = React.useState("");
  const [termTarget, setTermTarget] = React.useState("");
  const [globalTerms, setGlobalTerms] = React.useState<any[]>([]);
  const [termFilter, setTermFilter] = React.useState("");

  const [storage, setStorage] = React.useState<StorageInfo | null>(null);
  const [backups, setBackups] = React.useState<BackupItem[]>([]);
  const [backupBusy, setBackupBusy] = React.useState(false);
  const [restoreBusy, setRestoreBusy] = React.useState<string | null>(null);
  const [verifiedMsg, setVerifiedMsg] = React.useState<Record<string, string>>({});

  const [targetDir, setTargetDir] = React.useState("");
  const [includeModels, setIncludeModels] = React.useState(true);
  const [trashOld, setTrashOld] = React.useState(false);
  const [migrateBusy, setMigrateBusy] = React.useState(false);
  const [migrateResult, setMigrateResult] = React.useState<any>(null);
  const uploadBackupRef = React.useRef<HTMLInputElement>(null);

  const refreshGlossary = React.useCallback(async () => {
    try {
      const r = await api.glossary("global");
      setGlobalTerms(r.items || []);
    } catch {
      // ignore
    }
  }, []);

  const refreshData = React.useCallback(async () => {
    try {
      const [st, bk] = await Promise.all([api.storage(), api.backups()]);
      setStorage(st);
      setBackups(bk.items || []);
    } catch {
      // ignore transient
    }
  }, []);

  React.useEffect(() => {
    refreshModelStatus();
    refreshGlossary();
    refreshData();
  }, [tab, refreshModelStatus, refreshGlossary, refreshData]);

  const setTab = (v: string) => setParams({ tab: v }, { replace: true });

  const handleAddTerm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!termSource.trim() || !termTarget.trim()) return;
    try {
      await api.createTerm({ source_term: termSource, target_term: termTarget, scope: "global", confirmed: true });
      setTermSource("");
      setTermTarget("");
      refreshGlossary();
      toast({ type: "success", title: "术语已添加并确认" });
    } catch (err) {
      toast({ type: "error", title: "添加术语失败", description: err instanceof Error ? err.message : undefined });
    }
  };

  const handleCreateBackup = async () => {
    setBackupBusy(true);
    try {
      const res = await api.createBackup();
      toast({
        type: "success",
        title: "备份创建成功",
        description: `${res.document_count} 篇文献、${res.sentence_count} 个句子已备份并通过完整性校验（${formatBytes(res.size_bytes)}）。`,
      });
      await refreshData();
    } catch (err) {
      toast({
        type: "error",
        title: "备份失败",
        description: err instanceof ApiError ? err.message : "请检查磁盘空间。",
        durationMs: 10000,
      });
    } finally {
      setBackupBusy(false);
    }
  };

  const handleRestoreBackup = async (b: BackupItem) => {
    const ok = await confirm({
      title: "从此备份恢复数据？",
      description: (
        <div className="space-y-2 text-xs leading-relaxed">
          <p>备份文件：<code className="text-ink">{b.filename}</code></p>
          <p>
            恢复会先完整校验压缩包哈希与数据库完整性，并<strong className="text-ink">自动为当前数据创建一份安全备份</strong>。
            随后用备份内容还原文献库、译文、人工修改、术语与设置。还原期间后台翻译短暂暂停。
          </p>
          <p>如果恢复过程中出现异常，应用会自动回滚到当前数据。</p>
        </div>
      ),
      confirmText: "校验并恢复",
    });
    if (!ok) return;
    setRestoreBusy(b.filename);
    try {
      const res = await api.restoreBackup(b.filename);
      toast({ type: "success", title: "数据恢复成功", description: res.message });
      await refreshData();
      await refreshGlossary();
    } catch (err) {
      toast({
        type: "error",
        title: "恢复未完成",
        description: err instanceof ApiError ? err.message : undefined,
        durationMs: 12000,
      });
    } finally {
      setRestoreBusy(null);
    }
  };

  const handleUploadRestore = async (file: File) => {
    const ok = await confirm({
      title: "从电脑上的备份文件恢复？",
      description: `已选择文件：${file.name}（${formatBytes(file.size)}）。上传后应用会先进行 SHA-256 与数据库完整性校验，全部通过且自动备份当前数据后才会切换恢复；损坏或不兼容的备份会被直接拒绝，不影响当前数据。`,
      confirmText: "上传并安全恢复",
    });
    if (!ok) return;
    setRestoreBusy("upload");
    try {
      const res = await api.uploadRestoreBackup(file);
      toast({ type: "success", title: "备份恢复成功", description: res.message });
      await refreshData();
    } catch (err) {
      toast({
        type: "error",
        title: "备份恢复失败",
        description: err instanceof ApiError ? err.message : "文件校验未通过。",
        durationMs: 12000,
      });
    } finally {
      setRestoreBusy(null);
    }
  };

  const handleMigrate = async () => {
    const trimmed = targetDir.trim();
    if (!trimmed) return;
    const ok = await confirm({
      title: "迁移数据目录到新位置？",
      description: (
        <div className="space-y-2 text-xs leading-relaxed">
          <div>当前位置：<code className="text-ink break-all">{storage?.data_dir}</code></div>
          <div>新位置：<code className="text-accent break-all">{trimmed}</code></div>
          <p>
            应用会自动复制{includeModels ? "（含模型文件）" : "（不含模型文件，之后可重新下载）"}到新位置的暂存目录，
            校验所有文件哈希、数据库完整性与各表记录数，<strong>全部通过后才切换新位置</strong>。
            任何一步失败都会保留原位置不动；切换成功后所有数据库、PDF、模型路径与位置指针都会指向新目录。
            {trashOld ? (
              <strong>你已选择：切换成功后自动把原位置旧副本移入 macOS 废纸篓（可恢复，清倒废纸篓后释放空间）。</strong>
            ) : (
              "未勾选“移入废纸篓”：原位置的旧副本会继续保留在磁盘上（方便反悔核对），确认新位置无误后可自行删除。"
            )}
          </p>
        </div>
      ),
      confirmText: "开始复制与验证迁移",
    });
    if (!ok) return;
    setMigrateBusy(true);
    setMigrateResult(null);
    try {
      const res = await api.migrateData(trimmed, includeModels, trashOld);
      setMigrateResult(res);
      toast({ type: "success", title: "数据迁移成功并已切换", description: res.message, durationMs: 10000 });
      await refreshData();
      await refreshModelStatus();
      setTargetDir("");
    } catch (err) {
      toast({
        type: "error",
        title: "迁移未完成（原位置数据已保留）",
        description: err instanceof ApiError ? err.message : undefined,
        durationMs: 12000,
      });
    } finally {
      setMigrateBusy(false);
    }
  };

  const ms = modelStatus;
  const modelRunning = ms?.state === "running" || ms?.server_running;
  const modelInstalling = ms?.state === "installing" || Boolean(ms?.download?.active);
  const isExternalActive = ms?.provider === "external_api";
  const previewFontFamily =
    settings.reading.font_family === "serif" ? "serif" : settings.reading.font_family === "sans" ? "sans-serif" : "inherit";

  const filteredGlobalTerms = globalTerms.filter(
    (t) =>
      !termFilter.trim() ||
      t.source_term.toLowerCase().includes(termFilter.toLowerCase()) ||
      t.target_term.includes(termFilter.trim())
  );

  const activeNavItem = SETTINGS_NAV.find((t) => t.value === tab) || SETTINGS_NAV[0];
  const visibleNavItems = SETTINGS_NAV.filter((t) => {
    const q = navQuery.trim().toLowerCase();
    if (!q) return true;
    return t.label.toLowerCase().includes(q) || t.keywords.toLowerCase().includes(q);
  });
  const goBack = () => {
    let saved = "";
    try {
      saved = window.sessionStorage.getItem("at_pre_settings_url") || "";
    } catch {
      saved = "";
    }
    const fromState = (location.state as { from?: string } | null)?.from;
    const target = fromState || saved || "/";
    navigate(target.startsWith("/settings") ? "/" : target, { replace: true });
  };

  return (
    <div className="h-full w-full flex min-h-0 bg-surface overflow-hidden">
      {/* Standalone settings left function rail */}
      <aside aria-label="设置导航栏" className="w-16 sm:w-[248px] shrink-0 h-full flex flex-col border-r border-border bg-surface-subtle">
        <div className="px-2.5 sm:px-4 pt-4 sm:pt-5 pb-3 space-y-2.5 sm:space-y-3">
          <button
            type="button"
            onClick={goBack}
            aria-label="返回"
            className="flex items-center gap-1.5 rounded-[7px] px-1.5 sm:px-2 py-1.5 text-[13px] font-medium text-secondary hover:text-ink hover:bg-surface-hover transition-colors focus-visible:outline-none focus-visible:shadow-focus"
          >
            <ArrowLeft className="h-4 w-4 shrink-0" />
            <span className="hidden sm:inline">返回</span>
          </button>
          <div className="relative hidden sm:block">
            <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted pointer-events-none" />
            <input
              value={navQuery}
              onChange={(e) => setNavQuery(e.target.value)}
              placeholder="搜索设置…"
              aria-label="搜索设置"
              className="h-9 w-full rounded-[8px] border border-transparent bg-surface hover:border-border focus:border-border-strong focus:bg-surface pl-8 pr-7 text-xs text-ink placeholder:text-muted transition-colors focus:outline-none focus:shadow-focus"
            />
            {navQuery && (
              <button
                type="button"
                aria-label="清除设置搜索"
                onClick={() => setNavQuery("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-muted hover:text-ink"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        <div role="tablist" aria-orientation="vertical" aria-label="设置功能栏" className="flex-1 overflow-y-auto px-2 sm:px-3 pb-4 space-y-1">
          {visibleNavItems.map((t) => {
            const active = t.value === tab;
            const Icon = t.icon;
            return (
              <button
                key={t.value}
                type="button"
                role="tab"
                id={`settings-tab-${t.value}`}
                aria-label={t.label}
                aria-selected={active}
                onClick={() => setTab(t.value)}
                className={`w-full flex items-center justify-center sm:justify-start gap-0 sm:gap-2.5 rounded-[8px] px-2 sm:px-3 py-2.5 text-[13px] transition-colors focus-visible:outline-none focus-visible:shadow-focus ${
                  active
                    ? "bg-surface text-ink font-semibold shadow-[0_1px_2px_rgba(20,30,45,0.06)] border border-border"
                    : "text-secondary hover:text-ink hover:bg-surface-hover/70 border border-transparent font-medium"
                }`}
              >
                <Icon className={`h-4 w-4 shrink-0 ${active ? "text-accent" : "text-muted"}`} aria-hidden="true" />
                <span className="hidden sm:inline truncate">{t.label}</span>
              </button>
            );
          })}
          {visibleNavItems.length === 0 && (
            <div className="hidden sm:block px-3 py-2 text-xs text-muted">无匹配分类</div>
          )}
        </div>
      </aside>

      {/* Settings content area */}
      <div className="flex-1 min-w-0 h-full overflow-y-auto bg-surface px-6 sm:px-12 py-7 sm:py-10">
        <div className="max-w-[840px] mx-auto">
          <div className="mb-8 flex items-center justify-between">
            <h1 className="text-[24px] font-semibold text-ink tracking-tight leading-tight">{activeNavItem.label}</h1>
          </div>
          {tab === "model" && (
            <div className="space-y-12">
              <SectionBlock title="本地推理状态">
                <div className="divide-y divide-border">
                  <div className="py-4 flex flex-wrap items-center justify-between gap-4">
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2.5">
                        <span className={`h-2 w-2 rounded-full shrink-0 ${modelRunning || isExternalActive ? "bg-accent" : "bg-muted"}`} />
                        <span className="text-sm font-semibold text-ink">
                          {isExternalActive
                            ? "第三方 API 提供方生效中"
                            : modelInstalling
                            ? "正在安装模型"
                            : modelRunning
                            ? "本地模型运行中"
                            : ms?.model_installed
                            ? "模型已下载，服务未运行"
                            : "本地模型尚未安装"}
                        </span>
                        {isExternalActive && <Badge tone="accent">第三方 API</Badge>}
                        {!isExternalActive && ms?.verified && <span className="text-[11px] text-muted">已通过自检</span>}
                      </div>
                      <p className="text-xs text-muted">
                        {ms ? `${ms.model_name} · 建议内存 ${ms.min_ram_gb} GB` : "正在读取模型信息…"}
                        {ms && Boolean(ms.hardware?.process_rss_mb) ? ` · 当前内存占用 ${ms.hardware.process_rss_mb} MB` : ""}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {isExternalActive ? (
                        <>
                          <Button size="sm" variant="secondary" loading={modelBusyAction === "test"} onClick={testModel}>
                            第三方翻译自检
                          </Button>
                          <Button size="sm" variant="secondary" onClick={() => { updateSettings({ model: { provider: "llama_cpp" } as any }).then(() => refreshModelStatus(true)); }}>
                            切回本地 llama 模型
                          </Button>
                        </>
                      ) : modelRunning ? (
                        <>
                          <Button size="sm" variant="secondary" loading={modelBusyAction === "test"} onClick={testModel}>
                            翻译自检
                          </Button>
                          <Button size="sm" variant="secondary" loading={modelBusyAction === "stop"} onClick={stopModel}>
                            <Square className="h-3.5 w-3.5" />
                            停止模型
                          </Button>
                        </>
                      ) : modelInstalling ? (
                        <Button size="sm" variant="secondary" onClick={cancelInstall}>取消下载</Button>
                      ) : ms?.model_installed ? (
                        <Button size="sm" variant="default" loading={modelBusyAction === "start"} onClick={startModel}>
                          <Play className="h-3.5 w-3.5" />
                          启动模型
                        </Button>
                      ) : (
                        <Button size="sm" variant="default" onClick={() => installModel(ms?.model_key)}>
                          一键安装本地模型
                        </Button>
                      )}
                      <Button size="sm" variant="ghost" onClick={() => setOnboardingOpen(true)}>
                        安装引导
                      </Button>
                    </div>
                  </div>

                  {modelInstalling && ms && (
                    <div className="py-4 space-y-2">
                      <div className="flex justify-between text-xs text-secondary">
                        <span>{ms.download.filename || "正在下载"}</span>
                        <span>{ms.download.percent.toFixed(1)}%</span>
                      </div>
                      <ProgressBar value={ms.download.percent} />
                      <div className="text-[11px] text-muted">
                        {formatBytes(ms.download.downloaded_bytes)} / {formatBytes(ms.download.total_bytes)}
                        {ms.download.speed_bps > 0 && ` · ${formatBytes(ms.download.speed_bps)}/s`}
                      </div>
                    </div>
                  )}

                  {ms?.self_test && !isExternalActive && (
                    <div className="py-4 text-xs space-y-1">
                      <div className="font-medium text-ink flex items-center gap-1.5">
                        <ShieldCheck className="h-3.5 w-3.5 text-accent" />
                        {ms.self_test.message}
                        {ms.self_test.latency_ms !== undefined && (
                          <span className="font-normal text-muted">({ms.self_test.latency_ms} ms)</span>
                        )}
                      </div>
                      {ms.self_test.sample_zh && <p className="text-secondary leading-relaxed">{ms.self_test.sample_zh}</p>}
                    </div>
                  )}

                  {ms?.last_error && !modelInstalling && (
                    <div className="py-3 text-xs text-secondary leading-relaxed">{ms.last_error}</div>
                  )}
                </div>
              </SectionBlock>

              <ExternalApiCard />

              <SectionBlock title="模型版本">
                <div className="divide-y divide-border">
                  {(ms?.catalog || []).map((m) => {
                    const active = Boolean(ms && ms.model_key === m.key && !ms.custom_model_active);
                    return (
                      <div
                        key={m.key}
                        className="py-4 first:pt-3 last:pb-2 flex flex-wrap items-center justify-between gap-4"
                      >
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-[14px] font-medium text-ink">{m.name}</span>
                            {active && <span className="text-xs text-accent font-medium">当前使用</span>}
                          </div>
                          <p className="text-xs text-muted">
                            {formatBytes(m.size_bytes)} · 建议内存 {m.min_ram_gb} GB
                            {m.installed ? " · 已下载" : " · 未下载"}
                          </p>
                        </div>
                        {!active && (
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={async () => {
                              const ok = await confirm({
                                title: `切换到 ${m.short_name}？`,
                                description: m.installed
                                  ? "将卸载当前模型并加载所选模型（约需 10–30 秒），完成后自动执行翻译自检。正在排队的翻译任务会自动继续。"
                                  : `所选模型尚未下载（约 ${formatBytes(m.size_bytes)}），将从官方源下载、校验 SHA-256、安装并自检。`,
                                confirmText: m.installed ? "切换模型" : "下载并切换",
                              });
                              if (ok) switchModel(m.key);
                            }}
                          >
                            {m.installed ? "切换到此模型" : "下载并启用"}
                          </Button>
                        )}
                      </div>
                    );
                  })}
                  {!ms?.catalog?.length && <div className="py-4 text-xs text-muted">正在加载模型列表…</div>}
                </div>
              </SectionBlock>

              <SectionBlock title="图中文字识别（OCR）">
                <OcrSettingsCard />
              </SectionBlock>

              <AdvancedBox label="高级模型与推理参数（默认已按低内存设备调优，普通用户无需修改）">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      <div>
                        <FieldLabel hint="切换翻译引擎来源">推理引擎提供方</FieldLabel>
                        <Select
                          value={settings.model.provider}
                          onChange={async (e) => { await updateSettings({ model: { provider: e.target.value } as any }); await refreshModelStatus(true); }}
                          className="w-full"
                          aria-label="推理引擎提供方"
                        >
                          <option value="llama_cpp">内置 llama.cpp（推荐）</option>
                          <option value="ollama">本地 Ollama</option>
                          <option value="external_api">第三方 OpenAI 兼容 API</option>
                        </Select>
                      </div>
                      <div>
                        <FieldLabel hint="低内存设备建议 3072–4096">上下文长度（tokens）</FieldLabel>
                        <Select
                          value={settings.model.context_size}
                          onChange={(e) => updateSettings({ model: { context_size: Number(e.target.value) } as any })}
                          className="w-full"
                          aria-label="上下文长度"
                        >
                          <option value={2048}>2048</option>
                          <option value={3072}>3072</option>
                          <option value={4096}>4096（默认）</option>
                          <option value={8192}>8192（占用更高）</option>
                        </Select>
                      </div>
                      <div>
                        <FieldLabel>CPU 线程数</FieldLabel>
                        <NumberSetting
                          value={settings.model.threads}
                          min={1}
                          max={16}
                          onCommit={(v) => updateSettings({ model: { threads: v } as any })}
                          ariaLabel="CPU 线程数"
                        />
                      </div>
                      <div>
                        <FieldLabel hint="推荐 0.7">采样温度</FieldLabel>
                        <NumberSetting
                          value={settings.model.temperature}
                          min={0}
                          max={1.5}
                          step={0.05}
                          onCommit={(v) => updateSettings({ model: { temperature: v } as any })}
                          ariaLabel="采样温度"
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <FieldLabel hint="可选，留空自动查找">自定义 llama-server 路径</FieldLabel>
                        <Input
                          defaultValue={settings.model.binary_path}
                          onBlur={(e) => { if (e.target.value !== settings.model.binary_path) updateSettings({ model: { binary_path: e.target.value } as any }); }}
                          placeholder="/opt/homebrew/bin/llama-server"
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <FieldLabel hint="可选，使用其他 GGUF 模型">自定义 GGUF 模型路径</FieldLabel>
                        <Input
                          defaultValue={settings.model.custom_model_path}
                          onBlur={(e) => { if (e.target.value !== settings.model.custom_model_path) updateSettings({ model: { custom_model_path: e.target.value } as any }); }}
                          placeholder="留空则使用上方选择的 Hy-MT3 模型"
                        />
                      </div>
                      {settings.model.provider === "ollama" && (
                        <>
                          <div>
                            <FieldLabel>Ollama 本机地址</FieldLabel>
                            <Input
                              defaultValue={settings.model.ollama_url}
                              onBlur={(e) => updateSettings({ model: { ollama_url: e.target.value } as any })}
                            />
                          </div>
                          <div>
                            <FieldLabel>Ollama 模型名</FieldLabel>
                            <Input
                              defaultValue={settings.model.ollama_model}
                              onBlur={(e) => updateSettings({ model: { ollama_model: e.target.value } as any })}
                            />
                          </div>
                        </>
                      )}
                    </div>
                    <Switch
                      label="模型恢复后自动继续翻译"
                      description="仅恢复因模型离线自动暂停的任务，手动暂停不自动恢复"
                      checked={Boolean(settings.model.auto_resume_on_recovery)}
                      onCheckedChange={(v) => updateSettings({ model: { auto_resume_on_recovery: v } as any })}
                    />
                    <Switch
                      label="应用启动时自动启动本地模型"
                      description="手动停止后保持停止，直至下次手动启动"
                      checked={Boolean(settings.model.auto_start)}
                      onCheckedChange={(v) => updateSettings({ model: { auto_start: v } as any })}
                    />
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-2">
                      <div>
                        <FieldLabel hint="每批翻译句数">批次句数</FieldLabel>
                        <NumberSetting
                          value={settings.model.batch_sentences}
                          min={1}
                          max={12}
                          onCommit={(v) => updateSettings({ model: { batch_sentences: v } as any })}
                          ariaLabel="批次句数"
                        />
                      </div>
                      <div>
                        <FieldLabel hint="单批字符上限">批次字符上限</FieldLabel>
                        <NumberSetting
                          value={settings.model.batch_max_chars}
                          min={200}
                          max={1800}
                          onCommit={(v) => updateSettings({ model: { batch_max_chars: v } as any })}
                          ariaLabel="批次字符上限"
                        />
                      </div>
                      <div>
                        <FieldLabel hint="低于该值自动暂停">内存保护阈值</FieldLabel>
                        <NumberSetting
                          value={settings.model.min_free_memory_mb}
                          min={300}
                          max={4096}
                          step={50}
                          onCommit={(v) => updateSettings({ model: { min_free_memory_mb: v } as any })}
                          suffix="MB"
                          ariaLabel="内存保护阈值"
                        />
                      </div>
                    </div>

              </AdvancedBox>
            </div>
          )}

          {tab === "translation" && (
            <div className="space-y-12">
              <SectionBlock title="学术翻译风格">
                <div className="divide-y divide-border">
                  {[
                    { key: "academic", label: "学术严谨（默认）", desc: "忠实原文限定与逻辑关系，符合学术论文写作习惯。" },
                    { key: "natural", label: "自然流畅", desc: "更贴近中文表达习惯，适合综述和通读理解。" },
                  ].map((stItem) => {
                    const selected = settings.translation.style === stItem.key;
                    return (
                      <button
                        key={stItem.key}
                        type="button"
                        onClick={() => updateSettings({ translation: { style: stItem.key } as any })}
                        className="w-full text-left py-4 flex items-center justify-between gap-4 group"
                      >
                        <div className="min-w-0">
                          <div className="text-sm font-medium text-ink group-hover:text-accent transition-colors">{stItem.label}</div>
                          <div className="mt-1 text-xs text-muted">{stItem.desc}</div>
                        </div>
                        <span className={`h-4 w-4 rounded-full border flex items-center justify-center shrink-0 ${selected ? "border-accent" : "border-border-strong"}`}>
                          {selected && <span className="h-2 w-2 rounded-full bg-accent" />}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </SectionBlock>

              <SectionBlock title="内容与术语规则">
                <div className="divide-y divide-border">
                  <Switch
                    label="参考文献列表默认保留原文"
                    description="参考文献不送模型翻译，保留作者、期刊与 DOI，仍可手动编辑。"
                    checked={Boolean(settings.translation.preserve_references)}
                    onCheckedChange={(v) => updateSettings({ translation: { preserve_references: v } as any })}
                  />
                  <Switch
                    label="自动识别反复出现的专业术语"
                    description="统计高频术语候选译法，在阅读页“术语”面板确认后优先使用。"
                    checked={Boolean(settings.translation.auto_extract_terms)}
                    onCheckedChange={(v) => updateSettings({ translation: { auto_extract_terms: v } as any })}
                  />
                </div>
              </SectionBlock>

              <SectionBlock title="全局术语表">
                <form onSubmit={handleAddTerm} className="py-4 flex flex-wrap items-center gap-2.5">
                  <Input
                    value={termSource}
                    onChange={(e) => setTermSource(e.target.value)}
                    placeholder="英文术语，如 ablation study"
                    aria-label="英文术语"
                    className="flex-1 min-w-[180px]"
                  />
                  <span className="text-muted text-xs">→</span>
                  <Input
                    value={termTarget}
                    onChange={(e) => setTermTarget(e.target.value)}
                    placeholder="确认译法，如 消融实验"
                    aria-label="中文译法"
                    className="flex-1 min-w-[160px]"
                  />
                  <Button type="submit" variant="default" size="md" disabled={!termSource.trim() || !termTarget.trim()}>
                    添加术语
                  </Button>
                </form>
                {globalTerms.length > 6 && (
                  <div className="pb-3">
                    <Input
                      value={termFilter}
                      onChange={(e) => setTermFilter(e.target.value)}
                      placeholder="筛选术语…"
                      className="max-w-xs"
                    />
                  </div>
                )}
                {filteredGlobalTerms.length === 0 ? (
                  <div className="py-4 text-xs text-muted border-t border-border">
                    {globalTerms.length === 0 ? "还没有全局术语，添加后翻译时模型会优先采用你的译法。" : "没有匹配的术语。"}
                  </div>
                ) : (
                  <div className="border-t border-border divide-y divide-border max-h-80 overflow-y-auto">
                    {filteredGlobalTerms.map((t) => (
                      <TermRow key={t.id} term={t} onChanged={refreshGlossary} />
                    ))}
                  </div>
                )}
              </SectionBlock>
            </div>
          )}

          {tab === "reading" && (
            <div className="space-y-12">
              <SectionBlock title="外观主题">
                <div className="py-4 flex items-center justify-between gap-4">
                  <span className="text-sm font-medium text-ink">界面主题</span>
                  <div className="inline-flex items-center rounded-[10px] bg-surface-subtle p-1 gap-1">
                    {[
                      { key: "light", label: "浅色" },
                      { key: "dark", label: "深色" },
                      { key: "system", label: "跟随系统" },
                    ].map((t) => {
                      const active = settings.reading.theme === t.key;
                      return (
                        <button
                          key={t.key}
                          type="button"
                          onClick={() => updateSettings({ reading: { theme: t.key } as any })}
                          className={`h-8 px-3 rounded-[7px] text-xs transition-colors ${active ? "bg-surface text-ink font-semibold shadow-sm" : "text-secondary hover:text-ink font-medium"}`}
                        >
                          {t.label}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </SectionBlock>

              <SectionBlock title="双语排版">
                <div className="divide-y divide-border">
                  <div className="py-4 flex items-center justify-between gap-4">
                    <div>
                      <div className="text-sm font-medium text-ink">正文字号</div>
                      <p className="mt-1 text-xs text-muted">译文正文显示字号</p>
                    </div>
                    <div className="flex items-center gap-3 w-56">
                      <input
                        type="range"
                        min={13}
                        max={24}
                        step={1}
                        value={settings.reading.font_size}
                        aria-label="正文字号"
                        onChange={(e) => updateSettings({ reading: { font_size: Number(e.target.value) } as any })}
                        className="flex-1 cursor-pointer"
                      />
                      <span className="text-xs text-secondary w-11 text-right tabular-nums">{settings.reading.font_size}px</span>
                    </div>
                  </div>
                  <div className="py-4 flex items-center justify-between gap-4">
                    <span className="text-sm font-medium text-ink">行距</span>
                    <div className="flex items-center gap-3 w-56">
                      <input
                        type="range"
                        min={1.4}
                        max={2.4}
                        step={0.1}
                        value={settings.reading.line_height}
                        aria-label="行距"
                        onChange={(e) => updateSettings({ reading: { line_height: Number(e.target.value) } as any })}
                        className="flex-1 cursor-pointer"
                      />
                      <span className="text-xs text-secondary w-11 text-right tabular-nums">{Number(settings.reading.line_height).toFixed(1)}</span>
                    </div>
                  </div>
                  <div className="py-4 flex items-center justify-between gap-4">
                    <span className="text-sm font-medium text-ink">阅读字体</span>
                    <Select
                      value={settings.reading.font_family}
                      onChange={(e) => updateSettings({ reading: { font_family: e.target.value } as any })}
                      className="w-56"
                      aria-label="阅读字体"
                    >
                      <option value="system">系统默认（清晰现代）</option>
                      <option value="serif">衬线字体（书卷感）</option>
                      <option value="sans">无衬线字体</option>
                    </Select>
                  </div>
                </div>

                <div className="mt-4 rounded-[10px] bg-surface-subtle/60 p-5 grid grid-cols-1 sm:grid-cols-2 gap-5" style={{ fontFamily: previewFontFamily, fontSize: `${settings.reading.font_size}px`, lineHeight: settings.reading.line_height }}>
                  <div>
                    <div className="text-[11px] text-muted mb-2">English Preview</div>
                    Attention mechanisms allow models to weigh the relevance of different tokens when constructing contextual representations [1].
                  </div>
                  <div className="border-t sm:border-t-0 sm:border-l border-border pt-4 sm:pt-0 sm:pl-5">
                    <div className="text-[11px] text-muted mb-2">中文预览</div>
                    注意力机制使模型在构建上下文表示时，能够权衡不同标记的相关性 [1]。
                  </div>
                </div>
              </SectionBlock>

              <SectionBlock title="阅读交互">
                <div className="divide-y divide-border">
                  <Switch
                    label="悬停联动高亮与译文浮窗"
                    description="鼠标移到句子上自动高亮并浮出译文，点击才进入编辑。"
                    checked={Boolean(settings.reading.highlight_active)}
                    onCheckedChange={(v) => updateSettings({ reading: { highlight_active: v } as any })}
                  />
                  <Switch
                    label="显示跨页句提示与状态标签"
                    description="显示页码、跨页句承接提示与人工校订标记。"
                    checked={Boolean(settings.reading.show_page_markers)}
                    onCheckedChange={(v) => updateSettings({ reading: { show_page_markers: v } as any })}
                  />
                </div>
              </SectionBlock>
            </div>
          )}

          {tab === "data" && (
            <div className="space-y-12">
              {restoreBusy && (
                <div className="text-xs text-ink flex items-center gap-2">
                  <RefreshCw className="h-4 w-4 animate-spin text-accent" />
                  正在执行备份恢复与完整性校验，请勿关闭应用…
                </div>
              )}
              <SectionBlock title="存储位置与健康状态">
                {storage ? (
                  <div className="divide-y divide-border">
                    <div className="py-4 first:pt-3 flex flex-wrap items-center justify-between gap-3">
                      <div className="min-w-0">
                        <div className="text-sm font-medium text-ink">当前数据目录</div>
                        <div className="mt-1 font-mono text-xs text-muted break-all">{storage.data_dir}</div>
                      </div>
                      <Button size="sm" variant="secondary" onClick={() => api.storage().then(() => fetch("/api/data/reveal", { method: "POST" })).catch(() => {})}>
                        <FolderOpen className="h-3.5 w-3.5" />
                        在 Finder 中显示
                      </Button>
                    </div>

                    <div className="py-4 grid grid-cols-2 sm:grid-cols-4 gap-4 text-xs">
                      <div>
                        <div className="text-muted">文献 PDF</div>
                        <div className="text-sm font-semibold text-ink mt-1 tabular-nums">{formatBytes(storage.size_bytes.pdfs)}</div>
                      </div>
                      <div>
                        <div className="text-muted">本地模型</div>
                        <div className="text-sm font-semibold text-ink mt-1 tabular-nums">{formatBytes(storage.size_bytes.models)}</div>
                      </div>
                      <div>
                        <div className="text-muted">备份文件</div>
                        <div className="text-sm font-semibold text-ink mt-1 tabular-nums">{formatBytes(storage.size_bytes.backups)}</div>
                      </div>
                      <div>
                        <div className="text-muted">磁盘剩余</div>
                        <div className="text-sm font-semibold text-ink mt-1 tabular-nums">{formatBytes(storage.disk.free_bytes)}</div>
                      </div>
                    </div>

                    {storage.locked_by_env && (
                      <div className="py-3 text-xs text-ink font-medium">当前数据目录由环境变量锁定，迁移前请先移除该环境变量。</div>
                    )}

                    <div className="py-4 flex flex-wrap items-center justify-between gap-3">
                      <div className="text-xs text-muted">
                        共 {storage.counts.documents} 篇文献，{storage.counts.sentences} 句，{storage.counts.edit_history} 条修改记录
                      </div>
                      <span className={`text-xs font-medium ${storage.health.ok ? "text-accent" : "text-ink"}`}>
                        {storage.health.ok ? "数据库完整性检查通过" : "数据库异常，请立即备份/恢复"}
                      </span>
                    </div>

                    <div className="py-4 flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="text-sm font-medium text-ink">临时缓存</div>
                        <p className="mt-1 text-xs text-muted">清理导出文件与 PDF 预览缓存，不影响原文与译文。</p>
                      </div>
                      <Button size="sm" variant="secondary" onClick={() => apiMutateCacheClear(toast, refreshData)}>清理预览与导出缓存</Button>
                    </div>
                  </div>
                ) : (
                  <div className="py-4 text-xs text-muted">正在读取存储信息…</div>
                )}
              </SectionBlock>

              <SectionBlock
                title="备份与恢复"
                actions={
                  <div className="flex flex-wrap items-center gap-2">
                    <Button variant="default" size="sm" loading={backupBusy} onClick={handleCreateBackup}>
                      <Database className="h-3.5 w-3.5" />
                      立即创建备份
                    </Button>
                    <Button variant="secondary" size="sm" loading={restoreBusy === "upload"} onClick={() => uploadBackupRef.current?.click()}>
                      <Upload className="h-3.5 w-3.5" />
                      从电脑选择备份恢复 (.zip)
                    </Button>
                    <input
                      ref={uploadBackupRef}
                      type="file"
                      accept=".zip,application/zip"
                      className="hidden"
                      aria-label="选择备份压缩包"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) handleUploadRestore(f);
                        e.target.value = "";
                      }}
                    />
                  </div>
                }
              >
                {backups.length === 0 ? (
                  <div className="py-4 text-xs text-muted">尚未创建本地备份。备份包含原始 PDF、译文、修改历史与设置（不含模型权重）。</div>
                ) : (
                  <div className="divide-y divide-border">
                    {backups.map((b) => (
                      <div key={b.filename} className="py-4 flex flex-wrap items-center justify-between gap-3 text-xs">
                        <div className="min-w-0 space-y-1">
                          <div className="font-medium text-ink break-all">{b.filename}</div>
                          <div className="text-[11px] text-muted">
                            {formatFullDateTime(b.created_at || b.modified_at)} · {formatBytes(b.size_bytes)}
                            {typeof b.document_count === "number" && ` · ${b.document_count} 篇文献`}
                            {b.is_pre_restore ? " · 恢复前自动备份" : ""}
                          </div>
                          {verifiedMsg[b.filename] && <div className="text-[11px] text-accent">{verifiedMsg[b.filename]}</div>}
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          <a
                            href={`/api/data/backups/${encodeURIComponent(b.filename)}/download`}
                            className="inline-flex items-center gap-1 rounded-[6px] px-2 py-1.5 text-xs text-secondary hover:bg-surface-subtle hover:text-ink"
                            title="下载备份到电脑"
                          >
                            <Download className="h-3.5 w-3.5" />
                            下载
                          </a>
                          <Button
                            size="xs"
                            variant="ghost"
                            onClick={async () => {
                              try {
                                const res = await api.verifyBackup(b.filename);
                                setVerifiedMsg((prev) => ({
                                  ...prev,
                                  [b.filename]: `校验通过：${res.file_count} 个 PDF，数据库与哈希完整。`,
                                }));
                              } catch (err) {
                                toast({ type: "error", title: "备份校验未通过", description: err instanceof Error ? err.message : undefined });
                              }
                            }}
                          >
                            校验
                          </Button>
                          <Button
                            size="xs"
                            variant="ghost"
                            disabled={Boolean(restoreBusy)}
                            onClick={() => handleRestoreBackup(b)}
                          >
                            <RotateCcw className="h-3 w-3" />
                            恢复
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </SectionBlock>

              <SectionBlock title="迁移数据目录">
                <div className="divide-y divide-border">
                  <div className="py-4 first:pt-3">
                    <Input
                      value={targetDir}
                      onChange={(e) => setTargetDir(e.target.value)}
                      placeholder="输入新数据目录的绝对路径（须为空文件夹或尚不存在）"
                      aria-label="新数据目录路径"
                      className="font-mono text-xs"
                    />
                  </div>
                  <label className="py-3.5 flex items-center justify-between gap-4 cursor-pointer">
                    <span className="text-xs text-secondary">同时复制本地模型权重（约 1.3–1.8 GiB）</span>
                    <input
                      type="checkbox"
                      checked={includeModels}
                      onChange={(e) => setIncludeModels(e.target.checked)}
                    />
                  </label>
                  <label className="py-3.5 flex items-center justify-between gap-4 cursor-pointer">
                    <span className="text-xs text-secondary">迁移后把原位置副本移入 macOS 废纸篓（可恢复）</span>
                    <input
                      type="checkbox"
                      checked={trashOld}
                      onChange={(e) => setTrashOld(e.target.checked)}
                    />
                  </label>
                  <div className="py-4 flex items-center justify-end">
                    <Button variant="default" size="sm" disabled={!targetDir.trim() || migrateBusy} loading={migrateBusy} onClick={handleMigrate}>
                      {migrateBusy ? "正在复制与验证…" : "开始安全迁移"}
                    </Button>
                  </div>
                  {migrateResult && (
                    <div className="py-4 text-xs space-y-1.5 border-t border-border">
                      <div className="font-medium text-accent flex items-center gap-1.5">
                        <CheckCircle2 className="h-4 w-4" />
                        迁移完成并已切换到新位置
                      </div>
                      <div className="text-ink break-all">新位置：{migrateResult.new_data_dir}</div>
                      {migrateResult.old_moved_to_trash ? (
                        <div className="text-muted break-all">原位置副本已移入废纸篓：{migrateResult.trash_path || migrateResult.previous_data_dir}</div>
                      ) : (
                        <div className="text-muted break-all">旧副本仍保留在：{migrateResult.previous_data_dir}（确认无误后可手动删除）</div>
                      )}
                    </div>
                  )}
                </div>
              </SectionBlock>
            </div>
          )}
          {tab === "advanced" && <TranslationIssuesPanel />}
        </div>
      </div>
    </div>
  );
}

function TranslationIssuesPanel() {
  const [data, setData] = React.useState<{ items: any[]; log_lines: string[] } | null>(null);
  const [busy, setBusy] = React.useState(false);
  const { toast } = useToast();

  const load = React.useCallback(async (silent = false) => {
    if (!silent) setBusy(true);
    try {
      const r = await api.getTranslationIssues();
      setData(r);
    } catch {
      if (!silent) setData({ items: [], log_lines: [] });
    } finally {
      if (!silent) setBusy(false);
    }
  }, []);

  React.useEffect(() => {
    load(false);
    const timer = window.setInterval(() => load(true), 10000);
    return () => window.clearInterval(timer);
  }, [load]);

  const handleRetry = async (docId: string) => {
    try {
      await api.retryTask(docId);
      toast({ type: "info", title: "已加入失败页重试队列" });
      await load(true);
    } catch (e) {
      toast({ type: "info", title: "重试请求未提交成功", description: e instanceof Error ? e.message : undefined });
    }
  };

  const handleConfirm = async (docId: string) => {
    try {
      await api.confirmDocumentCompletion(docId, true);
      toast({ type: "info", title: "已确认视为已完成" });
      await load(true);
    } catch (e) {
      toast({ type: "info", title: "确认操作未完成", description: e instanceof Error ? e.message : undefined });
    }
  };

  return (
    <div className="space-y-5" data-testid="advanced-issues-panel">
      <SectionBlock
        title="翻译未成功句原因与日志"
        actions={
          <Button variant="secondary" size="sm" onClick={() => load(false)} loading={busy} data-testid="refresh-issues-btn">
            刷新日志
          </Button>
        }
      >
        <div className="space-y-4">
          <div className="divide-y divide-border" data-testid="issues-list">
            {!data || data.items.length === 0 ? (
              <div className="py-4 text-xs text-muted">当前没有未成功的翻译句子。</div>
            ) : (
              data.items.map((it) => (
                <div key={it.id} className="py-4 space-y-2.5" data-testid={`issue-item-${it.id}`}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="text-sm font-medium text-ink truncate max-w-[340px]" title={it.title}>{it.title}</span>
                      <Badge tone="neutral">{it.status_label}</Badge>
                    </div>
                    <div className="flex items-center gap-2 text-xs text-secondary tabular-nums">
                      <span>句级覆盖率 {it.sentence_coverage}%</span>
                      <span className="text-muted">未成功 {it.incomplete_sentences} 句</span>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <Button variant="secondary" size="sm" onClick={() => handleRetry(it.id)} data-testid={`issues-retry-${it.id}`}>
                      重试失败页
                    </Button>
                    {it.status === "needs_review" && (
                      <Button variant="secondary" size="sm" onClick={() => handleConfirm(it.id)} data-testid={`issues-confirm-${it.id}`}>
                        确认视为已完成
                      </Button>
                    )}
                  </div>

                  <details className="text-xs pt-1">
                    <summary className="cursor-pointer text-secondary">
                      查看失败原因与未成功句记录（{it.sample_sentences.length} 条句子记录）
                    </summary>
                    <div className="mt-2 space-y-2 text-secondary">
                      {it.reasons.length > 0 && (
                        <div>
                          <div className="text-[11px] text-muted mb-1">原因摘要：</div>
                          <ul className="list-disc pl-4 space-y-1">
                            {it.reasons.map((r: string, idx: number) => (
                              <li key={idx} className="break-words">{r}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {it.page_errors.length > 0 && (
                        <div>
                          <div className="text-[11px] text-muted mb-1">页级说明：</div>
                          <ul className="list-disc pl-4 space-y-1">
                            {it.page_errors.map((pe: any, idx: number) => (
                              <li key={idx}>第 {pe.page} 页：{pe.error}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {it.last_task_error && (
                        <div className="text-[11px] text-secondary">最近任务信息：{it.last_task_error}</div>
                      )}
                      {it.sample_sentences.length > 0 && (
                        <div className="space-y-1.5 border-t border-border/60 pt-2">
                          {it.sample_sentences.map((s: any, idx: number) => (
                            <div key={idx} className="rounded bg-surface px-2 py-1.5 border border-border/40">
                              <div className="text-xs text-muted">第 {s.page} 页，{s.translation_status}，已重试 {s.retry_count} 次</div>
                              <div className="mt-0.5 text-ink break-words">{s.source_text}</div>
                              {s.warning && <div className="mt-0.5 text-secondary break-words">{s.warning}</div>}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </details>
                </div>
              ))
            )}
          </div>
        </div>
      </SectionBlock>

      <SectionBlock title="后端近期异常与重试日志">
        <pre
          className="mt-3 whitespace-pre-wrap break-all rounded-[8px] bg-surface-subtle/60 p-3.5 font-mono text-xs leading-relaxed text-secondary max-h-80 overflow-y-auto"
          data-testid="issues-log-tail"
        >
          {data && data.log_lines.length > 0 ? data.log_lines.join("\n") : "暂无相关错误日志记录。"}
        </pre>
      </SectionBlock>
    </div>
  );
}

async function apiMutateCacheClear(toast: any, refreshData: () => void) {
  try {
    await fetch("/api/data/clear-export-cache", { method: "POST" });
    toast({ type: "success", title: "导出缓存已清理" });
    refreshData();
  } catch {
    toast({ type: "error", title: "清理失败" });
  }
}

function TermRow({ term, onChanged }: { term: any; onChanged: () => void }) {
  const [target, setTarget] = React.useState(term.target_term as string);
  React.useEffect(() => setTarget(term.target_term), [term.target_term]);
  return (
    <div className="px-3 py-2 flex items-center gap-2 text-xs">
      <span className="font-medium text-ink w-1/3 truncate" title={term.source_term}>{term.source_term}</span>
      <Input
        value={target}
        aria-label={`术语 ${term.source_term} 译法`}
        className="h-7 text-xs flex-1"
        onChange={(e) => setTarget(e.target.value)}
        onBlur={async () => {
          if (target.trim() && target !== term.target_term) {
            await api.updateTerm(term.id, { target_term: target.trim(), confirmed: true });
            onChanged();
          } else {
            setTarget(term.target_term);
          }
        }}
      />
      <button
        type="button"
        onClick={async () => {
          await api.deleteTerm(term.id);
          onChanged();
        }}
        className="text-muted hover:text-ink px-1.5"
        aria-label={`删除术语 ${term.source_term}`}
      >
        删除
      </button>
    </div>
  );
}


function ExternalApiCard() {
  const { settings, updateSettings, modelStatus, refreshModelStatus, ready } = useApp();
  const { toast } = useToast();
  const msModel = settings.model;

  const [providerSel, setProviderSel] = React.useState<string>(msModel.provider || "llama_cpp");
  const [baseUrl, setBaseUrl] = React.useState<string>(String(msModel.external_base_url || ""));
  const [modelName, setModelName] = React.useState<string>(String(msModel.external_model || ""));
  const [apiKey, setApiKey] = React.useState<string>("");
  const [availModels, setAvailModels] = React.useState<string[]>([]);
  const [probeMsg, setProbeMsg] = React.useState<string | null>(null);
  const [probeOk, setProbeOk] = React.useState<boolean | null>(null);
  const [busyKind, setBusyKind] = React.useState<string | null>(null);
  const [selfTestRes, setSelfTestRes] = React.useState<{ ok: boolean; message: string; sample_zh?: string; latency_ms?: number } | null>(null);

  React.useEffect(() => {
    setProviderSel(msModel.provider || "llama_cpp");
  }, [msModel.provider]);

  React.useEffect(() => {
    setBaseUrl(String(msModel.external_base_url || ""));
  }, [msModel.external_base_url]);

  React.useEffect(() => {
    setModelName(String(msModel.external_model || ""));
  }, [msModel.external_model]);

  if (!ready) {
    return (
      <SectionBlock title="第三方 API 翻译">
        <div className="py-4 text-xs text-muted">正在加载设置…</div>
      </SectionBlock>
    );
  }

  const isExternal = settings.model.provider === "external_api";

  const buildModelPatch = (providerValue?: string) => {
    const patch: Record<string, unknown> = {
      external_base_url: baseUrl.trim(),
      external_model: modelName.trim(),
    };
    if (providerValue) patch.provider = providerValue;
    if (apiKey.trim()) patch.external_api_key = apiKey.trim();
    return patch;
  };

  const saveExternalConfig = async (providerValue?: string) => {
    await updateSettings({ model: buildModelPatch(providerValue) as any });
    setApiKey("");
  };

  const handleProviderSwitch = async (v: string) => {
    setProviderSel(v);
    setBusyKind("switch");
    try {
      if (v === "external_api") {
        await saveExternalConfig("external_api");
      } else {
        await updateSettings({ model: { provider: v } as any });
      }
      await refreshModelStatus(true);
      toast({
        type: "info",
        title: v === "external_api"
          ? (baseUrl.trim()
              ? "已启用第三方 API（本地 llama 翻译模型已自动停止）"
              : "已切换到第三方 API，请先填写 Base URL 并保存")
          : "已切换提供方（切回内置模型后可重新启动本地模型）",
      });
    } catch (err) {
      toast({ type: "info", title: "提供方切换未完成", description: err instanceof Error ? err.message : undefined });
    } finally {
      setBusyKind(null);
    }
  };

  const handleSaveOnly = async () => {
    if (!baseUrl.trim()) {
      toast({ type: "info", title: "请先填写第三方 API 地址（Base URL）" });
      return;
    }
    setBusyKind("save");
    try {
      await saveExternalConfig("external_api");
      await refreshModelStatus(true);
      toast({ type: "info", title: "第三方 API 配置已保存", description: "本地 llama 翻译模型保持停止状态。" });
    } catch (err) {
      toast({ type: "info", title: "配置未保存", description: err instanceof Error ? err.message : undefined });
    } finally {
      setBusyKind(null);
    }
  };

  const handleProbe = async () => {
    if (!baseUrl.trim()) {
      setProbeMsg("请先填写第三方 API 地址（Base URL）");
      setProbeOk(false);
      return;
    }
    setBusyKind("probe");
    try {
      const body: Record<string, unknown> = { base_url: baseUrl.trim(), model: modelName.trim() };
      if (apiKey.trim()) body.api_key = apiKey.trim();
      const res = await api.probeExternalApi(body);
      setProbeMsg(res.message || "");
      setProbeOk(Boolean(res.ok));
      if (Array.isArray(res.models)) setAvailModels(res.models);
      // Persist URL/model (and key if newly typed) without changing the active provider.
      await saveExternalConfig();
      await refreshModelStatus(true);
      toast({ type: "info", title: res.ok ? "第三方 API 连接测试完成" : "第三方 API 连接未就绪", description: res.message });
    } catch (err) {
      setProbeMsg("请求失败：" + (err instanceof Error ? err.message : String(err)));
      setProbeOk(false);
    } finally {
      setBusyKind(null);
    }
  };

  const handleSelfTest = async () => {
    if (!baseUrl.trim()) {
      setSelfTestRes({ ok: false, message: "请先填写第三方 API 地址（Base URL）" });
      return;
    }
    setBusyKind("selftest");
    try {
      await saveExternalConfig();
      await refreshModelStatus(true);
      const res = await api.testModel();
      setSelfTestRes(res);
      await refreshModelStatus(true);
      toast({
        type: "info",
        title: res?.ok ? "第三方 API 自检通过" : "第三方 API 自检未通过",
        description: res?.sample_zh || res?.message,
      });
    } catch (err) {
      setSelfTestRes({ ok: false, message: err instanceof Error ? err.message : String(err) });
      toast({ type: "info", title: "第三方 API 自检请求未完成" });
    } finally {
      setBusyKind(null);
    }
  };

  const handleClearKey = async () => {
    try {
      await updateSettings({ model: { external_api_key_clear: true } as any });
      setApiKey("");
      await refreshModelStatus(true);
      toast({ type: "info", title: "已清除保存的第三方密钥" });
    } catch (err) {
      toast({ type: "info", title: "清除密钥未完成" });
    }
  };

  const extInfo = modelStatus?.external_api;

  return (
    <SectionBlock title="第三方 API 翻译">
      <div data-testid="external-api-card">
        <div className="divide-y divide-border">
          <div className="py-4 flex flex-wrap items-center justify-between gap-4">
            <div className="min-w-0">
              <div className="text-sm font-medium text-ink">翻译提供方</div>
              <p className="mt-1 text-xs text-muted">启用第三方 API 时自动停止本地 llama 模型释放内存。</p>
            </div>
            <Select
              id="provider-mode-select"
              aria-label="第三方提供方切换"
              value={providerSel}
              onChange={(e) => handleProviderSwitch(e.target.value)}
              className="w-full sm:w-64"
              data-testid="provider-mode-select"
            >
              <option value="llama_cpp">内置 llama.cpp 本地模型</option>
              <option value="ollama">本地 Ollama</option>
              <option value="external_api">第三方 API（自动停本地模型）</option>
            </Select>
          </div>
        </div>

        {isExternal ? (
          <div className="divide-y divide-border border-t border-border">
            <div className="py-4 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div className="flex items-center gap-2 text-secondary">
                <span className={`h-2 w-2 rounded-full shrink-0 ${extInfo?.reachable ? "bg-accent" : "bg-muted"}`} />
                <span>
                  {extInfo
                    ? (extInfo.reachable
                        ? (extInfo.model_present ? "接口已连接，模型可用" : "已连接，但未找到配置的模型")
                        : "暂未连接，后台任务将在接口恢复后继续")
                    : "尚未检测接口连接"}
                </span>
              </div>
              <span className="text-muted">本地 llama：{modelStatus?.owns_process ? "正在停止…" : "已停止（未运行）"}</span>
            </div>

            <div className="py-4 space-y-4">
              <div>
                <FieldLabel>第三方 API 地址（Base URL）</FieldLabel>
                <Input
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="http://192.168.1.100:8888/v1"
                  aria-label="第三方 API 地址"
                  data-testid="external-base-url-input"
                />
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <FieldLabel>模型名称（model id）</FieldLabel>
                  <Input
                    value={modelName}
                    onChange={(e) => setModelName(e.target.value)}
                    placeholder="Hy-MT3-7B-Q4_K_M"
                    aria-label="第三方模型名称"
                    data-testid="external-model-input"
                  />
                </div>
                <div>
                  <FieldLabel>{msModel.external_api_key_set ? "API Key（已保存）" : "API Key"}</FieldLabel>
                  <div className="flex items-center gap-2">
                    <Input
                      type="password"
                      value={apiKey}
                      onChange={(e) => setApiKey(e.target.value)}
                      placeholder={msModel.external_api_key_set ? "留空保持原密钥不变" : "sk-..."}
                      aria-label="第三方 API Key"
                      data-testid="external-api-key-input"
                      autoComplete="off"
                    />
                    {msModel.external_api_key_set && (
                      <Button size="sm" variant="ghost" onClick={handleClearKey}>清除</Button>
                    )}
                  </div>
                </div>
              </div>

              {availModels.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary">
                  <span>选择接口返回的模型</span>
                  <Select
                    aria-label="选择接口返回的模型"
                    value={modelName}
                    onChange={(e) => setModelName(e.target.value)}
                    className="w-full sm:w-64"
                  >
                    {Array.from(new Set([modelName, ...availModels].filter(Boolean))).map((m) => (
                      <option key={m} value={m}>{m}</option>
                    ))}
                  </Select>
                </div>
              )}
            </div>

            <div className="py-4 flex flex-wrap items-center gap-2">
              <Button size="sm" variant="default" loading={busyKind === "save"} onClick={handleSaveOnly} data-testid="external-save-btn">
                保存并启用
              </Button>
              <Button size="sm" variant="secondary" loading={busyKind === "probe"} onClick={handleProbe} data-testid="external-probe-btn">
                检测连接并获取模型
              </Button>
              <Button size="sm" variant="secondary" loading={busyKind === "selftest"} onClick={handleSelfTest} data-testid="external-selftest-btn">
                真实翻译自检
              </Button>
            </div>

            {probeMsg && (
              <div className="py-3 text-xs text-secondary leading-relaxed" data-testid="external-probe-result">
                {probeMsg}
                {probeOk === false && "（本地 llama 模型仍保持停止）"}
              </div>
            )}

            {selfTestRes && (
              <div className="py-3 text-xs text-secondary space-y-1" data-testid="external-selftest-result">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-ink">{selfTestRes.ok ? "自检通过" : "自检未通过"}</span>
                  <span>{selfTestRes.message}</span>
                  {selfTestRes.latency_ms !== undefined && <span className="text-muted">({selfTestRes.latency_ms} ms)</span>}
                </div>
                {selfTestRes.sample_zh && <p className="text-ink leading-relaxed">译文：{selfTestRes.sample_zh}</p>}
              </div>
            )}
          </div>
        ) : (
          <div className="py-4 text-xs text-muted border-t border-border">
            密钥仅保存在本机数据目录，界面不回显明文。
          </div>
        )}
      </div>
    </SectionBlock>
  );
}

function OcrSettingsCard() {
  const { toast } = useToast();
  const [st, setSt] = React.useState<any>(null);
  const [busy, setBusy] = React.useState(false);

  const refresh = React.useCallback(async () => {
    try {
      const r = await api.ocrStatus();
      setSt(r);
    } catch {
      // ignore
    }
  }, []);

  React.useEffect(() => {
    refresh();
    const t = setInterval(() => {
      if (st?.download?.active || st?.state === "downloading") refresh();
    }, 2000);
    return () => clearInterval(t);
  }, [refresh, st?.download?.active, st?.state]);

  const handleInstall = async () => {
    setBusy(true);
    try {
      await api.ocrInstall();
      toast({ type: "info", title: "已开始下载 GLM-OCR 本地模型", description: "官方 ggml-org GGUF（约 1.43 GB），下载校验 SHA-256 后可在图内文字识别时自动调用。" });
      await refresh();
    } catch (e: any) {
      toast({ type: "error", title: "无法开始下载 GLM-OCR", description: e?.message });
    } finally {
      setBusy(false);
    }
  };

  const handleTest = async () => {
    setBusy(true);
    try {
      const r = await api.ocrTest();
      await refresh();
      toast({ type: "success", title: "GLM-OCR 自检通过", description: `识别结果：${r.sample_text}` });
    } catch (e: any) {
      toast({ type: "error", title: "GLM-OCR 自检失败", description: e?.message, durationMs: 8000 });
    } finally {
      setBusy(false);
    }
  };

  const installed = Boolean(st?.installed);
  const running = Boolean(st?.running);
  const downloading = Boolean(st?.download?.active);

  return (
    <div data-testid="glm-ocr-card" className="divide-y divide-border">
      <div className="py-4 first:pt-3 flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium text-ink">GLM-OCR（Q8_0）</span>
            <span className="text-xs text-muted">{installed ? (running ? "运行中" : "已就绪") : downloading ? "下载中" : "未下载"}</span>
          </div>
          <p className="text-xs text-muted">
            {downloading && st?.download
              ? `正在下载 ${st.download.filename || "GLM-OCR"}（${(st.download.percent || 0).toFixed(1)}%）`
              : "约 1.43 GB · 识别插图位图中的文字，按需加载，闲置自动卸载"}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {!installed && (
            <Button size="sm" variant="default" disabled={downloading || busy} loading={busy || downloading} onClick={handleInstall}>
              下载 GLM-OCR 本地模型
            </Button>
          )}
          {installed && (
            <Button size="sm" variant="secondary" loading={busy} onClick={handleTest}>
              运行 GLM-OCR 真实自检
            </Button>
          )}
        </div>
      </div>
      {downloading && st?.download && <div className="py-3"><ProgressBar value={st.download.percent || 0} /></div>}
    </div>
  );
}
