import * as React from "react";
import { History, Loader2, RotateCcw, Undo2 } from "lucide-react";
import { api, ApiError, downloadExport, downloadLayoutPdf } from "../../lib/api";
import type { AlignmentItem } from "../../types";
import { formatFullDateTime } from "../../lib/format";
import { Button } from "../ui/button";
import { Input, Select, Textarea } from "../ui/input";
import { Badge } from "../ui/primitives";
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader } from "../ui/dialog";
import { useToast } from "../ui/toast";

const SOURCE_LABELS: Record<string, string> = {
  manual: "人工修改",
  restore_machine: "恢复机器翻译",
  machine: "机器翻译",
  machine_background: "后台机翻更新（已保留人工）",
  retranslate_replace: "重译覆盖",
  history_restore: "恢复历史版本",
  undo_audit: "撤销操作",
  merge: "合并对应",
  split: "拆分对应",
  group_edit: "编辑合并译文",
};

export function HistoryModal({
  docId,
  item,
  onClose,
  onChanged,
}: {
  docId: string;
  item: AlignmentItem | null;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const [loading, setLoading] = React.useState(true);
  const [entries, setEntries] = React.useState<any[]>([]);
  const [groupHistories, setGroupHistories] = React.useState<Record<string, any[]>>({});
  const [alignHistory, setAlignHistory] = React.useState<any[]>([]);
  const [busy, setBusy] = React.useState(false);
  const { toast } = useToast();

  const load = React.useCallback(async () => {
    if (!item) return;
    setLoading(true);
    try {
      if (item.is_group || item.is_split) {
        const r = await api.groupHistory(docId, item.id);
        setAlignHistory(r.alignment_history || []);
        setGroupHistories(r.sentence_histories || {});
        setEntries(r.sentence_histories?.[item.sentence_ids[0]] || []);
      } else {
        const r = await api.sentenceHistory(item.sentence_ids[0]);
        setEntries(r.items || []);
        setAlignHistory([]);
        setGroupHistories({});
      }
    } catch (err) {
      toast({ type: "error", title: "无法加载修改历史", description: err instanceof Error ? err.message : undefined });
    } finally {
      setLoading(false);
    }
  }, [docId, item?.id]);

  React.useEffect(() => {
    load();
  }, [load]);

  if (!item) return null;
  const sid = item.sentence_ids[0];
  const isCustomGroup = item.is_group || item.is_split;

  const act = (key: string, fn: () => Promise<void>) => {
    setBusy(true);
    fn()
      .then(async () => {
        await Promise.all([load(), onChanged()]);
      })
      .catch((err) => {
        toast({ type: "info", title: "未能执行", description: err instanceof ApiError ? err.message : "操作失败" });
      })
      .finally(() => setBusy(false));
  };

  return (
    <Dialog open={Boolean(item)} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent wide onClose={onClose} className="max-w-2xl">
        <DialogHeader
          title={isCustomGroup ? "译文块修改历史与对应关系" : "句子修改历史"}
          description={isCustomGroup ? `包含 ${item.sentence_ids.length} 个关联源句 ID，所有人工操作均可追溯。` : `句子 ID：${sid}`}
        />
        <DialogBody className="space-y-4">
          <div className="rounded-lg border border-border bg-surface-subtle/50 p-3 text-xs space-y-1">
            <div className="text-muted">原文</div>
            <div className="text-ink leading-relaxed">{item.source_text}</div>
            {item.machine_translation && (
              <div className="pt-2 border-t border-border text-secondary">
                <span className="text-muted">当前机器译文：</span>{item.machine_translation}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() =>
                act("undo", async () => {
                  if (isCustomGroup) await api.undoGroup(docId, item.id);
                  else await api.undoSentence(sid);
                  toast({ type: "success", title: "已撤销上次修改" });
                })
              }
            >
              <Undo2 className="h-3.5 w-3.5" />
              撤销上次保存
            </Button>
            {item.machine_translation && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() =>
                  act("restore", async () => {
                    if (isCustomGroup) await api.resetAlignment(docId, item.id);
                    await api.restoreMachine(sid);
                    toast({ type: "success", title: "已恢复机器翻译" });
                    onClose();
                  })
                }
              >
                <RotateCcw className="h-3.5 w-3.5" />
                恢复机器翻译
              </Button>
            )}
          </div>

          {loading ? (
            <div className="py-10 text-center text-xs text-muted flex items-center justify-center gap-2">
              <Loader2 className="h-4 w-4 animate-spin" /> 正在加载历史…
            </div>
          ) : (
            <>
              {alignHistory.length > 0 && (
                <div className="space-y-2">
                  <div className="text-xs font-semibold text-ink">合并 / 拆分块编辑记录</div>
                  {alignHistory.map((h) => (
                    <div key={h.id} className="rounded-md border border-border p-2.5 text-xs">
                      <div className="flex items-center justify-between text-muted text-[11px] mb-1">
                        <span>{SOURCE_LABELS[h.source] || h.source} · {formatFullDateTime(h.created_at)}</span>
                        <Button size="xs" variant="ghost" disabled={busy || !h.new_text} onClick={() =>
                          act("grestore", async () => {
                            await api.editGroup(docId, item.id, h.new_text);
                            toast({ type: "success", title: "已恢复该块版本" });
                          })
                        }>恢复此版本</Button>
                      </div>
                      <div className="text-ink">{h.new_text || "（已拆分/合并）"}</div>
                    </div>
                  ))}
                </div>
              )}

              {!isCustomGroup && entries.length === 0 ? (
                <div className="py-6 text-center text-xs text-muted">暂无历史记录</div>
              ) : (
                <div className="space-y-2.5">
                  <div className="text-xs font-semibold text-ink">
                    {isCustomGroup ? "各源句的逐句历史" : `版本记录（最近 ${entries.length} 条）`}
                  </div>
                  {!isCustomGroup
                    ? entries.map((h) => (
                        <div key={h.id} className="rounded-lg border border-border p-3 text-xs space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="flex items-center gap-2">
                              <Badge tone={h.source === "manual" ? "accent" : "outline"} className="text-[10px]">
                                {SOURCE_LABELS[h.source] || h.source}
                              </Badge>
                              <span className="text-muted text-[11px]">{formatFullDateTime(h.created_at)}</span>
                            </span>
                            {h.new_final_translation !== null && (
                              <Button
                                size="xs"
                                variant="ghost"
                                disabled={busy}
                                onClick={() =>
                                  act("hist", async () => {
                                    await api.restoreHistoryVersion(sid, h.id);
                                    toast({ type: "success", title: "已恢复到此历史版本" });
                                  })
                                }
                              >
                                恢复此版本
                              </Button>
                            )}
                          </div>
                          {h.old_final_translation && h.old_final_translation !== h.new_final_translation && (
                            <div className="text-muted line-clamp-2">原：{h.old_final_translation}</div>
                          )}
                          <div className="text-ink leading-relaxed">新：{h.new_final_translation || "（空）"}</div>
                        </div>
                      ))
                    : Object.entries(groupHistories).map(([gsid, list]) =>
                        (list || []).length ? (
                          <div key={gsid} className="rounded-lg border border-border p-3 text-xs space-y-1.5">
                            <div className="text-[11px] text-muted font-mono">源句 {gsid.slice(0, 8)}…</div>
                            {(list as any[]).slice(0, 8).map((h: any) => (
                              <div key={h.id} className="flex items-start justify-between gap-2 border-t border-border pt-1.5">
                                <div className="min-w-0">
                                  <span className="text-accent">{SOURCE_LABELS[h.source] || h.source}</span>
                                  <span className="text-muted ml-2">{formatFullDateTime(h.created_at)}</span>
                                  <div className="text-ink mt-0.5 line-clamp-2">{h.new_final_translation || ""}</div>
                                </div>
                                <Button size="xs" variant="ghost" disabled={busy || h.new_final_translation === null} onClick={() =>
                                  act("ghist", async () => {
                                    await api.restoreHistoryVersion(gsid, h.id);
                                    toast({ type: "success", title: "已恢复该句历史版本" });
                                  })
                                }>恢复</Button>
                              </div>
                            ))}
                          </div>
                        ) : null
                      )}
                </div>
              )}
            </>
          )}
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>关闭</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function initialSplitParts(text: string): string[] {
  const cleaned = (text || "").trim();
  if (!cleaned) return ["", ""];
  const sentences = cleaned.match(/[^。！？.!?]+[。！？.!?]?/g) || [cleaned];
  if (sentences.length >= 2) {
    const half = cleaned.length / 2;
    let acc = 0;
    let cut = 1;
    for (let i = 0; i < sentences.length; i++) {
      acc += sentences[i].length;
      if (acc >= half) {
        cut = i + 1;
        break;
      }
    }
    cut = Math.max(1, Math.min(sentences.length - 1, cut));
    return [sentences.slice(0, cut).join("").trim(), sentences.slice(cut).join("").trim()];
  }
  // Split near middle comma or space.
  const mid = Math.floor(cleaned.length / 2);
  const slice = cleaned.slice(Math.max(0, mid - 20), mid + 20);
  const commaRel = Math.max(slice.lastIndexOf("，"), slice.lastIndexOf("；"), slice.lastIndexOf(", "));
  const cut = commaRel >= 0 ? Math.max(0, mid - 20) + commaRel + 1 : mid;
  return [cleaned.slice(0, cut).trim(), cleaned.slice(cut).trim()];
}

export function SplitDialog({
  docId,
  item,
  onClose,
  onDone,
}: {
  docId: string;
  item: AlignmentItem | null;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const [parts, setParts] = React.useState<string[]>(["", ""]);
  const [busy, setBusy] = React.useState(false);
  const { toast } = useToast();

  React.useEffect(() => {
    if (item) setParts(initialSplitParts(item.translation));
  }, [item?.id]);

  if (!item) return null;

  const submit = async () => {
    const cleaned = parts.map((p) => p.trim());
    if (cleaned.some((p) => !p)) {
      toast({ type: "warning", title: "每个拆分片段都不能为空" });
      return;
    }
    setBusy(true);
    try {
      await api.splitGroup(docId, item.id, cleaned);
      toast({ type: "success", title: "已拆分为一对多译文对应", description: "点击原文句子会同时高亮所有拆分片段。" });
      await onDone();
      onClose();
    } catch (err) {
      toast({ type: "error", title: "拆分失败", description: err instanceof Error ? err.message : undefined });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={Boolean(item)} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent onClose={onClose}>
        <DialogHeader title="拆分译文（一对多对应）" description="将一句英文拆分为多个中文译文片段，所有片段都与同一个源句 ID 关联。" />
        <DialogBody className="space-y-3">
          <div className="rounded-md bg-surface-subtle p-3 text-xs text-secondary leading-relaxed">
            英文原文：{item.source_text}
          </div>
          {parts.map((p, idx) => (
            <div key={idx}>
              <div className="flex items-center justify-between mb-1">
                <label className="text-xs font-medium text-secondary">译文片段 {idx + 1}</label>
                {parts.length > 2 && (
                  <button type="button" onClick={() => setParts((prev) => prev.filter((_, i) => i !== idx))} className="text-xs text-secondary hover:text-ink hover:underline">
                    移除片段
                  </button>
                )}
              </div>
              <Textarea
                value={p}
                rows={2}
                aria-label={`译文片段 ${idx + 1}`}
                onChange={(e) => setParts((prev) => prev.map((v, i) => (i === idx ? e.target.value : v)))}
              />
            </div>
          ))}
          {parts.length < 8 && (
            <Button size="sm" variant="outline" onClick={() => setParts((prev) => [...prev, ""])}>+ 再添加一个片段</Button>
          )}
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>取消</Button>
          <Button variant="default" loading={busy} onClick={submit}>确认拆分</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function ExportDialog({
  open,
  onClose,
  docId,
  pageCount,
  currentPage,
}: {
  open: boolean;
  onClose: () => void;
  docId: string;
  pageCount: number;
  currentPage: number;
}) {
  const [format, setFormat] = React.useState("pdf");
  const [mode, setMode] = React.useState("bilingual");
  const [startPage, setStartPage] = React.useState(1);
  const [endPage, setEndPage] = React.useState(pageCount);
  const [includeUntranslated, setIncludeUntranslated] = React.useState(true);
  const [currentOnly, setCurrentOnly] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const { toast } = useToast();

  React.useEffect(() => {
    if (open) {
      setEndPage(Math.max(1, pageCount));
      setStartPage(1);
      setCurrentOnly(false);
    }
  }, [open, pageCount]);

  const submit = async () => {
    setBusy(true);
    try {
      const sp = currentOnly ? currentPage : startPage;
      const ep = currentOnly ? currentPage : endPage;
      const name = mode === "layout_dual"
        ? await downloadLayoutPdf(docId, { start_page: sp, end_page: ep })
        : await downloadExport(docId, {
            format,
            mode,
            start_page: sp,
            end_page: ep,
            include_untranslated: includeUntranslated,
          });
      toast({ type: "success", title: "导出成功，已开始下载", description: name });
      onClose();
    } catch (err) {
      toast({ type: "error", title: "导出失败", description: err instanceof Error ? err.message : undefined, durationMs: 8000 });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent onClose={onClose}>
        <DialogHeader title="导出翻译结果" description="导出内容使用最终译文（优先包含你的所有人工修改和合并/拆分调整）。" />
        <DialogBody className="space-y-4">
          {mode !== "layout_dual" && (
          <div>
            <div className="text-xs font-medium text-secondary mb-2">文件格式</div>
            <div className="grid grid-cols-3 gap-2">
              {[
                { key: "pdf", label: "PDF 文档" },
                { key: "docx", label: "Word (DOCX)" },
                { key: "markdown", label: "Markdown" },
              ].map((f) => (
                <button
                  key={f.key}
                  type="button"
                  onClick={() => setFormat(f.key)}
                  className={`rounded-lg border py-2.5 text-xs font-medium transition-colors ${
                    format === f.key ? "border-accent bg-accent-soft text-accent" : "border-border text-secondary hover:bg-surface-subtle"
                  }`}
                >
                  {f.label}
                </button>
              ))}
            </div>
          </div>
          )}

          <div>
            <div className="text-xs font-medium text-secondary mb-2">内容模式</div>
            <div className="flex flex-wrap gap-2">
              {[
                { key: "bilingual", label: "中英对照" },
                { key: "zh", label: "纯中文" },
                { key: "en", label: "纯英文" },
                { key: "layout_dual", label: "版式对照 PDF" },
              ].map((m) => (
                <Button key={m.key} size="sm" variant={mode === m.key ? "default" : "outline"} onClick={() => setMode(m.key)}>
                  {m.label}
                </Button>
              ))}
            </div>
            {mode === "layout_dual" && (
              <p className="mt-2 text-xs text-secondary leading-relaxed">左右并排版式保持 PDF：每页左侧为原始 PDF 原页，右侧为按原坐标回填中文的译文页（公式保持原矢量格式，图内标签原位中文），与阅读页并排视图一致。</p>
            )}
            {mode === "zh" && (
              <p className="mt-2 text-[11px] text-muted">参考文献默认保留原文；若你人工修改过参考文献，则导出你的修改。</p>
            )}
          </div>

          <div className="space-y-2.5 border-t border-border pt-3">
            <label className="flex items-center gap-2 text-xs text-ink cursor-pointer">
              <input type="checkbox" checked={currentOnly} onChange={(e) => setCurrentOnly(e.target.checked)} className="" />
              仅导出当前第 {currentPage} 页
            </label>
            {!currentOnly && (
              <div className="flex items-center gap-2 text-xs text-secondary">
                <span>页码范围</span>
                <Input
                  type="number"
                  min={1}
                  max={Math.max(1, pageCount)}
                  value={startPage}
                  aria-label="导出起始页"
                  onChange={(e) => setStartPage(Math.max(1, Math.min(Number(e.target.value) || 1, Math.max(1, pageCount))))}
                  className="w-20 h-8"
                />
                <span>至</span>
                <Input
                  type="number"
                  min={startPage}
                  max={Math.max(1, pageCount)}
                  value={endPage}
                  aria-label="导出结束页"
                  onChange={(e) => setEndPage(Math.max(startPage, Math.min(Number(e.target.value) || 1, Math.max(1, pageCount))))}
                  className="w-20 h-8"
                />
                <span className="text-muted">（共 {pageCount} 页）</span>
              </div>
            )}
            {mode !== "layout_dual" && (
              <label className="flex items-center gap-2 text-xs text-secondary cursor-pointer">
                <input type="checkbox" checked={includeUntranslated} onChange={(e) => setIncludeUntranslated(e.target.checked)} />
                未翻译完成的句子附上原文并标注 [未翻译]（避免静默遗漏）
              </label>
            )}
          </div>
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>取消</Button>
          <Button variant="default" loading={busy} onClick={submit}>导出并下载</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
