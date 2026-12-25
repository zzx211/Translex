import type {
  BackupItem,
  DocumentDetails,
  DocumentItem,
  DocumentListResponse,
  EditHistoryEntry,
  LibrarySummary,
  ModelStatus,
  PageResponse,
  SearchMatch,
  Sentence,
  SettingsData,
  SettingsPatch,
  SettingsResponse,
  StorageInfo,
} from "../types";

export class ApiError extends Error {
  status: number;
  code: string;
  details: any;

  constructor(status: number, message: string, code = "UNKNOWN", details?: any) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

const DEFAULT_TIMEOUT_MS = 180_000;

export async function apiFetch<T = any>(
  path: string,
  options: RequestInit & { timeoutMs?: number } = {}
): Promise<T> {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, headers, ...rest } = options;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const isFormData = rest.body instanceof FormData;

  try {
    const resp = await fetch(path.startsWith("/api") ? path : `/api${path}`, {
      ...rest,
      headers: {
        ...(isFormData ? {} : rest.body ? { "Content-Type": "application/json" } : {}),
        ...(headers || {}),
      },
      signal: rest.signal || controller.signal,
      credentials: "omit",
    });

    const contentType = resp.headers.get("content-type") || "";
    let body: any = null;
    if (contentType.includes("application/json")) {
      body = await resp.json().catch(() => null);
    }

    if (!resp.ok) {
      const detail = body?.detail;
      const msg =
        typeof detail === "string"
          ? detail
          : resp.status === 404
          ? "请求的页面或资源不存在。"
          : `请求失败（HTTP ${resp.status}），请稍后重试。`;
      const code = body?.code || (resp.status === 503 ? "SERVICE_UNAVAILABLE" : "HTTP_ERROR");
      if (resp.status === 503 && code === "DATA_MAINTENANCE") {
        // Surface a typed error callers can auto-retry.
      }
      throw new ApiError(resp.status, msg, code, body?.details);
    }
    return body as T;
  } catch (err: any) {
    if (err instanceof ApiError) throw err;
    if (err?.name === "AbortError") {
      throw new ApiError(408, "请求超时，请稍后重试。", "REQUEST_TIMEOUT");
    }
    throw new ApiError(0, "无法连接本地后台服务。请确认应用仍在运行，或稍候自动重连。", "NETWORK_OFFLINE");
  } finally {
    clearTimeout(timer);
  }
}

export async function apiGetWithMaintenanceRetry<T>(path: string, retries = 20): Promise<T> {
  for (let i = 0; i < retries; i++) {
    try {
      return await apiFetch<T>(path);
    } catch (err) {
      if (err instanceof ApiError && err.code === "DATA_MAINTENANCE" && i < retries - 1) {
        await new Promise((r) => setTimeout(r, 1500));
        continue;
      }
      throw err;
    }
  }
  throw new ApiError(503, "数据维护超时，请稍后刷新。", "DATA_MAINTENANCE");
}

export function apiMutateWithRetry<T>(
  path: string,
  body: unknown,
  method: "POST" | "PATCH" | "PUT" | "DELETE" = "POST",
  retries = 12
): Promise<T> {
  const run = async (attempt: number): Promise<T> => {
    try {
      return await apiFetch<T>(path, {
        method,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        keepalive: true,
      });
    } catch (err) {
      if (err instanceof ApiError && err.code === "DATA_MAINTENANCE" && attempt < retries) {
        await new Promise((r) => setTimeout(r, 1500));
        return run(attempt + 1);
      }
      throw err;
    }
  };
  return run(0);
}

// ---------- Upload with real progress & cancel ----------

export interface UploadHandle {
  promise: Promise<DocumentDetails>;
  abort: () => void;
}

export function uploadPdfWithProgress(
  file: File,
  folderId: string | null,
  onProgress: (loaded: number, total: number) => void
): UploadHandle {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<DocumentDetails>((resolve, reject) => {
    xhr.open("POST", "/api/documents/upload");
    xhr.timeout = 30 * 60 * 1000;
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded, e.total);
    };
    xhr.onload = () => {
      let body: any = null;
      try {
        body = JSON.parse(xhr.responseText || "{}");
      } catch {
        body = {};
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress(file.size, file.size);
        resolve(body as DocumentDetails);
      } else {
        reject(
          new ApiError(
            xhr.status,
            typeof body.detail === "string" ? body.detail : `上传失败（HTTP ${xhr.status}）`,
            body.code || "UPLOAD_FAILED",
            body.details
          )
        );
      }
    };
    xhr.onerror = () => reject(new ApiError(0, `文件“${file.name}”上传中断，请检查后台服务连接。`, "UPLOAD_NETWORK"));
    xhr.ontimeout = () => reject(new ApiError(408, `文件“${file.name}”上传超时。`, "UPLOAD_TIMEOUT"));
    xhr.onabort = () => reject(new ApiError(499, "已取消上传。", "UPLOAD_ABORTED"));
    const form = new FormData();
    form.append("file", file);
    if (folderId) form.append("folder_id", folderId);
    xhr.send(form);
  });
  return { promise, abort: () => xhr.abort() };
}

