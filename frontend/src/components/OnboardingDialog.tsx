import * as React from "react";
import {
  CheckCircle2,
  Circle,
  Cpu,
  HardDrive,
  Loader2,
  Lock,
  Play,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { useApp } from "../context/AppContext";
import { formatBytes } from "../lib/format";
import { Button } from "./ui/button";
import { Dialog, DialogBody, DialogContent, DialogFooter } from "./ui/dialog";
import { Badge } from "./ui/primitives";
import { api } from "../lib/api";
import { useToast } from "./ui/toast";

export function OnboardingDialog() {
  const {
    onboardingOpen,
    completeOnboarding,
    modelStatus,
    refreshModelStatus,
    installModel,
    cancelInstall,
    modelBusyAction,
    testModel,
  } = useApp();
  const { toast } = useToast();
  const [selectedKey, setSelectedKey] = React.useState("plamo-3-translate-0.8b-q4");
  const [localBusy, setLocalBusy] = React.useState(false);
  const proofRef = React.useRef<HTMLDivElement>(null);
  const autoTriedRef = React.useRef(false);

  React.useEffect(() => {
    if (modelStatus?.model_key) setSelectedKey(modelStatus.model_key);
  }, [modelStatus?.model_key]);

  React.useEffect(() => {
    if (!onboardingOpen) {
      autoTriedRef.current = false;
      return;
    }
    if (autoTriedRef.current) return;
    const st = modelStatus;
    if (!st) return;
    const isDownloading = Boolean(st.download?.active || st.state === "installing");
    const alreadyVerified = Boolean(st.self_test?.ok || st.verified);
    if (!isDownloading && st.model_installed && st.binary_installed && !alreadyVerified && !st.last_error) {
      autoTriedRef.current = true;
      setLocalBusy(true);
      (async () => {
        try {
          if (!st.server_running) {
            await api.startModel();
            await refreshModelStatus();
          }
          await testModel();
        } catch (err: any) {
          toast({ type: "error", title: "模型自动启动或自检未通过", description: err?.message });
        } finally {
          setLocalBusy(false);
          await refreshModelStatus();
        }
      })();
    }
  }, [onboardingOpen, modelStatus, refreshModelStatus, testModel, toast]);

  React.useLayoutEffect(() => {
    if (modelStatus?.self_test?.ok && onboardingOpen) {
      proofRef.current?.scrollIntoView({ behavior: "auto", block: "nearest" });
    }
  }, [modelStatus?.self_test?.ok, onboardingOpen]);

  if (!onboardingOpen) return null;

  const st = modelStatus;
  const downloading = Boolean(st?.download?.active || st?.state === "installing");
  const selfTestOk = Boolean(st?.self_test?.ok);
  const readyToUse = Boolean(
    st &&
      (st.model_installed || st.provider === "override" || st.provider === "ollama") &&
      (selfTestOk || st.verified)
  );
  const isByteDownloadPhase = downloading && (st?.download.phase === "model" || st?.download.phase === "runtime");

  const phaseText: Record<string, string> = {
    runtime: "正在下载 llama.cpp 本地推理引擎",
    model: "正在下载本地学术翻译模型",
    verify: "正在校验本地模型文件完整性（SHA-256）",
    starting: "正在本机内存中加载模型（无需下载）",
    self_test: "正在执行真实翻译自检",
    switching: "正在准备所选模型",
    done: "安装完成",
  };

  const handleStartAndTest = async () => {
    setLocalBusy(true);
    try {
      await api.startModel();
      await refreshModelStatus();
      await testModel();
    } catch (err: any) {
      toast({ type: "error", title: "模型启动或自检失败", description: err?.message });
    } finally {
      setLocalBusy(false);
      await refreshModelStatus();
    }
  };

  const handleTestOnly = async () => {
    setLocalBusy(true);
    try {
      await testModel();
    } finally {
      setLocalBusy(false);
      await refreshModelStatus();
    }
  };

  const stepIcon = (ok: boolean, active = false) =>
    ok ? (
      <CheckCircle2 className="h-4 w-4 text-accent shrink-0" />
    ) : active ? (
      <Loader2 className="h-4 w-4 text-accent animate-spin shrink-0" />
    ) : (
      <Circle className="h-4 w-4 text-muted shrink-0" />
    );

  const catalog = st?.catalog || [];
  const hw = st?.hardware;

  // Default traditional NMT route: lightweight (~80 MB) local OPUS-MT model, no 2 GB GGUF download required.
  if (st?.provider === "ct2_nmt" || (st?.provider_setting as string | undefined) === "ct2_nmt") {
    const nmtReady = Boolean((st as any)?.nmt_installed || (st as any)?.nmt?.installed);
    return (
      <Dialog open={onboardingOpen} onOpenChange={(open) => { if (!open) completeOnboarding(); }}>
        <DialogContent wide hideClose className="max-w-xl" onPointerDownOutside={(e) => e.preventDefault()}>
          <div className="border-b border-border px-7 pt-5 pb-4 relative">
            <div className="flex items-center gap-2 text-xs font-medium text-accent mb-2">
              <Lock className="h-3.5 w-3.5" />
              本地优先 · 完全离线推理
            </div>
            <h2 className="text-[20px] font-semibold text-ink">欢迎使用 Translex</h2>
            <p className="mt-1.5 text-sm text-secondary leading-relaxed">
              默认翻译引擎已预置为 <strong>CTranslate2 + OPUS-MT</strong> 本地机翻（int8 量化，模型仅约 80 MB），开箱即可极速翻译全文，无需下载 2GB 大模型。
            </p>
            <button type="button" aria-label="关闭引导" onClick={completeOnboarding} className="absolute right-5 top-5 rounded-md p-1.5 text-muted hover:bg-surface-subtle hover:text-ink">
              <X className="h-4 w-4" />
            </button>
          </div>
          <DialogBody className="px-7 py-4 space-y-3">
            <div className="rounded-lg border border-border bg-surface-subtle p-3.5 flex items-center justify-between">
              <div className="text-xs text-secondary">
                {nmtReady ? "本地机翻模型已安装并可用" : "首次翻译将自动下载模型（约 10 秒），也可立即预装"}
              </div>
              {downloading ? (
                <span className="text-xs text-accent flex items-center gap-1.5"><Loader2 className="h-3.5 w-3.5 animate-spin" /> 下载中 {(st?.download?.percent || 0).toFixed(0)}%</span>
              ) : !nmtReady ? (
                <Button size="sm" variant="outline" loading={localBusy} onClick={async () => {
                  setLocalBusy(true);
                  try {
                    await api.installNMT();
                    await refreshModelStatus();
                    toast({ type: "info", title: "已开始下载并自检本地机翻模型" });
                  } finally { setLocalBusy(false); }
                }}>
                  立即预装（80 MB）
                </Button>
              ) : (
                <CheckCircle2 className="h-4 w-4 text-accent" />
              )}
            </div>
          </DialogBody>
          <DialogFooter className="px-7 py-4 border-t border-border flex justify-end">
            <Button variant="default" onClick={completeOnboarding}>开始使用</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );
  }

  return (
    <Dialog open={onboardingOpen} onOpenChange={(open) => { if (!open) completeOnboarding(); }}>
      <DialogContent wide hideClose className="max-w-2xl" onPointerDownOutside={(e) => e.preventDefault()}>
        <div className="border-b border-border px-7 pt-4 pb-4 relative">
          <div className="flex items-center gap-2 text-xs font-medium text-accent mb-2">
            <Lock className="h-3.5 w-3.5" />
            本地优先 · 文献与译文不上传任何云端服务
          </div>
          <h2 className="text-[22px] font-semibold text-ink tracking-tight">欢迎使用 Translex</h2>
          <p className="mt-1.5 text-sm text-secondary leading-relaxed">
            {st?.model_installed && st?.binary_installed
              ? "已检测到本机已有的翻译模型与 llama.cpp 推理引擎，将直接复用本地文件启动，无需重新下载安装。"
              : "在开始翻译前，应用会使用部署在你 Mac 本地的专用学术翻译模型。以下检查与安装只需一次，日常打开即可直接阅读。"}
          </p>
          <button
            type="button"
            aria-label="关闭引导"
            onClick={completeOnboarding}
            className="absolute right-5 top-5 rounded-md p-1.5 text-muted hover:bg-surface-subtle hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <DialogBody className="space-y-4 px-7 py-4">
          {/* Environment summary */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="rounded-lg border border-border bg-surface-subtle/60 p-3 flex items-start gap-3">
              <Cpu className="h-4 w-4 text-secondary mt-0.5" />
              <div className="text-xs leading-relaxed">
                <div className="font-medium text-ink text-sm">
                  {hw ? `${hw.arch} · ${hw.total_ram_gb} GB 内存` : "正在读取硬件信息…"}
                </div>
                <div className="text-secondary mt-0.5">
                  {hw?.low_memory_device
                    ? "已启用低内存模式：单并发推理、量化 KV 缓存与自动内存保护。"
                    : "单并发低占用推理；默认锁定单个模型，不同时加载多个模型。"}
                </div>
              </div>
            </div>
            <div className="rounded-lg border border-border bg-surface-subtle/60 p-3 flex items-start gap-3">
              <HardDrive className="h-4 w-4 text-secondary mt-0.5" />
              <div className="text-xs leading-relaxed">
                <div className="font-medium text-ink text-sm">
                  {hw ? `磁盘可用 ${hw.disk_free_gb} GB` : "正在检查磁盘空间…"}
                </div>
                <div className="text-secondary mt-0.5">
                  模型下载地址为 Hugging Face / GitHub 官方发布源，仅下载模型时联网并校验官方 SHA-256。
                </div>
              </div>
            </div>
          </div>

          {/* Self-test proof */}
          {st?.self_test?.ok && st.self_test.sample_zh && (
            <div ref={proofRef} className="rounded-lg border border-accent-border bg-accent-soft/40 p-3.5 space-y-2">
              <div className="flex items-center gap-2 text-xs font-semibold text-accent">
                <Sparkles className="h-3.5 w-3.5" />
                真实本地推理自检通过
                {st.self_test.latency_ms !== undefined && (
                  <span className="font-normal text-secondary ml-1">耗时 {st.self_test.latency_ms} ms</span>
                )}
                {Boolean(st.self_test.memory_mb) && (
                  <span className="font-normal text-secondary ml-2">常驻内存约 {st.self_test.memory_mb} MB</span>
                )}
              </div>
              <div className="text-xs text-secondary leading-relaxed">
                <div>原文：{st.self_test.sample_source}</div>
                <div className="mt-1 text-ink font-medium">译文：{st.self_test.sample_zh}</div>
              </div>
            </div>
          )}

          {/* Model selection */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-sm font-semibold text-ink">选择本地翻译模型</h3>
              <span className="text-xs text-muted">日常翻译无需手动切换</span>
            </div>
            <div className="space-y-2" role="radiogroup" aria-label="本地翻译模型">
              {(catalog.length
                ? catalog
                : [
                    {
                      key: "plamo-3-translate-0.8b-q4",
                      short_name: "PLaMo 3 0.8B Q4_K_M",
                      name: "PLaMo 3 Translate 0.8B（llama 默认）",
                      size_bytes: 573126848,
                      recommended: true,
                      min_ram_gb: 3,
                      description: "llama 默认推荐。PFN PLaMo 3 Translate 0.8B 专用翻译模型，0.57GB 权重、速度快内存省；已做学术翻译调优。",
                      installed: false,
                    },
                    {
                      key: "hy-mt3-1.8b-q4",
                      short_name: "Hy-MT3 1.8B Q4_K_M",
                      name: "Hy-MT3 1.8B 低内存版（Q4_K_M）",
                      size_bytes: 1348432160,
                      recommended: false,
                      min_ram_gb: 6,
                      description: "同款模型 4-bit 量化，更省内存、生成更快，适合 6GB 内存同时运行其他应用。",
                      installed: false,
                    },
                  ]
              ).map((m) => {
                const selected = selectedKey === m.key;
                return (
                  <label
                    key={m.key}
                    className={`flex items-start gap-3 rounded-lg border p-3 cursor-pointer transition-colors ${
                      selected ? "border-accent bg-accent-soft/45" : "border-border bg-surface hover:bg-surface-subtle/50"
                    } ${downloading ? "opacity-70 cursor-not-allowed" : ""}`}
                  >
                    <input
                      type="radio"
                      name="onboarding-model"
                      value={m.key}
                      checked={selected}
                      disabled={downloading}
                      onChange={() => setSelectedKey(m.key)}
                      className="mt-1"
                    />
                    <div className="flex-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-medium text-ink">{m.name}</span>
                        {m.recommended && <Badge tone="accent">默认推荐</Badge>}
                        {m.installed && <Badge tone="outline">已下载</Badge>}
                      </div>
                      <p className="mt-1 text-xs text-secondary leading-relaxed">{m.description}</p>
                      <div className="mt-1 text-[11px] text-muted">
                        下载大小约 {formatBytes(m.size_bytes)} · 最低内存建议 {m.min_ram_gb} GB
                      </div>
                    </div>
                  </label>
                );
              })}
            </div>
          </div>

          {/* Checklist */}
          <div className="rounded-lg border border-border divide-y divide-border text-xs">
            <div className="flex items-center justify-between px-3 py-1.5">
              <span className="flex items-center gap-2.5 text-ink">
                {stepIcon(Boolean(st?.binary_installed), downloading)}
                llama.cpp 本地推理引擎（免命令行配置）
              </span>
              <span className="text-secondary">{st?.binary_installed ? "已就绪" : "待自动安装"}</span>
            </div>
            <div className="flex items-center justify-between px-3 py-1.5">
              <span className="flex items-center gap-2.5 text-ink">
                {stepIcon(Boolean(st?.model_installed), downloading)}
                翻译模型文件与官方 SHA-256 完整性校验
              </span>
              <span className="text-secondary">{st?.model_installed ? "已下载并验证" : "待下载"}</span>
            </div>
            <div className="flex items-center justify-between px-3 py-1.5">
              <span className="flex items-center gap-2.5 text-ink">
                {stepIcon(selfTestOk || Boolean(st?.verified), modelBusyAction === "test" || localBusy || st?.download.phase === "self_test")}
                真实学术句子翻译自检（数值、引用、DOI 完整性）
              </span>
              <span className="text-secondary">{selfTestOk || st?.verified ? "已通过" : "待测试"}</span>
            </div>
          </div>

          {/* Live progress */}
          {downloading && st && (
            <div className="rounded-lg border border-accent-border bg-accent-soft/40 p-4 space-y-2.5">
              <div className="flex items-center justify-between text-sm">
                <span className="font-medium text-ink flex items-center gap-2">
                  <Loader2 className="h-4 w-4 animate-spin text-accent" />
                  {phaseText[st.download.phase] || "正在准备本地模型"}
                </span>
                <span className="tabular-nums text-xs text-secondary">{st.download.percent.toFixed(1)}%</span>
              </div>
              <div className="h-2 w-full rounded-full bg-surface overflow-hidden">
                <div
                  className="h-full bg-accent transition-all duration-300 rounded-full"
                  style={{ width: `${Math.max(2, st.download.percent)}%` }}
                />
              </div>
              {isByteDownloadPhase ? (
                <div className="flex items-center justify-between text-xs text-secondary">
                  <span>
                    {st.download.total_bytes > 0
                      ? `${formatBytes(st.download.downloaded_bytes)} / ${formatBytes(st.download.total_bytes)}`
                      : "准备中"}
                  </span>
                  {st.download.speed_bps > 0 && (
                    <span>{formatBytes(st.download.speed_bps)}/s</span>
                  )}
                </div>
              ) : (
                <div className="text-xs text-secondary leading-relaxed">
                  {st.download.phase === "starting"
                    ? "正在将模型权重加载到本机内存并预热推理引擎，通常需要数秒到数十秒；此过程不联网下载，可随时点击右侧取消。"
                    : st.download.phase === "self_test"
                    ? "模型已加载，正在用学术原句执行真实本地推理并校验数值、引用与 DOI 完整性…"
                    : "正在校验本地模型与运行时文件的 SHA-256 哈希，完成后立即启动。"}
                </div>
              )}
            </div>
          )}

          {st?.last_error && !downloading && (
            <div className="rounded-[8px] border border-border bg-surface-subtle p-3.5 text-xs text-ink leading-relaxed">
              <div className="font-medium mb-1">模型服务提示</div>
              <div className="break-words">{st.last_error}</div>
            </div>
          )}
        </DialogBody>

        <DialogFooter className="justify-between px-7 py-4">
          <Button variant="ghost" onClick={completeOnboarding} disabled={false}>
            稍后再说，先浏览文献库
          </Button>
          <div className="flex flex-wrap items-center gap-2">
            {downloading ? (
              <Button variant="outline" onClick={cancelInstall}>
                <Square className="h-3.5 w-3.5" />
                {isByteDownloadPhase ? "取消下载" : "取消当前任务"}
              </Button>
            ) : readyToUse ? (
              <>
                <Button variant="outline" loading={modelBusyAction === "test"} onClick={handleTestOnly}>
                  重新测试模型
                </Button>
                <Button variant="default" onClick={completeOnboarding}>
                  <CheckCircle2 className="h-4 w-4" />
                  完成，开始使用
                </Button>
              </>
            ) : st?.model_installed && st.binary_installed ? (
              <Button variant="default" loading={localBusy} onClick={st.server_running ? handleTestOnly : handleStartAndTest}>
                <Play className="h-3.5 w-3.5" />
                {st.server_running ? "运行翻译自检" : "启动模型并自检"}
              </Button>
            ) : (
              <Button variant="default" onClick={() => installModel(selectedKey)}>
                <Sparkles className="h-3.5 w-3.5" />
                一键安装并测试本地模型
              </Button>
            )}
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
