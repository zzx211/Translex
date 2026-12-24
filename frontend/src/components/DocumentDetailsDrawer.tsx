import * as React from "react";
import { useNavigate } from "react-router-dom";
import { ExternalLink, FileText, RefreshCw, X } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { DocumentDetails } from "../types";
import { formatBytes, formatDuration, formatFullDateTime, pauseReasonText } from "../lib/format";
import { Button } from "./ui/button";
import { Input, Select, Textarea } from "./ui/input";
import { Badge } from "./ui/primitives";
import { useConfirm } from "./ui/modals";
import { useToast } from "./ui/toast";
import { useApp } from "../context/AppContext";

export function DocumentDetailsDrawer({
  docId,
  onClose,
  onChanged,
}: {
  docId: string | null;
  onClose: () => void;
  onChanged?: () => void;
}) {
  const [doc, setDoc] = React.useState<DocumentDetails | null>(null);
  const [title, setTitle] = React.useState("");
  const [notes, setNotes] = React.useState("");
  const [saveState, setSaveState] = React.useState<"saved" | "dirty" | "saving" | "error">("saved");
  const [reparseBusy, setReparseBusy] = React.useState(false);
  const confirm = useConfirm();
  const { toast } = useToast();
  const { summary, refreshSummary } = useApp();
  const navigate = useNavigate();
  const notesTimer = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const latestNotesRef = React.useRef("");
  const savedNotesRef = React.useRef("");
  const docIdRef = React.useRef<string | null>(null);

  React.useEffect(() => {
    if (!docId) {
      setDoc(null);
      return;
    }
    let cancelled = false;
    api.getDocument(docId).then((d) => {
      if (cancelled) return;
      setDoc(d);
      setTitle(d.title);
      setNotes(d.notes || "");
      latestNotesRef.current = d.notes || "";
      savedNotesRef.current = d.notes || "";
      docIdRef.current = d.id;
      setSaveState("saved");
    }).catch((err) => {
      if (!cancelled) {
        toast({ type: "error", title: "无法加载文献详情", description: err.message });
        onClose();
      }
    });
    return () => {
      cancelled = true;
      if (docIdRef.current && latestNotesRef.current !== savedNotesRef.current) {
        const toSave = latestNotesRef.current;
        savedNotesRef.current = toSave;
        api.updateDocument(docIdRef.current, { notes: toSave }).catch(() => {});
      }
    };
  }, [docId]);

  React.useEffect(() => {
    return () => {
      if (notesTimer.current) clearTimeout(notesTimer.current);
      if (docIdRef.current && latestNotesRef.current !== savedNotesRef.current) {
        const toSave = latestNotesRef.current;
        savedNotesRef.current = toSave;
        api.updateDocument(docIdRef.current, { notes: toSave }).catch(() => {});
      }
    };
  }, []);

  const flushNotesNow = () => {
    if (!doc) return;
    if (latestNotesRef.current !== savedNotesRef.current) {
      if (notesTimer.current) clearTimeout(notesTimer.current);
      savedNotesRef.current = latestNotesRef.current;
      api.updateDocument(doc.id, { notes: latestNotesRef.current }).catch(() => {});
    }
  };

  if (!docId) return null;

  const saveMeta = async (patch: Record<string, unknown>) => {
    if (!doc) return;
    setSaveState("saving");
    try {
      const updated = await api.updateDocument(doc.id, patch);
      setDoc(updated);
      if ("notes" in patch) savedNotesRef.current = String(patch.notes ?? "");
      setSaveState("saved");
      onChanged?.();
      refreshSummary();
    } catch (err) {
      setSaveState("error");
      toast({
        type: "error",
        title: "保存失败",
        description: err instanceof ApiError ? err.message : undefined,
      });
    }
  };

  const onNotesChange = (v: string) => {
    latestNotesRef.current = v;
    setNotes(v);
    setSaveState("dirty");
    if (notesTimer.current) clearTimeout(notesTimer.current);
    notesTimer.current = setTimeout(() => saveMeta({ notes: v }), 800);
  };

  const handleReparse = async () => {
    if (!doc) return;
    setReparseBusy(true);
    try {
      await api.reparseDocument(doc.id, false);
      toast({ type: "info", title: "已加入重新解析队列", description: "解析完成后会自动继续翻译。" });
      onClose();
      onChanged?.();
    } catch (err) {
      if (err instanceof ApiError && err.code === "REPARSE_HAS_EDITS") {
        const ok = await confirm({
          title: "重新解析会重建句子",
          description: err.message,
          requireCheckbox: "我已了解：重新解析将丢弃上述人工修改记录（建议先导出或备份）",
          confirmText: "确认重新解析",
          danger: true,
        });
        if (ok) {
          try {
            await api.reparseDocument(doc.id, true);
            toast({ type: "info", title: "已开始重新解析" });
            onClose();
            onChanged?.();
          } catch (e2) {
            toast({ type: "error", title: "重新解析失败", description: e2 instanceof Error ? e2.message : undefined });
          }
        }
      } else {
        toast({ type: "error", title: "无法重新解析", description: err instanceof ApiError ? err.message : undefined });
      }
    } finally {
      setReparseBusy(false);
    }
  };

  const totalDuration = (doc?.reading_sessions || []).reduce((acc, s) => acc + (s.duration_seconds || 0), 0);

  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="false" aria-label="文献详情">
      <div className="absolute inset-0" style={{ backgroundColor: "var(--backdrop)" }} onClick={() => { flushNotesNow(); onClose(); }} />
      <div className="relative w-full max-w-[440px] h-full bg-surface border-l border-border-strong shadow-modal flex flex-col">
        <div className="flex items-center justify-between px-5 py-4 border-b border-border">
          <div className="text-lg font-semibold text-ink">文献详情与阅读记录</div>
          <button type="button" aria-label="关闭详情" onClick={() => { flushNotesNow(); onClose(); }} className="p-1.5 rounded-md text-muted hover:bg-surface-subtle hover:text-ink">
            <X className="h-4 w-4" />
          </button>
        </div>

        {!doc ? (
          <div className="flex-1 flex items-center justify-center text-sm text-secondary">加载中…</div>
        ) : (
          <div className="flex-1 overflow-y-auto px-5 py-5 space-y-6">
            <div className="space-y-3">
              <div>
                <label className="text-xs font-medium text-secondary">文献标题</label>
                <Input
                  value={title}
                  className="mt-1"
                  onChange={(e) => setTitle(e.target.value)}
                  onBlur={() => {
                    if (title.trim() && title.trim() !== doc.title) saveMeta({ title: title.trim() });
                    else setTitle(doc.title);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                  }}
                  aria-label="文献标题编辑"
                />
              </div>
              <div>
                <label className="text-xs font-medium text-secondary">所属文件夹</label>
                <Select
                  value={doc.folder_id || ""}
                  onChange={(e) => saveMeta({ folder_id: e.target.value || null })}
                  className="mt-1 w-full"
                  aria-label="详情所属文件夹"
                >
                  <option value="">未分类文献</option>
                  {(summary?.folders || []).map((f) => (
                    <option key={f.id} value={f.id}>{f.name}</option>
                  ))}
                </Select>
              </div>
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="text-xs font-medium text-secondary">作者</label>
                  <Input
                    defaultValue={doc.authors || ""}
                    key={`a-${doc.id}`}
                    className="mt-1"
                    onBlur={(e) => { if (e.target.value !== doc.authors) saveMeta({ authors: e.target.value }); }}
                  />
                </div>
                <div>
                  <label className="text-xs font-medium text-secondary">DOI</label>
                  <Input
                    defaultValue={doc.doi || ""}
                    key={`d-${doc.id}`}
                    className="mt-1"
                    onBlur={(e) => { if (e.target.value !== doc.doi) saveMeta({ doi: e.target.value }); }}
                  />
                </div>
              </div>
              <div>
                <div className="flex items-center justify-between">
                  <label className="text-xs font-medium text-secondary">个人备注</label>
                  <span className="text-xs text-muted">
                    {saveState === "saving" ? "保存中…" : saveState === "dirty" ? "未保存" : saveState === "error" ? "保存失败" : "已保存"}
                  </span>
                </div>
                <Textarea
                  value={notes}
                  onChange={(e) => onNotesChange(e.target.value)}
                  rows={3}
                  placeholder="记录组会问题、引用想法、待核对术语…"
                  className="mt-1"
                />
              </div>
            </div>

            <div className="rounded-[8px] border border-border divide-y divide-border text-xs bg-surface">
              <div className="px-3 py-2.5 flex justify-between gap-3">
                <span className="text-secondary">原始文件名</span>
                <span className="text-ink text-right break-all">{doc.original_filename}</span>
              </div>
              <div className="px-3 py-2.5 flex justify-between">
                <span className="text-secondary">文件大小 / 页数</span>
                <span className="text-ink tabular-nums">{doc.page_count} 页，{formatBytes(doc.file_size)}</span>
              </div>
              <div className="px-3 py-2.5 flex justify-between">
                <span className="text-secondary">原始 PDF 状态</span>
                <span className={doc.file_exists ? "text-ink" : "text-secondary font-medium"}>
                  {doc.file_exists ? "完好保存在本地" : "文件缺失，建议从备份恢复"}
                </span>
              </div>
              <div className="px-3 py-2.5 flex justify-between">
                <span className="text-secondary">翻译进度</span>
                <span className="text-ink">
                  {doc.completed_pages}/{doc.page_count} 页（{doc.translated_sentences}/{doc.total_sentences} 句）
                  {doc.failed_pages > 0 && <span className="block text-xs text-muted mt-0.5">{doc.failed_pages} 页未完全成功，可在列表菜单重试</span>}
                </span>
              </div>
              <div className="px-3 py-2.5 flex justify-between">
                <span className="text-secondary">人工修改</span>
                <span className="text-ink">{doc.manual_edited_count ?? 0} 句已校订锁定</span>
              </div>
              <div className="px-3 py-2.5 flex justify-between">
                <span className="text-secondary">导入时间</span>
                <span className="text-ink">{formatFullDateTime(doc.created_at)}</span>
              </div>
              {doc.error_message && (
                <div className="px-3 py-2.5 text-secondary leading-relaxed bg-surface-subtle">{doc.error_message}</div>
              )}
              {doc.active_task?.last_error && (
                <div className="px-3 py-2.5 text-secondary leading-relaxed">
                  {pauseReasonText(doc.active_task.pause_reason) || doc.active_task.status}：{doc.active_task.last_error}
                </div>
              )}
            </div>

            <div className="flex flex-wrap gap-2">
              <Button variant="default" size="sm" onClick={() => navigate(`/reader/${doc.id}`)}>
                <FileText className="h-3.5 w-3.5" />
                打开阅读
              </Button>
              <a
                href={`/api/documents/${doc.id}/file`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 h-8 px-3 rounded-[6px] text-xs font-medium border border-border-strong bg-surface hover:bg-surface-subtle text-ink"
              >
                <ExternalLink className="h-3.5 w-3.5" />
                查看原始 PDF
              </a>
              <Button variant="outline" size="sm" loading={reparseBusy} onClick={handleReparse}>
                <RefreshCw className="h-3 w-3" />
                重新解析
              </Button>
            </div>

            <div>
              <div className="flex items-center justify-between mb-2">
                <h4 className="text-xs font-semibold text-ink">阅读记录</h4>
                <span className="text-[11px] text-muted">累计 {formatDuration(totalDuration)}</span>
              </div>
              {doc.reading_sessions && doc.reading_sessions.length > 0 ? (
                <div className="space-y-1.5">
                  {doc.reading_sessions.map((s) => (
                    <div key={s.id} className="flex items-center justify-between rounded-md bg-surface-subtle px-3 py-2 text-xs">
                      <span className="text-secondary">{formatFullDateTime(s.started_at)}</span>
                      <span className="text-ink tabular-nums">
                        读到第 {s.page_number} 页（{formatDuration(s.duration_seconds)}）
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-muted py-3">还没有阅读记录。打开文献阅读后会自动记录位置与时长。</p>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
