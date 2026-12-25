import * as React from "react";
import { useLocation } from "react-router-dom";
import { api, ApiError, uploadPdfWithProgress, type UploadHandle } from "../lib/api";
import type {
  LibrarySummary,
  ModelStatus,
  SettingsData,
  SettingsPatch,
  SettingsResponse,
} from "../types";
import { useToast } from "../components/ui/toast";
import { formatBytes } from "../lib/format";

export interface UploadQueueItem {
  id: string;
  fileName: string;
  fileSize: number;
  loaded: number;
  status: "uploading" | "parsing" | "done" | "error" | "cancelled";
  progress: number;
  error?: string;
  documentId?: string;
  abort?: () => void;
}

interface AppContextValue {
  ready: boolean;
  settings: SettingsData;
  appInfo: SettingsResponse["app"];
  updateSettings: (patch: SettingsPatch) => Promise<void>;
  refreshSettings: () => Promise<void>;
  completeOnboarding: () => Promise<void>;
  onboardingOpen: boolean;
  setOnboardingOpen: (v: boolean) => void;

  modelStatus: ModelStatus | null;
  refreshModelStatus: (external?: boolean) => Promise<void>;
  startModel: () => Promise<void>;
  stopModel: () => Promise<void>;
  installModel: (modelKey?: string) => Promise<void>;
  switchModel: (modelKey: string) => Promise<void>;
  testModel: () => Promise<any>;
  cancelInstall: () => Promise<void>;
  modelBusyAction: string | null;

  summary: LibrarySummary | null;
  refreshSummary: () => Promise<void>;
  sseConnected: boolean;
  maintenanceReason: string | null;
  activeTasks: any[];

  subscribeEvent: (type: string, handler: (payload: any) => void) => () => void;
  uploadItems: UploadQueueItem[];
  enqueueFiles: (files: File[], folderId: string | null) => void;
  clearFinishedUploads: () => void;
  cancelUpload: (id: string) => void;
}

const AppContext = React.createContext<AppContextValue | null>(null);

export function useApp(): AppContextValue {
  const ctx = React.useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used within AppProvider");
  return ctx;
}

type ListenerMap = Map<string, Set<(payload: any) => void>>;

const ALL_SSE_EVENTS = [
  "hello",
  "document.created",
  "document.updated",
  "document.parsed",
  "parse.failed",
  "parse.updated",
  "page.status",
  "page.updated",
  "sentence.updated",
  "page.alignment_changed",
  "task.paused",
  "task.updated",
  "task.finished",
  "task.auto_resumed",
  "model.progress",
  "model.status",
  "model.error",
  "model.installed",
  "model.recovering",
  "folders.changed",
  "library.changed",
  "data.restored",
  "data.migrated",
  "data.maintenance",
  "data.backup_created",
];

const DEFAULT_SETTINGS: SettingsData = {
  model: {
    provider: "ct2_nmt",
    nmt_beam_size: 2,
    nmt_threads: 8,
    nmt_auto_download: true,
    model_key: "plamo-3-translate-0.8b-q4",
    custom_model_path: "",
    binary_path: "",
    context_size: 4096,
    threads: 8,
    temperature: 0.7,
    top_p: 0.6,
    top_k: 20,
    repetition_penalty: 1.05,
    ollama_url: "http://127.0.0.1:11434",
    ollama_model: "qwen2.5:1.5b",
    external_base_url: "",
    external_model: "Hy-MT3-7B-Q4_K_M",
    external_api_key: "",
    auto_start: true,
    auto_resume_on_recovery: true,
    batch_sentences: 5,
    batch_max_chars: 1000,
    min_free_memory_mb: 650,
    max_concurrency: 1,
  },
  translation: {
    style: "academic",
    preserve_references: true,
    target_language: "zh-CN",
    source_language: "en",
  },
  reading: {
    theme: "system",
    font_size: 16,
    line_height: 1.8,
    font_family: "system",
    sync_scroll: true,
    highlight_active: true,
    show_page_markers: true,
  },
};

