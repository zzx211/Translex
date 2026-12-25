import * as React from "react";
import { useApp } from "../../context/AppContext";
import { api } from "../../lib/api";
import { formatBytes } from "../../lib/format";
import type { ModelCatalogItem } from "../../types";
import { Button } from "../ui/button";
import { Input, Select } from "../ui/input";
import { ProgressBar, Switch } from "../ui/primitives";
import { useConfirm } from "../ui/modals";
import { AdvancedBox, SectionBlock, SegmentedOptions } from "./settingsShared";
import { ProviderOCRPanel } from "./ProviderOCRPanel";

export interface RouteSectionProps {
  supportsLlama: boolean;
  requestSwitch: (to: string, action: (autoStopLlama: boolean) => Promise<void>) => Promise<boolean>;
}

export function NmtRouteSection({ supportsLlama, requestSwitch }: RouteSectionProps) {
  const { settings, updateSettings, modelStatus, refreshModelStatus } = useApp();
  const ms = modelStatus;
  const isActive = (ms?.provider || settings.model.provider) === "ct2_nmt";
  const nmtReady = Boolean(ms?.nmt_installed || (ms?.nmt as any)?.installed);
  const isDownloading = ms?.state === "installing" || Boolean(ms?.download?.active);
  const beamSize = Number((settings.model as any).nmt_beam_size ?? 2);
  const autoDownload = (settings.model as any).nmt_auto_download !== false;

  const [busy, setBusy] = React.useState(false);
  const [selfTesting, setSelfTesting] = React.useState(false);
  const [selfTestOk, setSelfTestOk] = React.useState<boolean | null>(null);
  const [selfTestMessage, setSelfTestMessage] = React.useState("");
  const [selfTestSample, setSelfTestSample] = React.useState("");
  const [message, setMessage] = React.useState("");

  const activateNmt = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const ok = await requestSwitch("ct2_nmt", async (autoStop) => {
        await api.updateSettingsWithOptions({ model: { provider: "ct2_nmt" } }, autoStop);
      });
      if (ok) setMessage("已启用 CTranslate2 + OPUS-MT 本地机翻。");
      await refreshModelStatus();
    } finally {
      setBusy(false);
    }
  };

  const downloadNmt = async () => {
    if (busy) return;
    const prevProvider = ms?.provider || settings.model.provider || "ct2_nmt";
    setBusy(true);
    try {
      let usedAutoStop = true;
      const ok = await requestSwitch("ct2_nmt", async (autoStop) => {
        usedAutoStop = autoStop;
        await api.updateSettingsWithOptions({ model: { provider: "ct2_nmt" } }, autoStop);
      });
      if (!ok) {
        setMessage(isActive ? "已取消下载。" : "已取消切换，未开始下载机翻模型。");
        return;
      }
      await api.installNMT(usedAutoStop && prevProvider === "llama_cpp");
      await refreshModelStatus();
      setMessage("已开始准备本地机翻模型（含自动下载与真实翻译自检）…");
      for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 1000));
        await refreshModelStatus();
        // Check freshest status from API to avoid stale closure.
        try {
          const st = await api.modelStatus();
          if (!st.download?.active && st.state !== "installing") break;
        } catch {
          break;
        }
      }
      const finalMs = await api.modelStatus().catch(() => null);
      const readyNow = Boolean(finalMs?.nmt_installed || (finalMs?.nmt as any)?.installed);
      setMessage(
        readyNow
          ? "本地机翻模型已安装并通过翻译自检，现在已是默认翻译路线。"
          : finalMs?.last_error || "模型准备已结束，可重试下载。"
      );
      await refreshModelStatus();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "下载未完成");
    } finally {
      setBusy(false);
    }
  };

  const runSelfTest = async () => {
    if (selfTesting) return;
    setSelfTesting(true);
    setMessage("正在执行翻译自检…");
    try {
      const r = await api.testModel();
      setSelfTestOk(Boolean(r?.ok));
      setSelfTestSample(r?.sample_zh || "");
      setSelfTestMessage(
        r?.ok
          ? `自检通过${typeof r.latency_ms === "number" ? `（${Math.round(r.latency_ms)} ms）` : ""}`
          : r?.message || "自检未通过"
      );
      setMessage(r?.message || (r?.ok ? "模型自检通过" : "自检未通过"));
      await refreshModelStatus();
    } catch (e) {
      setSelfTestOk(false);
      setMessage(e instanceof Error ? e.message : "自检未完成");
    } finally {
      setSelfTesting(false);
    }
  };

  return (
    <div className="space-y-10" data-testid="nmt-provider-panel">
      <SectionBlock title="推理引擎">
        <div className="divide-y divide-border">
          <div className="py-4 first:pt-3 flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-1.5 min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className={`h-2 w-2 rounded-full ${nmtReady ? "bg-accent" : "bg-muted"}`} />
                <span className="text-sm text-ink font-medium">
                  {nmtReady ? "OPUS-MT 本地机翻模型已就绪（CTranslate2 int8）" : "OPUS-MT 模型尚未下载（约 80 MB）"}
                </span>
                {ms?.verified && <span className="text-xs text-muted">已通过自检</span>}
              </div>
              <div className="flex flex-wrap items-center gap-2.5 text-xs text-muted">
                <span>
                  {isActive
                    ? supportsLlama
                      ? "当前已接管全文翻译 · 本地 llama 保持停止"
                      : "当前已接管全文翻译 · 纯 CPU 本地机翻"
                    : "当前未接管翻译（点右侧按钮设为默认）"}
                </span>
                {!isActive && (
                  <Button size="xs" variant="secondary" onClick={activateNmt} disabled={busy}>
                    设为默认机翻
                  </Button>
                )}
              </div>
            </div>
          </div>
          <div className="py-3.5 text-xs text-muted leading-relaxed">
            纯本地 CPU 推理，无需显卡和常驻服务；自动保留公式、LaTeX、引用编号、URL 与 DOI。
          </div>
        </div>
      </SectionBlock>

      <SectionBlock
        title="模型文件（OPUS-MT en → zh）"
        actions={
          nmtReady && !isDownloading ? (
            <Button size="sm" variant="secondary" onClick={downloadNmt} disabled={busy} data-testid="nmt-reinstall-btn">
              重新下载
            </Button>
          ) : undefined
        }
      >
        {isDownloading ? (
          <div className="py-4 space-y-2.5">
            <div className="flex justify-between text-xs text-secondary">
              <span className="truncate pr-4">{ms?.download?.filename || "正在下载模型文件…"}</span>
              <span className="tabular-nums text-accent font-medium">{Number(ms?.download?.percent || 0).toFixed(1)}%</span>
            </div>
            <ProgressBar value={Number(ms?.download?.percent || 0)} />
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <span className="text-[11px] text-muted">支持断点续传与 SHA-256 校验，下载后自动执行真实翻译自检。</span>
              <Button size="xs" variant="secondary" onClick={() => api.cancelInstall().then(() => refreshModelStatus())}>
                取消
              </Button>
            </div>
          </div>
        ) : (
          <div className="py-3 flex flex-wrap items-center gap-2">
            {!nmtReady && (
              <Button variant="default" size="sm" onClick={downloadNmt} disabled={busy} data-testid="nmt-install-btn">
                下载并设为默认机翻
              </Button>
            )}
            {nmtReady && !isActive && (
              <Button variant="default" size="sm" onClick={activateNmt} disabled={busy}>
                启用本地机翻
              </Button>
            )}
            {nmtReady && isActive && (
              <span className="text-xs text-secondary">模型已安装于统一数据目录 models/ct2/ 下，开箱即用。</span>
            )}
          </div>
        )}
        <Switch
          label="首次翻译时若未安装则自动下载（默认开启）"
          checked={autoDownload}
          disabled={busy}
          onCheckedChange={(v) => updateSettings({ model: { nmt_auto_download: v } as any })}
        />
      </SectionBlock>

      <SectionBlock title="速度与精度档位">
        <div className="py-4 space-y-3">
          <SegmentedOptions
            ariaLabel="机翻解码速度档位"
            value={beamSize}
            options={[
              { value: 1, label: "快速（贪心解码）" },
              { value: 2, label: "均衡（默认）" },
              { value: 4, label: "高质量（宽束搜索）" },
            ]}
            disabled={busy}
            onChange={(v) => {
              void updateSettings({ model: { nmt_beam_size: v } as any }).then(() => {
                setMessage("速度档位已保存（对后续翻译立即生效）。");
              });
            }}
          />
          <p className="text-xs text-muted">均衡档速度与精度兼顾，纯 CPU int8 离线推理。</p>
        </div>
      </SectionBlock>

      <SectionBlock title="运行自检">
        <div className="py-4 space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <Button size="sm" variant="secondary" onClick={runSelfTest} loading={selfTesting} data-testid="nmt-test-btn">
              运行翻译自检
            </Button>
            {selfTestOk !== null && (
              <span className={`text-xs font-medium ${selfTestOk ? "text-accent" : "text-secondary"}`}>
                {selfTestOk ? "自检通过" : "未通过"}
              </span>
            )}
          </div>
          {selfTestMessage && (
            <div
              data-testid="nmt-selftest-result"
              className="rounded-[8px] bg-surface-subtle px-3 py-2.5 text-xs text-secondary space-y-1"
            >
              <p>{selfTestMessage}</p>
              {selfTestSample && <p className="text-ink leading-relaxed">{selfTestSample}</p>}
            </div>
          )}
        </div>
      </SectionBlock>

      {message && <p className="text-xs text-secondary leading-relaxed break-words">{message}</p>}
      {ms?.last_error && !isDownloading && <p className="text-xs text-muted leading-relaxed">{ms.last_error}</p>}

      {supportsLlama && (
        <AdvancedBox label="高级设置">
          <ProviderOCRPanel route="nmt" />
        </AdvancedBox>
      )}

      <p className="text-[11px] text-muted leading-relaxed">
        {supportsLlama
          ? "提示：本地机翻追求极速与离线稳定；如需更高学术润色质量，可随时切换「本地大模型」或「第三方 API」。"
          : "提示：本版本为 Intel 精简版；如需更高语言润色质量可切换「第三方 API」。"}
      </p>
    </div>
  );
}

