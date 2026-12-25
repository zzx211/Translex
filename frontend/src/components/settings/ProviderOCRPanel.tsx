import * as React from "react";
import { useApp } from "../../context/AppContext";
import { api } from "../../lib/api";
import { Button } from "../ui/button";
import { ProgressBar, Switch } from "../ui/primitives";
import { OCR_FLAG_KEYS } from "../../lib/providerSwitch";

export type OcrRoute = "nmt" | "llama" | "api";

export function ProviderOCRPanel({ route }: { route: OcrRoute }) {
  const { settings, updateSettings, appInfo, modelStatus } = useApp();
  const supportsLlama = appInfo.supports_llama ?? modelStatus?.supports_llama ?? true;
  const flagKey = route === "nmt" ? OCR_FLAG_KEYS.nmt : route === "api" ? OCR_FLAG_KEYS.api : OCR_FLAG_KEYS.llama;
  const flagOn = Boolean((settings.translation as Record<string, unknown>)[flagKey]);

  const [statusData, setStatusData] = React.useState<Record<string, any> | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [savingFlag, setSavingFlag] = React.useState(false);
  const [message, setMessage] = React.useState("");

  const refreshStatus = React.useCallback(async () => {
    try {
      const st = await api.ocrRuntimeStatus();
      if (st && typeof st === "object") setStatusData(st);
    } catch {
      // Quiet: keep previous status snapshot.
    }
  }, []);

  const rtInstallingNow = Boolean(statusData?.installing);
  const glmDownloadingNow = Boolean(statusData?.glm?.download?.active);

  React.useEffect(() => {
    if (!supportsLlama) return;
    void refreshStatus();
  }, [supportsLlama, refreshStatus]);

  React.useEffect(() => {
    if (!supportsLlama || !(rtInstallingNow || glmDownloadingNow)) return;
    const timer = setInterval(() => {
      void refreshStatus();
    }, 1200);
    return () => clearInterval(timer);
  }, [supportsLlama, rtInstallingNow, glmDownloadingNow, refreshStatus]);

  if (!supportsLlama) return null;

  const rtInstalled = Boolean(statusData?.installed);
  const rtInstalling = Boolean(statusData?.installing);
  const rtProgress = statusData?.progress || {};
  const glm = statusData?.glm || {};
  const glmInstalled = Boolean(glm.installed);
  const glmDownload = glm.download || {};
  const glmDownloading = Boolean(glmDownload.active);
  const anyDownloading = rtInstalling || glmDownloading;

  const saveFlag = async (value: boolean) => {
    setSavingFlag(true);
    try {
      await updateSettings({ translation: { [flagKey]: value } as any });
      setMessage(value ? "已开启本路线识别；下载组件齐全后仅本路线生效。" : "已关闭本路线识别。");
      await refreshStatus();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "保存识别开关失败");
    } finally {
      setSavingFlag(false);
    }
  };

  const downloadAllNeeded = async () => {
    if (busy || anyDownloading) return;
    setBusy(true);
    try {
      if (!rtInstalled) {
        setMessage("正在下载运行库组件到数据目录…");
        await api.ocrRuntimeInstall();
        let st: any = null;
        for (let i = 0; i < 240; i++) {
          try {
            st = await api.ocrRuntimeStatus();
            if (st && typeof st === "object") setStatusData(st);
          } catch {
            // ignore transient poll error
          }
          if (st && st.installing !== true) break;
          await new Promise((r) => setTimeout(r, 1000));
        }
        if (!st || st.installed !== true) {
          setMessage("运行库安装未完成，可点击重试（缓存已保留）。");
          setBusy(false);
          return;
        }
      }
      if (!glmInstalled) {
        setMessage("正在下载识别模型（约 1.43 GB，带断点续传）…");
        await api.ocrInstall();
        await refreshStatus();
        setMessage("识别模型开始后台下载，可在本面板查看进度；完成后对应路线自动生效。");
      } else {
        setMessage("所需组件均已就绪。");
      }
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "下载失败，可稍后重试");
    } finally {
      setBusy(false);
    }
  };

  const cancelDownloads = async () => {
    try {
      if (rtInstalling) await api.ocrRuntimeCancel();
      if (glmDownloading) await api.ocrCancelDownload();
      setMessage("已请求取消下载。");
      await refreshStatus();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "取消请求未完成");
    }
  };

  const runModelSelfTest = async () => {
    if (busy) return;
    setBusy(true);
    setMessage("正在执行识别模型自检…");
    try {
      const r = await api.ocrTest();
      if (r?.ok === true) {
        setMessage(`自检通过：${r.sample_text || ""}`);
      } else {
        setMessage(r?.message || "自检未完成，请稍后重试。");
      }
      await refreshStatus();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "自检未完成，请稍后重试。");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3 pt-3 pb-1">
      <Switch
        label="启用本路线的图内文字识别"
        description="默认关闭；只作用于本路线，不影响其他两条路线的开关。原生矢量标签始终直接翻译、不走 OCR。"
        checked={flagOn}
        disabled={savingFlag}
        onCheckedChange={saveFlag}
      />

      <div className="space-y-1 text-xs text-secondary">
        <p>{rtInstalled ? "运行库组件：已就绪（存于数据目录，App 包内不含）" : "运行库组件：未下载（安装后约占 205 MB，存于数据目录）"}</p>
        <p>{glmInstalled ? "识别模型：已就绪（GLM-OCR，按需加载、闲置自动卸载）" : "识别模型：未下载（GLM-OCR，约 1.43 GB，存于数据目录）"}</p>
      </div>

      {rtInstalling && (
        <div className="space-y-1.5">
          <ProgressBar value={Number(rtProgress.percent || 0)} />
          <p className="text-[11px] text-muted truncate">{rtProgress.message || "正在安装运行库…"}</p>
        </div>
      )}
      {glmDownloading && (
        <div className="space-y-1.5">
          <ProgressBar value={Number(glmDownload.percent || 0)} />
          <p className="text-[11px] text-muted">正在下载识别模型 {Math.round(Number(glmDownload.percent || 0))}%…</p>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        {anyDownloading ? (
          <Button size="sm" variant="secondary" onClick={cancelDownloads}>取消下载</Button>
        ) : !rtInstalled || !glmInstalled ? (
          <Button size="sm" variant="default" onClick={downloadAllNeeded} loading={busy}>
            {flagOn ? "下载所需组件（开启后可用）" : "预下载所需组件"}
          </Button>
        ) : flagOn ? (
          <span className="text-xs text-accent">本路线所需组件已齐全</span>
        ) : null}

        {glmInstalled && !anyDownloading && (
          <Button size="sm" variant="secondary" onClick={runModelSelfTest} disabled={busy}>
            模型自检
          </Button>
        )}
      </div>

      {message && <p className="text-xs text-secondary leading-relaxed break-words">{message}</p>}
    </div>
  );
}