export function AppProvider({ children }: { children: React.ReactNode }) {
  const { toast } = useToast();
  const location = useLocation();
  React.useEffect(() => {
    if (location.pathname !== "/settings") {
      try {
        window.sessionStorage.setItem("at_pre_settings_url", `${location.pathname}${location.search}${location.hash}`);
      } catch {
        // Ignore storage failures (e.g. strict privacy mode).
      }
    }
  }, [location.pathname, location.search, location.hash]);
  const [ready, setReady] = React.useState(false);
  const [settings, setSettings] = React.useState<SettingsData>(DEFAULT_SETTINGS);
  const [appInfo, setAppInfo] = React.useState<SettingsResponse["app"]>({
    version: "1.0.0",
    onboarding_completed: true,
    data_dir: "",
    platform: "macOS",
    supports_llama: true,
  });
  const [onboardingOpen, setOnboardingOpen] = React.useState(false);
  const [modelStatus, setModelStatus] = React.useState<ModelStatus | null>(null);
  const [modelBusyAction, setModelBusyAction] = React.useState<string | null>(null);
  const [summary, setSummary] = React.useState<LibrarySummary | null>(null);
  const [sseConnected, setSseConnected] = React.useState(false);
  const [maintenanceReason, setMaintenanceReason] = React.useState<string | null>(null);
  const [activeTasks, setActiveTasks] = React.useState<any[]>([]);
  const [uploadItems, setUploadItems] = React.useState<UploadQueueItem[]>([]);

  const listenersRef = React.useRef<ListenerMap>(new Map());
  const abortsRef = React.useRef<Map<string, () => void>>(new Map());

  const emitLocal = React.useCallback((type: string, payload: any) => {
    const set = listenersRef.current.get(type);
    if (set) set.forEach((fn) => fn(payload));
    const anySet = listenersRef.current.get("*");
    if (anySet) anySet.forEach((fn) => fn({ type, payload }));
  }, []);

  const subscribeEvent = React.useCallback((type: string, handler: (payload: any) => void) => {
    if (!listenersRef.current.has(type)) listenersRef.current.set(type, new Set());
    listenersRef.current.get(type)!.add(handler);
    return () => {
      listenersRef.current.get(type)?.delete(handler);
    };
  }, []);

  // Apply theme & color scheme live.
  React.useEffect(() => {
    const apply = () => {
      const theme = settings.reading.theme;
      const dark =
        theme === "dark" ||
        (theme === "system" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
      document.documentElement.classList.toggle("dark", dark);
      try {
        localStorage.setItem("at:theme", theme);
      } catch {
        // ignore storage restrictions
      }
    };
    apply();
    const mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    mq?.addEventListener?.("change", apply);
    return () => mq?.removeEventListener?.("change", apply);
  }, [settings.reading.theme]);

  const refreshModelStatus = React.useCallback(async (external = false) => {
    try {
      const st = await api.modelStatus(external);
      setModelStatus(st);
      if (st.download.active) {
        setModelStatus((prev) => (prev ? { ...prev, download: st.download } : st));
      }
    } catch {
      // Quiet: backend may be restarting.
    }
  }, []);

  const refreshSummary = React.useCallback(async () => {
    try {
      const s = await api.summary();
      setSummary(s);
    } catch {
      // Quiet background refresh.
    }
  }, []);

  const refreshActiveTasks = React.useCallback(async () => {
    try {
      const r = await api.activeTasks();
      setActiveTasks(r.items || []);
    } catch {
      // Quiet.
    }
  }, []);

  // Initial load + SSE stream lifecycle.
  React.useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const s = await api.getSettings();
        if (cancelled) return;
        setSettings(s.settings);
        setAppInfo(s.app);
        if (!s.app.onboarding_completed) {
          setOnboardingOpen(true);
        }
        await Promise.all([refreshModelStatus(), refreshSummary(), refreshActiveTasks()]);
      } catch (err) {
        if (!cancelled) {
          toast({
            type: "error",
            title: "正在等待本地后台服务",
            description: err instanceof Error ? err.message : undefined,
          });
        }
      } finally {
        if (!cancelled) setReady(true);
      }
    })();

    let es: EventSource | null = null;
    let summaryTimer: ReturnType<typeof setTimeout> | null = null;
    let taskTimer: ReturnType<typeof setTimeout> | null = null;
    let modelTimer: ReturnType<typeof setTimeout> | null = null;

    const scheduleSummary = () => {
      if (summaryTimer) return;
      summaryTimer = setTimeout(() => {
        summaryTimer = null;
        refreshSummary();
      }, 600);
    };
    const scheduleTasks = () => {
      if (taskTimer) return;
      taskTimer = setTimeout(() => {
        taskTimer = null;
        refreshActiveTasks();
      }, 800);
    };

    try {
      es = new EventSource("/api/events");
      es.onopen = () => {
        setSseConnected(true);
      };
      es.onerror = () => {
        setSseConnected(false);
      };

      for (const type of ALL_SSE_EVENTS) {
        es.addEventListener(type, (ev: MessageEvent) => {
          let payload: any = {};
          try {
            const outer = JSON.parse(ev.data);
            payload = outer.data ?? outer;
          } catch {
            payload = {};
          }

          if (type === "hello") {
            setSseConnected(true);
            setMaintenanceReason(payload.maintenance ? "数据维护进行中" : null);
          } else if (type === "data.maintenance") {
            setMaintenanceReason(payload.active ? payload.reason || "数据维护中" : null);
          } else if (type === "model.progress") {
            setModelStatus((prev) => (prev ? { ...prev, download: { ...prev.download, ...payload } } : prev));
          } else if (type === "model.status") {
            setModelStatus(payload as ModelStatus);
          } else if (type === "model.installed") {
            refreshModelStatus();
            toast({
              type: "success",
              title: "本地模型已就绪并通过自检",
              description: payload.self_test?.sample_zh
                ? `自检译文：${payload.self_test.sample_zh}`
                : "现在可以自动翻译上传的文献了。",
              durationMs: 7000,
            });
          } else if (type === "model.error") {
            toast({ type: "error", title: "本地模型提示", description: payload.message });
            refreshModelStatus();
          } else if (type === "model.recovering") {
            // Informational banner via task status, avoid toast spam.
          } else if (type === "task.auto_resumed") {
            toast({ type: "info", title: "后台翻译已自动继续", description: payload.message });
            scheduleSummary();
            scheduleTasks();
          } else if (type === "folders.changed" || type === "library.changed" || type === "document.parsed") {
            scheduleSummary();
            scheduleTasks();
          } else if (type === "document.updated" || type === "page.updated") {
            scheduleSummary();
            scheduleTasks();
            if (type === "page.updated") {
              if (modelTimer) clearTimeout(modelTimer);
              modelTimer = setTimeout(() => refreshModelStatus(), 3000);
            }
          } else if (type === "data.restored") {
            toast({
              type: "success",
              title: "数据恢复完成",
              description: payload.message || "正在刷新界面数据…",
            });
            setTimeout(() => {
              window.location.reload();
            }, 900);
          } else if (type === "data.migrated") {
            refreshSummary();
            refreshModelStatus();
            api.getSettings().then((s) => setAppInfo(s.app)).catch(() => {});
          }

          emitLocal(type, payload);
        });
      }
    } catch {
      setSseConnected(false);
    }

    // Fallback polling: keeps status fresh if SSE drops or tab wakes from sleep.
    const poll = setInterval(() => {
      if (document.visibilityState === "visible") {
        refreshModelStatus();
        if (!sseConnectedRef.current) refreshSummary();
      }
    }, 8000);

    return () => {
      cancelled = true;
      clearInterval(poll);
      if (summaryTimer) clearTimeout(summaryTimer);
      if (taskTimer) clearTimeout(taskTimer);
      if (modelTimer) clearTimeout(modelTimer);
      es?.close();
    };
  }, [refreshModelStatus, refreshSummary, refreshActiveTasks, emitLocal, toast]);

  const sseConnectedRef = React.useRef(false);
  React.useEffect(() => {
    sseConnectedRef.current = sseConnected;
  }, [sseConnected]);

  const updateSettings = React.useCallback(
    async (patch: SettingsPatch) => {
      const prev = settings;
      const optimistic: SettingsData = {
        model: { ...settings.model, ...(patch.model || {}) },
        translation: { ...settings.translation, ...(patch.translation || {}) },
        reading: { ...settings.reading, ...(patch.reading || {}) },
      };
      setSettings(optimistic);
      try {
        const res = await api.updateSettings(patch);
        setSettings(res.settings);
      } catch (err) {
        setSettings(prev);
        toast({
          type: "error",
          title: "设置保存失败",
          description: err instanceof ApiError ? err.message : undefined,
        });
        throw err;
      }
    },
    [settings, toast]
  );

  const refreshSettings = React.useCallback(async () => {
    try {
      const s = await api.getSettings();
      setSettings(s.settings);
      setAppInfo((prev) => ({ ...prev, ...s.app }));
    } catch {
      // Quiet: settings refresh is best-effort.
    }
  }, []);

  const completeOnboarding = React.useCallback(async () => {
    setOnboardingOpen(false);
    setAppInfo((prev) => ({ ...prev, onboarding_completed: true }));
    try {
      await api.completeOnboarding();
    } catch {
      // Non-fatal; onboarding state stored server-side when reachable.
    }
  }, []);

  const runModelAction = React.useCallback(
    async (key: string, fn: () => Promise<any>) => {
      setModelBusyAction(key);
      try {
        await fn();
        await refreshModelStatus();
      } catch (err) {
        toast({
          type: "error",
          title: "模型操作未完成",
          description: err instanceof ApiError ? err.message : "操作失败，请稍后重试。",
          durationMs: 9000,
        });
      } finally {
        setModelBusyAction(null);
      }
    },
    [refreshModelStatus, toast]
  );

  const startModel = React.useCallback(
    () => runModelAction("start", async () => {
      toast({ type: "info", title: "正在启动本地模型…", description: "首次加载模型需要几秒钟，请稍候。" });
      await api.startModel();
      toast({ type: "success", title: "本地模型已启动" });
    }),
    [runModelAction, toast]
  );

  const stopModel = React.useCallback(
    () => runModelAction("stop", async () => {
      await api.stopModel();
      toast({ type: "info", title: "本地模型已停止", description: "已翻译的文献和修改仍可正常阅读。" });
    }),
    [runModelAction, toast]
  );

  const installModel = React.useCallback(
    async (modelKey?: string) => {
      try {
        await api.installModel(modelKey);
        toast({ type: "info", title: "已开始安装本地模型", description: "下载完成后会自动校验、启动并进行真实翻译自检。" });
        await refreshModelStatus();
      } catch (err) {
        toast({
          type: "error",
          title: "无法开始安装",
          description: err instanceof ApiError ? err.message : undefined,
        });
      }
    },
    [refreshModelStatus, toast]
  );

  const switchModel = React.useCallback(
    async (modelKey: string) => {
      try {
        await api.switchModel(modelKey);
        toast({ type: "info", title: "正在切换本地模型", description: "将卸载当前模型后再加载所选模型，完成后会自动自检。" });
        await refreshModelStatus();
      } catch (err) {
        toast({
          type: "error",
          title: "无法切换模型",
          description: err instanceof ApiError ? err.message : undefined,
        });
      }
    },
    [refreshModelStatus, toast]
  );

  const testModel = React.useCallback(async () => {
    setModelBusyAction("test");
    try {
      const res = await api.testModel();
      await refreshModelStatus();
      if (res.ok) {
        toast({ type: "success", title: "自检通过", description: res.sample_zh });
      } else {
        toast({ type: "warning", title: "模型自检未通过", description: res.message });
      }
      return res;
    } catch (err) {
      toast({
        type: "error",
        title: "模型自检失败",
        description: err instanceof ApiError ? err.message : undefined,
      });
      throw err;
    } finally {
      setModelBusyAction(null);
    }
  }, [refreshModelStatus, toast]);

  const cancelInstall = React.useCallback(async () => {
    try {
      await api.cancelInstall();
      toast({ type: "info", title: "已取消当前任务", description: "已下载的模型数据会保留；未完成的下载下次可断点续传。" });
    } catch {
      // Ignore.
    }
  }, [toast]);

  // Parse progress tracking from SSE -> update upload tray items that finished uploading.
  React.useEffect(() => {
    const unsub = subscribeEvent("document.parsed", (payload) => {
      const docId = payload.document_id;
      setUploadItems((prev) =>
        prev.map((u) =>
          u.documentId === docId && u.status === "parsing"
            ? { ...u, status: payload.scanned ? "error" : "done", error: payload.scanned ? "扫描版缺少文本层，未生成空白翻译" : undefined }
            : u
        )
      );
    });
    const unsubFail = subscribeEvent("parse.failed", (payload) => {
      setUploadItems((prev) =>
        prev.map((u) => (u.documentId === payload.document_id ? { ...u, status: "error", error: payload.message } : u))
      );
    });
    return () => {
      unsub();
      unsubFail();
    };
  }, [subscribeEvent]);

  const enqueueFiles = React.useCallback(
    (files: File[], folderId: string | null) => {
      const pdfFiles = files.filter((f) => f.name.toLowerCase().endsWith(".pdf") || f.type === "application/pdf");
      const rejected = files.length - pdfFiles.length;
      if (rejected > 0) {
        toast({
          type: "warning",
          title: `已忽略 ${rejected} 个非 PDF 文件`,
          description: "第一版仅支持英文 PDF 文献。",
        });
      }
      for (const file of pdfFiles) {
        const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
        const item: UploadQueueItem = {
          id,
          fileName: file.name,
          fileSize: file.size,
          loaded: 0,
          status: "uploading",
          progress: 0,
        };
        setUploadItems((prev) => [item, ...prev].slice(0, 30));

        const handle: UploadHandle = uploadPdfWithProgress(file, folderId, (loaded, total) => {
          setUploadItems((prev) =>
            prev.map((u) =>
              u.id === id
                ? {
                    ...u,
                    loaded,
                    progress: total ? Math.min(100, (loaded / total) * 100) : 0,
                    status: u.status === "uploading" && loaded >= total && total > 0 ? "parsing" : u.status,
                  }
                : u
            )
          );
        });
        abortsRef.current.set(id, handle.abort);
        handle.promise
          .then((doc) => {
            abortsRef.current.delete(id);
            setUploadItems((prev) =>
              prev.map((u) =>
                u.id === id
                  ? {
                      ...u,
                      status: doc.parse_status === "ready" ? "done" : "parsing",
                      progress: 100,
                      documentId: doc.id,
                      fileName: doc.title || u.fileName,
                    }
                  : u
              )
            );
            refreshSummary();
            if (doc.upload_warning) {
              toast({ type: "warning", title: file.name, description: doc.upload_warning });
            } else {
              toast({
                type: "success",
                title: "已导入文献",
                description: `${doc.title} · ${doc.page_count} 页，后台将自动逐页翻译。`,
                actionLabel: "立即打开",
                onAction: () => {
                  window.location.assign(`/reader/${doc.id}`);
                },
                durationMs: 6500,
              });
            }
          })
          .catch((err: ApiError) => {
            abortsRef.current.delete(id);
            setUploadItems((prev) =>
              prev.map((u) =>
                u.id === id
                  ? {
                      ...u,
                      status: err.code === "UPLOAD_ABORTED" ? "cancelled" : "error",
                      error: err.message,
                    }
                  : u
              )
            );
            if (err.code !== "UPLOAD_ABORTED") {
              toast({
                type: "error",
                title: `导入失败：${file.name}`,
                description: err.message,
                durationMs: 10000,
              });
            }
          });
      }
    },
    [refreshSummary, toast]
  );

  const cancelUpload = React.useCallback((id: string) => {
    abortsRef.current.get(id)?.();
  }, []);

  const clearFinishedUploads = React.useCallback(() => {
    setUploadItems((prev) => prev.filter((u) => u.status === "uploading" || u.status === "parsing"));
  }, []);

  const value = React.useMemo<AppContextValue>(
    () => ({
      ready,
      settings,
      appInfo,
      updateSettings,
      refreshSettings,
      completeOnboarding,
      onboardingOpen,
      setOnboardingOpen,
      modelStatus,
      refreshModelStatus,
      startModel,
      stopModel,
      installModel,
      switchModel,
      testModel,
      cancelInstall,
      modelBusyAction,
      summary,
      refreshSummary,
      sseConnected,
      maintenanceReason,
      activeTasks,
      subscribeEvent,
      uploadItems,
      enqueueFiles,
      clearFinishedUploads,
      cancelUpload,
    }),
    [
      ready, settings, appInfo, updateSettings, refreshSettings, completeOnboarding, onboardingOpen,
      modelStatus, refreshModelStatus, startModel, stopModel, installModel, switchModel,
      testModel, cancelInstall, modelBusyAction, summary, refreshSummary, sseConnected,
      maintenanceReason, activeTasks, subscribeEvent, uploadItems, enqueueFiles,
      clearFinishedUploads, cancelUpload,
    ]
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export { formatBytes };
