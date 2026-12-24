export function formatBytes(bytes: number | undefined | null): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const val = bytes / Math.pow(1024, i);
  return `${val >= 100 || i === 0 ? Math.round(val) : val.toFixed(1)} ${units[i]}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function formatFullDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("zh-CN", { hour12: false });
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "从未阅读";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const diffSec = (Date.now() - d.getTime()) / 1000;
  if (diffSec < 60) return "刚刚";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  const now = new Date();
  const sameDay = now.toDateString() === d.toDateString();
  if (sameDay) return `今天 ${d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })}`;
  const yesterday = new Date(now.getTime() - 86400 * 1000);
  if (yesterday.toDateString() === d.toDateString()) return `昨天 ${d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })}`;
  if (diffSec < 7 * 86400) return `${Math.floor(diffSec / 86400)} 天前`;
  return formatDateTime(iso);
}

export function formatDuration(seconds: number | undefined | null): string {
  const s = Math.max(0, Math.round(seconds || 0));
  if (s < 60) return `${s} 秒`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} 分钟`;
  const h = Math.floor(m / 60);
  return `${h} 小时 ${m % 60} 分钟`;
}

export function pauseReasonText(reason: string | null | undefined): string {
  switch (reason) {
    case "user":
      return "已手动暂停";
    case "model_unavailable":
      return "等待本地模型就绪";
    case "model_offline":
      return "本地模型连接中断，等待恢复";
    case "low_memory":
      return "可用内存不足，已保护性暂停";
    default:
      return reason ? "已暂停" : "";
  }
}

export function documentStatusInfo(doc: {
  status: string;
  parse_status: string;
  failed_pages?: number;
  error_message?: string | null;
}): { label: string; tone: "neutral" } {
  // All document status badges use neutral grey: never red, never bright warnings.
  if (doc.parse_status === "pending" || doc.parse_status === "parsing") {
    return { label: "解析中", tone: "neutral" };
  }
  if (doc.parse_status === "failed") {
    return { label: "待确认", tone: "neutral" };
  }
  switch (doc.status) {
    case "translating":
      return { label: "翻译中", tone: "neutral" };
    case "paused":
      return { label: "已暂停", tone: "neutral" };
    case "completed":
      return { label: "已完成", tone: "neutral" };
    case "needs_review":
    case "failed":
      return { label: "待确认", tone: "neutral" };
    default:
      return { label: "未开始", tone: "neutral" };
  }
}

export function isDocumentInProgress(doc: { status: string; parse_status: string }): boolean {
  return doc.status === "translating" || doc.parse_status === "pending" || doc.parse_status === "parsing";
}
