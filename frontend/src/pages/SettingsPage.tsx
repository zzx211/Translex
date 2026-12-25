import * as React from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  ArrowLeft,
  CheckCircle2,
  Cpu,
  Database,
  Download,
  FolderOpen,
  Languages,
  Network,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Upload,
  X,
  Zap,
  type LucideIcon,
} from "lucide-react";
import { useApp } from "../context/AppContext";
import { api, ApiError } from "../lib/api";
import { formatBytes, formatFullDateTime } from "../lib/format";
import type { BackupItem, StorageInfo } from "../types";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Badge, Switch } from "../components/ui/primitives";
import { useConfirm } from "../components/ui/modals";
import { useToast } from "../components/ui/toast";
import { SectionBlock } from "../components/settings/settingsShared";
import {
  ExternalApiRouteSection,
  LlmRouteSection,
  NmtRouteSection,
} from "../components/settings/RouteSettingsSections";
import { useProviderSwitchController } from "../components/settings/ProviderSwitchFlow";

export interface SettingsNavItem {
  value: string;
  label: string;
  icon: LucideIcon;
  keywords: string;
}

/** Shared navigation order/titles with native Swift SettingsView. */
export function buildSettingsNav(supportsLlama: boolean): SettingsNavItem[] {
  const items: SettingsNavItem[] = [
    { value: "nmt", label: "本地机翻", icon: Zap, keywords: "本地机翻 opus-mt ctranslate2 机翻 下载 自检 速度 档位 默认" },
  ];
  if (supportsLlama) {
    items.push({
      value: "llm",
      label: "本地大模型",
      icon: Cpu,
      keywords: "本地大模型 模型 llama plamo hy-mt3 下载 并发 速度 推理 自检",
    });
  }
  items.push(
    { value: "external", label: "第三方 API", icon: Network, keywords: "第三方 api 接口 密钥 地址 模型 连接 外部" },
    { value: "translation", label: "翻译偏好", icon: Languages, keywords: "翻译 偏好 参考文献 原文 保留" },
    { value: "data", label: "数据与存储", icon: Database, keywords: "数据 存储 备份 恢复 迁移 目录 位置 缓存 隐私" },
    { value: "advanced", label: "高级", icon: SlidersHorizontal, keywords: "高级 日志 失败 原因 重试 覆盖率 待确认" }
  );
  return items;
}

export function SettingsPage() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [navQuery, setNavQuery] = React.useState("");

  const { settings, updateSettings, appInfo, modelStatus, refreshModelStatus } = useApp();
  const supportsLlama = appInfo.supports_llama ?? modelStatus?.supports_llama ?? true;
  const navItems = React.useMemo(() => buildSettingsNav(supportsLlama), [supportsLlama]);

  const rawTabParam = params.get("tab") || "nmt";
  const mappedTab = rawTabParam === "model" ? "nmt" : rawTabParam === "reading" ? "translation" : rawTabParam;
  const tab = navItems.some((t) => t.value === mappedTab) ? mappedTab : "nmt";

  const confirm = useConfirm();
  const { toast } = useToast();
  const { requestSwitch, modal: providerSwitchModal } = useProviderSwitchController();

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
    void refreshModelStatus();
    if (tab === "data") void refreshData();
  }, [tab, refreshModelStatus, refreshData]);

  const setTab = (v: string) => setParams({ tab: v }, { replace: true });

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
            随后用备份内容还原文献库、译文、人工修改与设置。还原期间后台翻译短暂暂停。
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

  const activeNavItem = navItems.find((t) => t.value === tab) || navItems[0];
  const visibleNavItems = navItems.filter((t) => {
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

      <div className="flex-1 min-w-0 h-full overflow-y-auto bg-surface px-6 sm:px-12 py-7 sm:py-10">
        <div className="max-w-[840px] mx-auto">
          <div className="mb-8 flex items-center gap-3">
            <h1 className="text-[24px] font-semibold text-ink tracking-tight leading-tight">{activeNavItem.label}</h1>
            {tab === "nmt" && (
              <span className="rounded-full bg-accent-soft px-2.5 py-0.5 text-[11px] font-medium text-accent">默认路线</span>
            )}
          </div>

          {tab === "nmt" && <NmtRouteSection supportsLlama={supportsLlama} requestSwitch={requestSwitch} />}
          {tab === "llm" && supportsLlama && (
            <LlmRouteSection supportsLlama={supportsLlama} requestSwitch={requestSwitch} />
          )}
          {tab === "external" && (
            <ExternalApiRouteSection supportsLlama={supportsLlama} requestSwitch={requestSwitch} />
          )}

          {tab === "translation" && (
            <div className="space-y-12">
              <SectionBlock title="内容规则">
                <div className="divide-y divide-border">
                  <Switch
                    label="参考文献列表默认保留原文"
                    description="参考文献不送模型翻译，保留作者、期刊与 DOI，仍可手动编辑。"
                    checked={Boolean(settings.translation.preserve_references)}
                    onCheckedChange={(v) => updateSettings({ translation: { preserve_references: v } as any })}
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
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => api.storage().then(() => fetch("/api/data/reveal", { method: "POST" })).catch(() => {})}
                      >
                        <FolderOpen className="h-3.5 w-3.5" />
                        在访达中打开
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

              <SectionBlock title="纯本地与隐私说明">
                <p className="py-4 text-xs text-secondary leading-relaxed">
                  {supportsLlama
                    ? "纯本地模式下，正文翻译与图内 OCR 都在本机运行，本地 llama-server 只监听 127.0.0.1 并使用随机鉴权密钥。论文与译文数据库保存在上述数据目录中。"
                    : "文献 PDF 与译文数据库均保存在上述数据目录中，本地推理在本机完成，不依赖外部进程。"}
                </p>
              </SectionBlock>
            </div>
          )}
          {tab === "advanced" && <TranslationIssuesPanel />}
        </div>
      </div>
      {providerSwitchModal}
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
