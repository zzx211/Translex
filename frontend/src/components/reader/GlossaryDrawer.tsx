import * as React from "react";
import { BookMarked, Check, Plus, Trash2, X } from "lucide-react";
import { api, ApiError } from "../../lib/api";
import type { GlossaryTerm } from "../../types";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Badge } from "../ui/primitives";
import { useToast } from "../ui/toast";

export function GlossaryDrawer({
  docId,
  open,
  onClose,
}: {
  docId: string;
  open: boolean;
  onClose: () => void;
}) {
  const [terms, setTerms] = React.useState<GlossaryTerm[]>([]);
  const [globalTerms, setGlobalTerms] = React.useState<GlossaryTerm[]>([]);
  const [source, setSource] = React.useState("");
  const [target, setTarget] = React.useState("");
  const [loading, setLoading] = React.useState(false);
  const { toast } = useToast();

  const refresh = React.useCallback(async () => {
    if (!open) return;
    setLoading(true);
    try {
      const [d, g] = await Promise.all([api.glossary("document", docId), api.glossary("global")]);
      setTerms(d.items || []);
      setGlobalTerms(g.items || []);
    } catch {
      // keep previous
    } finally {
      setLoading(false);
    }
  }, [docId, open]);

  React.useEffect(() => {
    refresh();
  }, [refresh]);

  if (!open) return null;

  const docTerms = terms.filter((t) => t.scope === "document" && t.document_id === docId);
  const confirmedDocTerms = docTerms.filter((t) => t.confirmed === 1);
  const suggestedTerms = docTerms.filter((t) => t.confirmed === 0);

  const addTerm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!source.trim() || !target.trim()) return;
    try {
      await api.createTerm({ source_term: source.trim(), target_term: target.trim(), scope: "document", document_id: docId, confirmed: true });
      setSource("");
      setTarget("");
      await refresh();
      toast({ type: "success", title: "已添加文档级确认术语", description: "后续翻译与重译会优先采用此译法。" });
    } catch (err) {
      toast({ type: "error", title: "添加失败", description: err instanceof ApiError ? err.message : undefined });
    }
  };

  const renderRow = (t: GlossaryTerm, allowConfirm = false) => (
    <div key={t.id} className="rounded-lg border border-border p-2.5 text-xs space-y-1.5 bg-surface">
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium text-ink break-words">{t.source_term}</span>
        <div className="flex items-center gap-1.5 shrink-0">
          {allowConfirm ? (
            <Button size="xs" variant="default" onClick={async () => { await api.confirmTerm(t.id); refresh(); toast({ type: "success", title: "术语已确认生效" }); }}>
              <Check className="h-3 w-3" /> 确认采用
            </Button>
          ) : (
            <Badge tone={t.confirmed ? "accent" : "outline"} className="text-[10px] px-1.5 py-0">
              {t.confirmed ? "已确认" : "候选"}
            </Badge>
          )}
          <button
            type="button"
            aria-label={`删除术语 ${t.source_term}`}
            onClick={async () => { await api.deleteTerm(t.id); refresh(); }}
            className="text-muted hover:text-ink p-1"
          >
            <Trash2 className="h-3 w-3" />
          </button>
        </div>
      </div>
      <Input
        defaultValue={t.target_term}
        key={`${t.id}-${t.target_term}`}
        aria-label={`术语译法 ${t.source_term}`}
        className="h-8 text-xs"
        onBlur={async (e) => {
          const v = e.target.value.trim();
          if (v && v !== t.target_term) {
            await api.updateTerm(t.id, { target_term: v, confirmed: true });
            refresh();
          } else {
            e.target.value = t.target_term;
          }
        }}
      />
      {t.occurrences > 0 && <div className="text-[10px] text-muted">文中出现约 {t.occurrences} 次</div>}
    </div>
  );

  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-label="文档术语表">
      <div className="absolute inset-0 bg-black/10" onClick={onClose} />
      <div className="relative w-full max-w-[360px] h-full bg-surface border-l border-border shadow-modal flex flex-col">
        <div className="flex items-center justify-between px-4 py-3.5 border-b border-border">
          <span className="flex items-center gap-2 text-sm font-semibold text-ink">
            <BookMarked className="h-4 w-4 text-accent" />
            文档术语表
          </span>
          <button type="button" aria-label="关闭术语表" onClick={onClose} className="p-1.5 rounded text-muted hover:text-ink hover:bg-surface-subtle">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-5">
          <p className="text-[11px] text-secondary leading-relaxed">
            用户确认的术语会注入模型提示词，优先级高于模型自行生成的译法。文档术语优先于全局术语。
          </p>

          <form onSubmit={addTerm} className="space-y-2 rounded-lg border border-border bg-surface-subtle/40 p-3">
            <div className="text-xs font-medium text-ink">添加确认术语（本文档）</div>
            <Input value={source} onChange={(e) => setSource(e.target.value)} placeholder="英文术语" aria-label="文档术语英文" className="h-8 text-xs" />
            <Input value={target} onChange={(e) => setTarget(e.target.value)} placeholder="中文确认译法" aria-label="文档术语中文" className="h-8 text-xs" />
            <Button type="submit" size="sm" variant="default" className="w-full" disabled={!source.trim() || !target.trim()}>
              <Plus className="h-3.5 w-3.5" /> 添加并确认
            </Button>
          </form>

          <section className="space-y-2">
            <h4 className="text-xs font-semibold text-ink">已确认术语（{confirmedDocTerms.length}）</h4>
            {confirmedDocTerms.length === 0 ? (
              <p className="text-xs text-muted py-2">暂无确认的文档术语。</p>
            ) : (
              confirmedDocTerms.map((t) => renderRow(t))
            )}
          </section>

          {suggestedTerms.length > 0 && (
            <section className="space-y-2">
              <h4 className="text-xs font-semibold text-ink">自动识别的候选译法（{suggestedTerms.length}）</h4>
              <p className="text-[11px] text-muted">确认后才会作为强制术语参与后续翻译。</p>
              {suggestedTerms.map((t) => renderRow(t, true))}
            </section>
          )}

          <section className="space-y-2 pt-2 border-t border-border">
            <h4 className="text-xs font-semibold text-secondary">全局确认术语（{globalTerms.length}）</h4>
            {globalTerms.length === 0 ? (
              <p className="text-xs text-muted">可在“设置 → 翻译偏好”中维护全局术语。</p>
            ) : (
              globalTerms.slice(0, 25).map((t) => (
                <div key={t.id} className="flex items-center justify-between text-xs px-2 py-1.5 rounded bg-surface-subtle/60">
                  <span className="text-ink">{t.source_term}</span>
                  <span className="text-secondary">→ {t.target_term}</span>
                </div>
              ))
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
