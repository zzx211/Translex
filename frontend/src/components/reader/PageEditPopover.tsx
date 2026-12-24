import * as React from "react";
import { Check, History, Loader2, RefreshCw, Undo2, X } from "lucide-react";
import { api, ApiError } from "../../lib/api";
import { useSentenceEditor } from "../../hooks/useSentenceEditor";
import type { AlignmentItem, Sentence } from "../../types";
import { Button } from "../ui/button";
import { useConfirm } from "../ui/modals";
import { useToast } from "../ui/toast";

export type EditTarget =
  | { kind: "group"; item: AlignmentItem }
  | { kind: "flabel"; labelId: string; text: string; sourceText: string };

export function PageEditPopover({
  docId,
  target,
  anchorX,
  anchorY,
  canMergeNext,
  onClose,
  onChanged,
  onOpenHistory,
  onOpenSplit,
  onMergeNext,
}: {
  docId: string;
  target: EditTarget;
  anchorX: number;
  anchorY: number;
  canMergeNext: boolean;
  onClose: () => void;
  onChanged: (pageNumber: number) => void;
  onOpenHistory: (item: AlignmentItem) => void;
  onOpenSplit: (item: AlignmentItem) => void;
  onMergeNext: (item: AlignmentItem) => void;
}) {
  const { toast } = useToast();
  const confirm = useConfirm();
  const [busyAction, setBusyAction] = React.useState<string | null>(null);
  const [retranslateOpen, setRetranslateOpen] = React.useState(false);
  const taRef = React.useRef<HTMLTextAreaElement>(null);
  const cardRef = React.useRef<HTMLDivElement>(null);

  const isGroup = target.kind === "group";
  const item = isGroup ? target.item : null;
  const labelId = target.kind === "flabel" ? target.labelId : null;
  const pageNumber = item ? item.page_number : 0;
  const isCustomGroup = item ? Boolean(item.is_group || item.is_split) : false;
  const firstSid = item ? item.sentence_ids[0] : "";

  const onSave = React.useCallback(
    async (text: string, baseRevision: number) => {
      if (item && isCustomGroup) {
        const r = await api.editGroup(docId, item.id, text);
        return { savedText: r.translation };
      }
      if (item) {
        const s: Sentence = await api.updateSentence(firstSid, text, baseRevision);
        return { savedText: s.final_translation || text, revision: s.revision };
      }
      const r = await api.updateFigureLabel(docId, labelId!, text);
      return { savedText: r.translation, revision: 1 };
    },
    [docId, item, isCustomGroup, firstSid, labelId]
  );

  const serverValue = item ? item.translation || "" : target.kind === "flabel" ? target.text : "";
  const serverRevision = item ? item.revision || 0 : 0;

  const editor = useSentenceEditor({
    storageKey: `${docId}:${isGroup ? `g:${item!.id}` : `fl:${labelId}`}`,
    serverValue,
    serverRevision,
    onSave,
  });

  React.useEffect(() => {
    editor.startEditing();
    // Focus textarea after mount.
    const t = setTimeout(() => taRef.current?.focus({ preventScroll: true }), 30);
    return () => clearTimeout(t);
  }, [target.kind, item?.id, labelId]);

  React.useLayoutEffect(() => {
    if (taRef.current) {
      taRef.current.style.height = "auto";
      taRef.current.style.height = `${Math.max(72, Math.min(220, taRef.current.scrollHeight))}px`;
    }
  }, [editor.draft]);

  // Close on Escape handled in textarea too; close when clicking outside (after save attempt).
  React.useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (cardRef.current && !cardRef.current.contains(e.target as Node)) {
        editor.finishEditing().then(() => onClose());
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [editor, onClose]);

  // Escape closes popover even when focus has not entered textarea yet (IME composition safe).
  // Textarea handles its own Escape with stopPropagation so this never double-fires from inside textarea.
  React.useEffect(() => {
    const onDocKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || (e as KeyboardEvent & { isComposing?: boolean }).isComposing) return;
      e.preventDefault();
      if (retranslateOpen) {
        setRetranslateOpen(false);
        return;
      }
      editor.cancelEdit();
      onClose();
    };
    document.addEventListener("keydown", onDocKey);
    return () => document.removeEventListener("keydown", onDocKey);
  }, [retranslateOpen, editor, onClose]);

  const runBusy = async (key: string, fn: () => Promise<void>) => {
    if (busyAction) return;
    setBusyAction(key);
    try {
      await fn();
    } catch (err) {
      toast({
        type: "info",
        title: err instanceof ApiError ? err.message : "操作未完成，请稍后重试。",
        durationMs: 7000,
      });
    } finally {
      setBusyAction(null);
    }
  };

  const doUndo = () =>
    runBusy("undo", async () => {
      if (isCustomGroup && item) {
        await api.undoGroup(docId, item.id);
      } else if (firstSid) {
        const s = await api.undoSentence(firstSid);
        editor.adoptValue(s.final_translation || "", s.revision);
      }
      onChanged(pageNumber);
      toast({ type: "success", title: "已撤销上次保存的修改" });
    });

  const doRestoreMachine = () =>
    runBusy("restore", async () => {
      if (isCustomGroup && item) await api.resetAlignment(docId, item.id);
      const s = await api.restoreMachine(firstSid);
      editor.adoptValue(s.final_translation || "", s.revision);
      onChanged(pageNumber);
      toast({ type: "info", title: "已恢复机器翻译" });
    });

  const doRetranslate = (replaceManual: boolean) =>
    runBusy("retranslate", async () => {
      try {
        const r = await api.retranslateSentence(firstSid, replaceManual);
        if (!isCustomGroup) editor.adoptValue(r.sentence.final_translation || "", r.sentence.revision);
        await new Promise((r) => setTimeout(r, 200));
        onChanged(pageNumber);
        setRetranslateOpen(false);
        toast({
          type: "success",
          title: r.result.manual_kept > 0 ? "机器译文已更新，人工修改已保留" : "已重新翻译",
        });
      } finally {
        // keep toast simple
      }
    });

  const doFinish = async () => {
    await editor.finishEditing();
    onChanged(pageNumber);
    onClose();
  };

  const doCancel = () => {
    editor.cancelEdit();
    onClose();
  };

  const statusLabel = () => {
    if (editor.status === "saving") return "保存中…";
    if (editor.status === "saved") return editor.lastSavedAt ? `已保存 ${editor.lastSavedAt}` : "已自动保存";
    if (editor.status === "dirty") return "待保存（自动保存开启）";
    if (editor.status === "error") return "保存失败，将自动重试";
    if (editor.status === "conflict") return "版本冲突";
    return "编辑中";
  };

  const width = 440;
  const left = Math.max(12, Math.min((typeof window !== "undefined" ? window.innerWidth : 1440) - width - 12, Math.round(anchorX - width / 2)));
  const vh = typeof window !== "undefined" ? window.innerHeight : 900;
  const estH = 330;
  const top = anchorY + 24 + estH < vh ? Math.round(anchorY + 16) : Math.max(12, Math.round(anchorY - estH - 12));

  return (
    <div
      ref={cardRef}
      data-testid="page-edit-popover"
      className="fixed z-50 rounded-[10px] border border-border-strong bg-surface shadow-modal p-3.5 space-y-2.5"
      style={{ left: `${left}px`, top: `${top}px`, width: `${width}px`, maxWidth: "94vw" }}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="text-[11px] text-secondary leading-snug line-clamp-2 max-w-[92%]" title={item ? item.source_text : target.kind === "flabel" ? target.sourceText : ""}>
          <span className="font-medium text-ink">原文：</span>
          {item ? item.source_text : target.kind === "flabel" ? target.sourceText : ""}
        </div>
        <button type="button" aria-label="关闭编辑弹窗" onClick={doCancel} className="p-1 text-muted hover:text-ink rounded">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <textarea
        ref={taRef}
        value={editor.draft}
        aria-label="编辑中文译文"
        onChange={(e) => editor.setDraft(e.target.value)}
        onCompositionStart={editor.beginComposition}
        onCompositionEnd={editor.endComposition}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            doCancel();
          } else if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
            e.preventDefault();
            doFinish();
          }
        }}
        className="block w-full resize-none overflow-y-auto rounded-[7px] border border-border-strong bg-surface px-3 py-2 text-[14px] text-ink leading-relaxed transition-colors focus:outline-none focus:border-accent focus:shadow-focus"
      />

      {editor.recoveredDraft !== null && (
        <div className="rounded-[7px] bg-surface-subtle border border-border px-2.5 py-2 text-xs text-ink">
          有未保存的本地草稿
          <button type="button" className="font-semibold underline ml-2" onClick={editor.recoverDraft}>恢复</button>
          <button type="button" className="ml-2" onClick={editor.dismissRecoveredDraft}>忽略</button>
        </div>
      )}

      {editor.status === "conflict" && (
        <div className="rounded-[7px] bg-surface-subtle border border-border p-2.5 text-xs text-ink space-y-1.5" role="alert">
          <div>{editor.errorMessage || "译文已在别处修改"}</div>
          <div className="flex gap-2">
            <Button size="xs" variant="default" onClick={editor.resolveConflictKeepMine}>保留我的版本</Button>
            <Button size="xs" variant="outline" onClick={editor.resolveConflictUseServer}>采用最新版本</Button>
          </div>
        </div>
      )}

      <div className="space-y-2.5 pt-0.5">
        <div className="flex flex-wrap items-center gap-1">
          {isGroup && (
            <>
              <Button size="xs" variant="ghost" onClick={doUndo} loading={busyAction === "undo"} title="撤销上次保存">
                <Undo2 className="h-3 w-3" /> 撤销
              </Button>
              <Button size="xs" variant="ghost" onClick={() => { editor.finishEditing().then(() => { onChanged(pageNumber); onOpenHistory(item!); onClose(); }); }} title="查看修改历史">
                <History className="h-3 w-3" /> 历史
              </Button>
              {item!.is_manually_edited && item!.machine_translation && (
                <Button size="xs" variant="ghost" onClick={doRestoreMachine} loading={busyAction === "restore"}>
                  恢复机翻
                </Button>
              )}
              <Button
                size="xs"
                variant="ghost"
                onClick={() => (item!.is_manually_edited ? setRetranslateOpen(true) : doRetranslate(false))}
                loading={busyAction === "retranslate"}
                title="重新翻译这一句"
              >
                <RefreshCw className="h-3 w-3" /> 重译
              </Button>
              {!isCustomGroup && (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => { editor.finishEditing().then(() => { onChanged(pageNumber); onOpenSplit(item!); onClose(); }); }}
                >
                  拆分
                </Button>
              )}
              {canMergeNext && !isCustomGroup && (
                <Button size="xs" variant="ghost" onClick={() => { editor.finishEditing().then(() => { onMergeNext(item!); onClose(); }); }}>
                  合并下一句
                </Button>
              )}
              {isCustomGroup && (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() =>
                    runBusy("reset", async () => {
                      await api.resetAlignment(docId, item!.id);
                      editor.cancelEdit();
                      onChanged(pageNumber);
                      onClose();
                    })
                  }
                >
                  还原逐句
                </Button>
              )}
            </>
          )}
        </div>
        <div className="flex items-center justify-between gap-2 border-t border-border pt-2.5">
          <span className="text-xs text-secondary tabular-nums">{statusLabel()}</span>
          <div className="flex items-center gap-2">
            <Button size="xs" variant="ghost" onClick={doCancel}>取消</Button>
            <Button size="xs" variant="default" onClick={doFinish}>
              <Check className="h-3 w-3" /> 完成
            </Button>
          </div>
        </div>
      </div>

      {retranslateOpen && item && (
        <div className="fixed inset-0 z-[60] flex items-center justify-center p-4" style={{ backgroundColor: "var(--backdrop)" }} onClick={() => setRetranslateOpen(false)}>
          <div className="w-[420px] max-w-full rounded-[12px] border border-border-strong bg-surface p-4 space-y-3 shadow-modal" onClick={(e) => e.stopPropagation()}>
            <div className="text-sm font-semibold text-ink">这句已有人工修改，如何处理重译结果？</div>
            <p className="text-xs text-secondary leading-relaxed">人工修改默认锁定。你可以只更新机器译文作参考，或明确覆盖当前人工译文。</p>
            <div className="rounded border border-border bg-surface-subtle p-2.5 text-xs text-secondary">{item.translation}</div>
            <Button variant="default" className="w-full" loading={busyAction === "retranslate"} onClick={() => doRetranslate(false)}>
              仅更新机器译文（保留我的修改，推荐）
            </Button>
            <Button
              variant="danger-outline"
              className="w-full"
              disabled={busyAction === "retranslate"}
              onClick={async () => {
                const ok = await confirm({
                  title: "确认用新机器译文覆盖人工修改？",
                  description: "原有修改会保留在修改历史中，覆盖后仍可点击“撤销”找回。",
                  confirmText: "覆盖并重新翻译",
                  danger: true,
                });
                if (ok) doRetranslate(true);
              }}
            >
              用新机器译文覆盖我的修改（可撤销）
            </Button>
            <Button variant="ghost" className="w-full" onClick={() => setRetranslateOpen(false)}>取消</Button>
          </div>
        </div>
      )}
    </div>
  );
}