function catalogSizeGb(sizeBytes: number): string {
  return `${(Number(sizeBytes || 0) / 1_000_000_000).toFixed(2)} GB`;
}

export function LlmRouteSection({ supportsLlama, requestSwitch }: RouteSectionProps) {
  const { settings, updateSettings, modelStatus, refreshModelStatus } = useApp();
  const confirm = useConfirm();
  const ms = modelStatus;
  const currentProvider = ms?.provider || settings.model.provider || "llama_cpp";
  const modelRunning = ms?.state === "running" || Boolean(ms?.server_running);
  const isDownloading = ms?.state === "installing" || Boolean(ms?.download?.active);

  const [busy, setBusy] = React.useState(false);
  const [message, setMessage] = React.useState("");
  const [testSample, setTestSample] = React.useState("");
  const [switchingModel, setSwitchingModel] = React.useState(false);
  const [switchMessage, setSwitchMessage] = React.useState("");

  if (!supportsLlama) return null;

  const providerLabel =
    currentProvider === "ct2_nmt"
      ? "CTranslate2 + OPUS-MT 本地机翻"
      : currentProvider === "external_api"
      ? "第三方 API"
      : currentProvider === "ollama"
      ? "本地 Ollama"
      : "内置 llama.cpp 本地大模型";

  const statusLine = !ms
    ? "正在读取本地模型状态…"
    : currentProvider === "ct2_nmt"
    ? "本地 llama 已停止（当前默认使用 CTranslate2 本地机翻）"
    : currentProvider === "external_api"
    ? "本地 llama 已停止（当前正使用第三方 API）"
    : ms.custom_model_active
    ? "当前使用自定义模型路径文件"
    : modelRunning
    ? "本地模型运行中"
    : "本地模型未运行（翻译任务触发或点击启动时按需加载）";

  const switchProviderToLlm = async () => {
    setBusy(true);
    try {
      const ok = await requestSwitch("llama_cpp", async (autoStop) => {
        await api.updateSettingsWithOptions({ model: { provider: "llama_cpp" } }, autoStop);
      });
      if (ok) setMessage("已启用内置本地 llama.cpp 大模型");
      await refreshModelStatus();
    } finally {
      setBusy(false);
    }
  };

  const handleCatalogSwitch = async (m: ModelCatalogItem) => {
    const installed = Boolean(m.installed);
    const hasBinary = Boolean(ms?.binary_installed);
    const confirmText = installed && hasBinary ? "切换模型" : "下载并启用";
    const desc =
      installed && hasBinary
        ? "将卸载当前模型并加载所选模型（约需 10–30 秒），完成后自动执行翻译自检。正在排队的翻译任务会自动继续。"
        : installed
        ? "本机尚未安装 llama.cpp 推理运行时，将自动下载推理运行时（约 18 MB）并加载该模型、执行自检。"
        : `所选模型尚未下载（约 ${catalogSizeGb(m.size_bytes)}）${hasBinary ? "" : "，且将一并下载推理运行时"}，会自动下载、校验 SHA-256、启动并自检。`;
    const okConfirm = await confirm({
      title: `切换到 ${m.short_name}？`,
      description: desc,
      confirmText,
    });
    if (!okConfirm) return;

    const accepted = await requestSwitch("llama_cpp", async (autoStop) => {
      await api.updateSettingsWithOptions({ model: { provider: "llama_cpp" } }, autoStop);
    });
    if (!accepted) {
      setSwitchMessage("已取消切换。");
      return;
    }

    setSwitchingModel(true);
    setSwitchMessage(`正在准备本地模型 ${m.short_name}…`);
    try {
      if (!hasBinary || !installed) {
        await api.installModel(m.key);
      } else {
        await api.switchModel(m.key);
      }
      await refreshModelStatus();
      for (let i = 0; i < 300; i++) {
        const cur = await api.modelStatus().catch(() => null);
        if (!cur) break;
        const active = Boolean(cur.download?.active);
        const st = cur.state || "";
        if (!active && st !== "starting" && st !== "installing") {
          setSwitchingModel(false);
          if (st === "running") {
            setSwitchMessage(`本地模型已就绪（${m.short_name}），自检通过。`);
          } else if (cur.last_error) {
            setSwitchMessage(`模型准备未完成：${cur.last_error}`);
          } else {
            setSwitchMessage(`本地模型已安装完成（当前状态：${st}）。`);
          }
          await refreshModelStatus();
          return;
        }
        await new Promise((r) => setTimeout(r, 1500));
      }
      setSwitchingModel(false);
      setSwitchMessage("模型任务仍在后台进行，可稍后查看进度。");
      await refreshModelStatus();
    } catch (e) {
      setSwitchingModel(false);
      setSwitchMessage(e instanceof Error ? e.message : "模型切换未完成");
    }
  };

  const runSimple = async (fn: () => Promise<any>, okText: string) => {
    setBusy(true);
    try {
      await fn();
      setMessage(okText);
      await refreshModelStatus();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "操作未完成");
    } finally {
      setBusy(false);
    }
  };

  const runSelfTest = async () => {
    setBusy(true);
    try {
      const r = await api.testModel();
      setMessage(r?.ok ? `自检通过（${Math.round(r.latency_ms || 0)} ms）` : r?.message || "自检未通过");
      setTestSample(r?.sample_zh || "");
      await refreshModelStatus();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "自检未完成");
      setTestSample("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-10" data-testid="llm-provider-panel">
      <SectionBlock title="本地推理状态">
        <div className="py-4 space-y-2.5">
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${modelRunning ? "bg-accent" : "bg-muted"}`} />
            <span className="text-sm text-ink">{statusLine}</span>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
            <span>当前提供方：{providerLabel}</span>
            {currentProvider !== "llama_cpp" && (
              <Button size="xs" variant="secondary" onClick={switchProviderToLlm} disabled={busy}>
                改用本地大模型
              </Button>
            )}
          </div>
        </div>
      </SectionBlock>

      <SectionBlock title="本地模型版本">
        <div className="divide-y divide-border">
          {(ms?.catalog || []).map((m) => {
            const isCurrent = Boolean(m.selected && currentProvider === "llama_cpp" && !ms?.custom_model_active);
            const isDefaultLocalSpec = Boolean(m.selected && currentProvider !== "llama_cpp");
            return (
              <div key={m.key} className="py-4 flex flex-wrap items-center justify-between gap-4">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[14px] font-medium text-ink">{m.name}</span>
                    {(isCurrent || isDefaultLocalSpec) && (
                      <span className="inline-flex items-center rounded-full bg-accent-soft px-2 py-0.5 text-[11px] font-medium text-accent">
                        {isCurrent ? "当前使用" : "默认本地型号"}
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-muted">
                    {catalogSizeGb(m.size_bytes)} · 建议内存 {m.min_ram_gb} GB · {m.installed ? "已下载" : "未下载"}
                  </p>
                </div>
                {!isCurrent && (
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={switchingModel || busy}
                    onClick={() => handleCatalogSwitch(m)}
                  >
                    {m.installed && ms?.binary_installed ? "切换到此模型" : m.installed ? "启用到此模型" : "下载并启用"}
                  </Button>
                )}
              </div>
            );
          })}
          {!ms?.catalog?.length && <div className="py-4 text-xs text-muted">正在读取本地模型列表…</div>}
        </div>

        {(switchingModel || isDownloading) && (
          <div className="py-4 space-y-2">
            <div className="flex items-center gap-3">
              <ProgressBar value={Number(ms?.download?.percent || 0)} className="flex-1" />
              <span className="text-xs text-secondary tabular-nums">{Math.round(Number(ms?.download?.percent || 0))}%</span>
            </div>
            <p className="text-xs text-secondary">{ms?.download?.filename || switchMessage || "正在下载/加载模型并执行真实翻译自检…"}</p>
          </div>
        )}
        {switchMessage && <p className="py-2 text-xs text-secondary leading-relaxed break-words">{switchMessage}</p>}
      </SectionBlock>

      <SectionBlock title="翻译速度与并发">
        <div className="py-4 space-y-3">
          <div className="flex flex-wrap items-center gap-6">
            <label className="flex items-center gap-2.5 text-xs text-secondary">
              并发批数
              <Select
                aria-label="并发批数"
                value={Number(settings.model.max_concurrency ?? 1)}
                onChange={(e) =>
                  void updateSettings({ model: { max_concurrency: Number(e.target.value) } as any }).then(() =>
                    setMessage("翻译速度设置已保存（对后续翻译任务立即生效；并发切换在下次启动本地模型时应用槽位数）")
                  )
                }
              >
                <option value={1}>1（单批稳妥）</option>
                <option value={2}>2（双批并发）</option>
              </Select>
            </label>
            <label className="flex items-center gap-2.5 text-xs text-secondary">
              每批句数
              <Select
                aria-label="每批句数"
                value={Number(settings.model.batch_sentences ?? 5)}
                onChange={(e) =>
                  void updateSettings({ model: { batch_sentences: Number(e.target.value) } as any }).then(() =>
                    setMessage("翻译速度设置已保存（对后续翻译任务立即生效；并发切换在下次启动本地模型时应用槽位数）")
                  )
                }
              >
                <option value={5}>5 句</option>
                <option value={8}>8 句</option>
                <option value={10}>10 句</option>
              </Select>
            </label>
          </div>
          <p className="text-xs text-muted">PLaMo 默认使用 4 路并发翻译；Hy-MT3 在 16GB 及以上机型推荐「并发 2 + 每批 8 句」。</p>
        </div>
      </SectionBlock>

      <SectionBlock title="模型控制与自检">
        <div className="py-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => runSimple(() => api.startModel(), "已启动本地模型")}>
              启动本地模型
            </Button>
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => runSimple(() => api.stopModel(), "已停止本地模型")}>
              停止本地模型
            </Button>
            <Button size="sm" variant="default" onClick={runSelfTest} loading={busy}>
              真实翻译自检
            </Button>
          </div>
          {message && <p className="text-xs text-secondary leading-relaxed break-words">{message}</p>}
          {testSample && (
            <div className="rounded-[8px] bg-surface-subtle px-3 py-2.5 text-xs text-ink leading-relaxed">
              译文示例：{testSample}
            </div>
          )}
        </div>
      </SectionBlock>

      <AdvancedBox label="高级设置">
        <ProviderOCRPanel route="llama" />
      </AdvancedBox>
    </div>
  );
}

export function ExternalApiRouteSection({ supportsLlama, requestSwitch }: RouteSectionProps) {
  const { settings, updateSettings, modelStatus, refreshModelStatus, ready } = useApp();
  const m = settings.model;
  const msProvider = modelStatus?.provider || m.provider || "ct2_nmt";
  const isExternalActive = msProvider === "external_api";

  const [baseUrl, setBaseUrl] = React.useState(String(m.external_base_url || ""));
  const [modelName, setModelName] = React.useState(String(m.external_model || ""));
  const [apiKey, setApiKey] = React.useState("");
  const [keySet, setKeySet] = React.useState(Boolean(m.external_api_key_set));
  const dirtyRef = React.useRef(false);
  const [availModels, setAvailModels] = React.useState<string[]>(
    Array.isArray(modelStatus?.external_api?.models) ? modelStatus!.external_api!.models : []
  );

  React.useEffect(() => {
    // Never clobber user edits (or overwrite with DEFAULT_SETTINGS before initial load lands).
    if (!dirtyRef.current) {
      setBaseUrl(String(m.external_base_url || ""));
      setModelName(String(m.external_model || ""));
    }
    setKeySet(Boolean(m.external_api_key_set));
  }, [m.external_base_url, m.external_model, m.external_api_key_set, ready]);

  React.useEffect(() => {
    const list = modelStatus?.external_api?.models;
    if (Array.isArray(list) && list.length > 0) setAvailModels(list);
  }, [modelStatus?.external_api?.models]);

  const [busy, setBusy] = React.useState<string | null>(null);
  const [probeMessage, setProbeMessage] = React.useState("");
  const [message, setMessage] = React.useState("");
  const [selfTestMessage, setSelfTestMessage] = React.useState("");
  const [sampleZh, setSampleZh] = React.useState("");

  const buildModelPatch = (enableExternal: boolean): Record<string, unknown> => {
    const patch: Record<string, unknown> = {
      external_base_url: baseUrl.trim(),
      external_model: modelName.trim(),
    };
    if (enableExternal) patch.provider = "external_api";
    if (apiKey.trim()) patch.external_api_key = apiKey.trim();
    return patch;
  };

  const validateUrl = (): boolean => {
    if (!baseUrl.trim()) {
      setMessage("请先填写第三方 API 地址（Base URL）");
      return false;
    }
    return true;
  };

  const handleSaveEnable = async () => {
    if (!validateUrl() || busy) return;
    setBusy("save");
    try {
      const ok = await requestSwitch("external_api", async (autoStop) => {
        await api.updateSettingsWithOptions({ model: buildModelPatch(true) as any }, autoStop);
      });
      if (ok) {
        if (apiKey.trim()) setKeySet(true);
        setApiKey("");
        setMessage(
          supportsLlama
            ? "已保存并启用第三方 API（本地 llama 已按选择处理）"
            : "已保存并启用第三方 API"
        );
        await refreshModelStatus();
      } else {
        setMessage("已取消启用第三方 API。");
      }
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(null);
    }
  };

  const handleProbe = async () => {
    if (!validateUrl() || busy) return;
    setBusy("probe");
    try {
      const body: Record<string, unknown> = {
        base_url: baseUrl.trim(),
        model: modelName.trim(),
      };
      if (apiKey.trim()) body.api_key = apiKey.trim();
      const r = await api.probeExternalApi(body);
      setProbeMessage(r?.message || "");
      if (Array.isArray(r?.models)) setAvailModels(r.models);
      if (r?.ok) {
        // Save URL/model/key WITHOUT provider key (probe must never switch provider implicitly).
        await api.updateSettings({ model: buildModelPatch(false) as any });
        if (apiKey.trim()) setKeySet(true);
        setApiKey("");
        await refreshModelStatus();
      }
    } catch (e) {
      setProbeMessage(e instanceof Error ? e.message : "连接检测未完成");
    } finally {
      setBusy(null);
    }
  };

  const handleSelfTest = async () => {
    if (!validateUrl() || busy) return;
    setBusy("selftest");
    try {
      const ok = await requestSwitch("external_api", async (autoStop) => {
        await api.updateSettingsWithOptions({ model: buildModelPatch(true) as any }, autoStop);
      });
      if (!ok) return;
      if (apiKey.trim()) setKeySet(true);
      setApiKey("");
      const r = await api.testModel();
      setSelfTestMessage(r?.ok ? `自检通过（${Math.round(r.latency_ms || 0)} ms）` : r?.message || "自检未通过");
      setSampleZh(r?.sample_zh || "");
      await refreshModelStatus();
    } catch (e) {
      setSelfTestMessage(e instanceof Error ? e.message : "自检未完成");
      setSampleZh("");
    } finally {
      setBusy(null);
    }
  };

  const handleClearKey = async () => {
    if (busy) return;
    setBusy("clear");
    try {
      await updateSettings({ model: { external_api_key_clear: true } as any });
      setKeySet(false);
      setApiKey("");
      setMessage("已清除保存的第三方密钥");
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "清除未完成");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-10" data-testid="external-api-card">
      <div className="space-y-3">
        <div className="flex items-center gap-2">
          <span className={`h-2 w-2 rounded-full ${isExternalActive ? "bg-accent" : "bg-muted/60"}`} />
          <span className="text-sm text-secondary">
            {isExternalActive
              ? supportsLlama
                ? "第三方 API 已启用（本地 llama 已停止）"
                : "第三方 API 已启用"
              : "第三方 API 当前未启用（当前未接管翻译）"}
          </span>
        </div>
        <p className="text-xs text-muted leading-relaxed">
          {supportsLlama
            ? "仅在点击「保存并启用」后启用第三方接口并自动停止本地 llama；「检测连接并获取模型」仅测试接口连通性，不会切换模型。"
            : "仅在点击「保存并启用」后启用第三方接口；「检测连接并获取模型」仅测试接口连通性，不会切换翻译方式。"}
        </p>
      </div>

      <SectionBlock title="接口配置">
        <div className="space-y-5 pt-4">
          <div className="space-y-2">
            <label htmlFor="external-base-url-input" className="block text-[13px] font-medium text-ink">
              第三方 API 地址（Base URL）
            </label>
            <Input
              id="external-base-url-input"
              data-testid="external-base-url-input"
              value={baseUrl}
              disabled={!ready}
              onChange={(e) => { dirtyRef.current = true; setBaseUrl(e.target.value); }}
              placeholder="http://192.168.1.100:8888/v1"
            />
          </div>

          <div className="space-y-2">
            <label htmlFor="external-model-input" className="block text-[13px] font-medium text-ink">
              模型名称（model id）
            </label>
            <Input
              id="external-model-input"
              data-testid="external-model-input"
              value={modelName}
              disabled={!ready}
              onChange={(e) => { dirtyRef.current = true; setModelName(e.target.value); }}
              placeholder="Hy-MT3-7B-Q4_K_M"
            />
          </div>

          {availModels.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <span className="text-xs text-secondary">接口返回的可用模型</span>
              <Select aria-label="接口返回的可用模型" value={modelName} onChange={(e) => setModelName(e.target.value)} className="min-w-[240px]">
                {Array.from(new Set([modelName, ...availModels].filter(Boolean)))
                  .sort()
                  .map((id) => (
                    <option key={id} value={id}>
                      {id}
                    </option>
                  ))}
              </Select>
            </div>
          )}

          <div className="space-y-2">
            <label htmlFor="external-api-key-input" className="block text-[13px] font-medium text-ink">
              {keySet ? "API Key（已保存）" : "API Key"}
            </label>
            <div className="flex items-center gap-2">
              <Input
                id="external-api-key-input"
                data-testid="external-api-key-input"
                type="password"
                value={apiKey}
                disabled={!ready}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={keySet ? "留空保持原密钥不变" : "输入 Bearer 密钥（可选）"}
              />
              {keySet && (
                <Button size="sm" variant="secondary" onClick={handleClearKey} disabled={Boolean(busy)}>
                  清除
                </Button>
              )}
            </div>
            <p className="text-xs text-muted">密钥仅保存在本机数据库，界面不回显明文。</p>
          </div>
        </div>
      </SectionBlock>

      <div className="flex flex-wrap items-center gap-2.5">
        <Button variant="default" onClick={handleSaveEnable} loading={busy === "save"} disabled={!ready || (Boolean(busy) && busy !== "save")} data-testid="external-save-btn">
          保存并启用
        </Button>
        <Button variant="secondary" onClick={handleProbe} loading={busy === "probe"} disabled={!ready || (Boolean(busy) && busy !== "probe")} data-testid="external-probe-btn">
          检测连接并获取模型
        </Button>
        <Button variant="secondary" onClick={handleSelfTest} loading={busy === "selftest"} disabled={!ready || (Boolean(busy) && busy !== "selftest")} data-testid="external-selftest-btn">
          真实翻译自检
        </Button>
      </div>

      <div className="space-y-3">
        {probeMessage && (
          <p data-testid="external-probe-result" className="text-xs text-secondary leading-relaxed break-words">
            {probeMessage}
          </p>
        )}
        {message && <p className="text-xs text-secondary leading-relaxed break-words">{message}</p>}
        {selfTestMessage && (
          <div data-testid="external-selftest-result" className="space-y-2 text-xs">
            <p className="text-secondary">{selfTestMessage}</p>
            {sampleZh && (
              <div className="rounded-[8px] bg-surface-subtle px-3 py-2.5 text-ink leading-relaxed">译文：{sampleZh}</div>
            )}
          </div>
        )}
      </div>

      {supportsLlama && (
        <AdvancedBox label="高级设置">
          <ProviderOCRPanel route="api" />
        </AdvancedBox>
      )}
    </div>
  );
}