// ---------- Export download ----------

function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const m = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (m) {
    try {
      return decodeURIComponent(m[1]);
    } catch {
      return m[1];
    }
  }
  const basic = /filename="?([^";]+)"?/i.exec(header);
  return basic ? basic[1] : fallback;
}

export async function downloadExport(
  docId: string,
  params: { format: string; mode: string; start_page?: number; end_page?: number; include_untranslated?: boolean }
): Promise<string> {
  const q = new URLSearchParams({
    format: params.format,
    mode: params.mode,
    include_untranslated: String(params.include_untranslated ?? true),
  });
  if (params.start_page) q.set("start_page", String(params.start_page));
  if (params.end_page) q.set("end_page", String(params.end_page));
  const resp = await fetch(`/api/documents/${encodeURIComponent(docId)}/export?${q.toString()}`);
  if (!resp.ok) {
    const b = await resp.json().catch(() => ({}));
    throw new ApiError(resp.status, b.detail || "导出失败，请稍后重试。", b.code || "EXPORT_FAILED");
  }
  const blob = await resp.blob();
  const filename = filenameFromDisposition(resp.headers.get("Content-Disposition"), `export.${params.format}`);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return filename;
}

// ---------- Typed endpoint helpers ----------

export const api = {
  summary: () => apiGetWithMaintenanceRetry<LibrarySummary>("/api/library/summary"),
  listDocuments: (params: Record<string, string | number | undefined>) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "") q.set(k, String(v));
    });
    return apiGetWithMaintenanceRetry<DocumentListResponse>(`/api/documents?${q.toString()}`);
  },
  getDocument: (id: string) => apiGetWithMaintenanceRetry<DocumentDetails>(`/api/documents/${id}`),
  updateDocument: (id: string, patch: Record<string, unknown>) =>
    apiMutateWithRetry<DocumentDetails>(`/api/documents/${id}`, patch, "PATCH"),
  deleteDocument: (id: string, permanent = false) =>
    apiMutateWithRetry(`/api/documents/${id}${permanent ? "?permanent=true" : ""}`, undefined, "DELETE"),
  permanentDeleteDocument: (id: string) =>
    apiMutateWithRetry(`/api/documents/${id}/permanent`, undefined, "DELETE"),
  restoreDocument: (id: string) => apiMutateWithRetry(`/api/documents/${id}/restore`, {}),
  batchDocuments: (body: { action: string; document_ids: string[]; folder_id?: string | null }) =>
    apiMutateWithRetry<{ changed_ids: string[]; skipped: Array<{ id: string; reason: string }> }>(
      "/api/documents/batch",
      body
    ),
  reparseDocument: (id: string, confirmDiscardEdits = false) =>
    apiMutateWithRetry<DocumentDetails>(`/api/documents/${id}/reparse`, {
      confirm_discard_edits: confirmDiscardEdits,
    }),

  createFolder: (name: string) => apiMutateWithRetry("/api/folders", { name }),
  updateFolder: (id: string, name: string) => apiMutateWithRetry(`/api/folders/${id}`, { name }, "PATCH"),
  reorderFolders: (folderIds: string[]) => apiMutateWithRetry("/api/folders/reorder", { folder_ids: folderIds }),
  deleteFolder: (id: string) => apiMutateWithRetry(`/api/folders/${id}`, undefined, "DELETE"),

  listPages: (docId: string) =>
    apiGetWithMaintenanceRetry<{ items: any[] }>(`/api/documents/${docId}/pages`),
  getPage: (docId: string, pageNumber: number) =>
    apiGetWithMaintenanceRetry<PageResponse>(`/api/documents/${docId}/pages/${pageNumber}`),
  updateSentence: (sentenceId: string, text: string, baseRevision?: number) =>
    apiFetch<Sentence>(`/api/sentences/${sentenceId}`, {
      method: "PATCH",
      body: JSON.stringify({ text, base_revision: baseRevision }),
      keepalive: true,
    }),
  undoSentence: (sentenceId: string) => apiMutateWithRetry<Sentence>(`/api/sentences/${sentenceId}/undo`, {}),
  restoreMachine: (sentenceId: string) => apiMutateWithRetry<Sentence>(`/api/sentences/${sentenceId}/restore-machine`, {}),
  sentenceHistory: (sentenceId: string) =>
    apiGetWithMaintenanceRetry<{ items: EditHistoryEntry[] }>(`/api/sentences/${sentenceId}/history`),
  restoreHistoryVersion: (sentenceId: string, historyId: string) =>
    apiMutateWithRetry<Sentence>(`/api/sentences/${sentenceId}/history/restore`, { history_id: historyId }),
  retranslateSentence: (sentenceId: string, replaceManual: boolean) =>
    apiMutateWithRetry<{ sentence: Sentence; result: any }>(`/api/sentences/${sentenceId}/retranslate`, {
      replace_manual: replaceManual,
    }),
  retranslatePage: (docId: string, pageNumber: number, includeManual = false) =>
    apiMutateWithRetry(`/api/documents/${docId}/pages/${pageNumber}/retranslate`, { include_manual: includeManual }),
  prioritizePage: (docId: string, pageNumber: number) =>
    apiMutateWithRetry(`/api/documents/${docId}/pages/${pageNumber}/prioritize`, {}),

  editGroup: (docId: string, groupId: string, text: string) =>
    apiFetch<{ group_id: string; translation: string }>(`/api/documents/${docId}/alignments/${groupId}`, {
      method: "PATCH",
      body: JSON.stringify({ text }),
      keepalive: true,
    }),
  undoGroup: (docId: string, groupId: string) =>
    apiMutateWithRetry(`/api/documents/${docId}/alignments/${groupId}/undo`, {}),
  groupHistory: (docId: string, groupId: string) =>
    apiGetWithMaintenanceRetry<any>(`/api/documents/${docId}/alignments/${groupId}/history`),
  mergeSentences: (docId: string, sentenceIds: string[]) =>
    apiMutateWithRetry(`/api/documents/${docId}/alignments/merge`, { sentence_ids: sentenceIds }),
  splitGroup: (docId: string, groupId: string, parts: string[]) =>
    apiMutateWithRetry(`/api/documents/${docId}/alignments/${groupId}/split`, { parts }),
  updateFigureLabel: (docId: string, labelId: string, text: string) =>
    apiMutateWithRetry<{ label_id: string; translation: string }>(`/api/documents/${docId}/figure-labels/${labelId}`, { text }, "PATCH"),
  installNMT: (autoStopLlama = true) =>
    apiMutateWithRetry<any>(`/api/nmt/install?auto_stop_llama=${autoStopLlama}`, {}, "POST"),
  cancelNMT: () => apiMutateWithRetry<any>("/api/nmt/cancel-install", {}, "POST"),
  ocrStatus: () => apiGetWithMaintenanceRetry<any>("/api/model/ocr/status"),
  ocrInstall: () => apiMutateWithRetry<any>("/api/model/ocr/install", {}, "POST"),
  ocrStop: () => apiMutateWithRetry<any>("/api/model/ocr/stop", {}, "POST"),
  ocrCancelDownload: () => apiMutateWithRetry<any>("/api/model/ocr/cancel-download", {}, "POST"),
  ocrTest: () => apiMutateWithRetry<any>("/api/model/ocr/test", {}, "POST"),
  ocrRuntimeStatus: () => apiGetWithMaintenanceRetry<any>("/api/ocr/runtime/status"),
  ocrRuntimeInstall: () => apiMutateWithRetry<any>("/api/ocr/runtime/install", {}, "POST"),
  ocrRuntimeCancel: () => apiMutateWithRetry<any>("/api/ocr/runtime/cancel", {}, "POST"),
  resetAlignment: (docId: string, groupId?: string, sentenceIds?: string[]) =>
    apiMutateWithRetry(`/api/documents/${docId}/alignments/reset`, {
      group_id: groupId ?? null,
      sentence_ids: sentenceIds ?? null,
    }),

  searchDocument: (docId: string, q: string) =>
    apiGetWithMaintenanceRetry<{ items: SearchMatch[]; truncated: boolean }>(
      `/api/documents/${docId}/search?q=${encodeURIComponent(q)}`
    ),
  saveReadingPosition: (docId: string, body: Record<string, unknown>) =>
    apiMutateWithRetry(`/api/documents/${docId}/reading-position`, body, "PATCH"),

  pauseTask: (docId: string) => apiMutateWithRetry(`/api/documents/${docId}/task/pause`, {}),
  resumeTask: (docId: string) => apiMutateWithRetry(`/api/documents/${docId}/task/resume`, {}),
  retryTask: (docId: string) => apiMutateWithRetry(`/api/documents/${docId}/task/retry`, {}),
  confirmDocumentCompletion: (docId: string, confirmed = true) =>
    apiMutateWithRetry<DocumentItem>(`/api/documents/${docId}/confirm-completion`, { confirmed }, "POST"),
  getTranslationIssues: () => apiGetWithMaintenanceRetry<any>("/api/diagnostics/translation-issues"),
  activeTasks: () => apiGetWithMaintenanceRetry<{ items: any[] }>("/api/tasks/active"),

  modelStatus: (external = false) => apiGetWithMaintenanceRetry<ModelStatus>(`/api/model/status?external=${external}`),
  installModel: (modelKey?: string) => apiMutateWithRetry("/api/model/install", { model_key: modelKey || null }),
  installRuntime: () => apiMutateWithRetry("/api/model/install-runtime", {}),
  cancelInstall: () => apiMutateWithRetry("/api/model/cancel-install", {}),
  switchModel: (modelKey: string) => apiMutateWithRetry("/api/model/switch", { model_key: modelKey }),
  startModel: () => apiMutateWithRetry<ModelStatus>("/api/model/start", {}, "POST"),
  stopModel: () => apiMutateWithRetry<ModelStatus>("/api/model/stop", {}),
  testModel: () => apiMutateWithRetry<any>("/api/model/test", {}),
  probeExternalApi: (body?: Record<string, unknown>) =>
    apiMutateWithRetry<any>("/api/model/external-probe", body || {}, "POST"),

  getSettings: () => apiGetWithMaintenanceRetry<SettingsResponse>("/api/settings"),
  updateSettings: (patch: SettingsPatch) =>
    apiMutateWithRetry<{ settings: SettingsData }>("/api/settings", patch, "PUT"),
  updateSettingsWithOptions: (patch: SettingsPatch, autoStopLlama = true) =>
    apiMutateWithRetry<{ settings: SettingsData }>(
      `/api/settings?auto_stop_llama=${autoStopLlama}`,
      patch,
      "PUT"
    ),
  completeOnboarding: () => apiMutateWithRetry("/api/settings/onboarding/complete", {}),

  storage: () => apiGetWithMaintenanceRetry<StorageInfo>("/api/data/storage"),
  backups: () => apiGetWithMaintenanceRetry<{ items: BackupItem[] }>("/api/data/backups"),
  createBackup: () => apiMutateWithRetry<any>("/api/data/backups", {}),
  verifyBackup: (filename: string) => apiMutateWithRetry<any>("/api/data/backups/verify", { filename }),
  restoreBackup: (filename: string) => apiMutateWithRetry<any>("/api/data/backups/restore", { filename }, "POST", 60),
  uploadRestoreBackup: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<any>("/api/data/backups/upload-restore", { method: "POST", body: form, timeoutMs: 30 * 60 * 1000 });
  },
  migrateData: (targetDir: string, includeModels: boolean, trashOld = false) =>
    apiFetch<any>("/api/data/migrate", {
      method: "POST",
      body: JSON.stringify({ target_dir: targetDir, include_models: includeModels, trash_old: trashOld }),
      timeoutMs: 30 * 60 * 1000,
    }),
};


export async function downloadLayoutPdf(
  docId: string,
  params: { start_page?: number; end_page?: number } = {}
): Promise<string> {
  const q = new URLSearchParams();
  if (params.start_page) q.set("start_page", String(params.start_page));
  if (params.end_page) q.set("end_page", String(params.end_page));
  const resp = await fetch(`/api/documents/${encodeURIComponent(docId)}/export/layout-pdf${q.toString() ? `?${q.toString()}` : ""}`);
  if (!resp.ok) {
    const b = await resp.json().catch(() => ({}));
    throw new ApiError(resp.status, b.detail || "版式对照 PDF 导出失败。", b.code || "LAYOUT_PDF_FAILED");
  }
  const blob = await resp.blob();
  const filename = filenameFromDisposition(resp.headers.get("Content-Disposition"), "layout-bilingual.pdf");
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return filename;
}
