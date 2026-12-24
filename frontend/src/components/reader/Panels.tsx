import * as React from "react";
import { ChevronLeft, ChevronRight, ListTree, Search, X } from "lucide-react";
import { api, ApiError } from "../../lib/api";
import type { SearchMatch, TocEntry } from "../../types";
import { Input } from "../ui/input";
import { Badge } from "../ui/primitives";
import { HighlightedText } from "./HighlightedText";

export interface PageSummary {
  page_number: number;
  page_id: string;
  status: string;
  sentence_count: number;
  completed_sentences: number;
  error_message?: string | null;
  width?: number | null;
  height?: number | null;
}

export function TocSidebar({
  toc,
  currentPage,
  pageSummaries,
  onJump,
  onClose,
}: {
  toc: TocEntry[];
  currentPage: number;
  pageSummaries: PageSummary[];
  onJump: (page: number, anchorTitle?: string) => void;
  onClose: () => void;
}) {
  let activeTocIdx = -1;
  toc.forEach((t, idx) => {
    if (t.page_number <= currentPage) activeTocIdx = idx;
  });

  // Windowed page grid keeps DOM small even for 1000-page books.
  const WINDOW_SIZE = 100;
  const [windowStart, setWindowStart] = React.useState(() =>
    Math.max(1, Math.min(currentPage - 20, Math.max(1, pageSummaries.length - WINDOW_SIZE + 1)))
  );
  React.useEffect(() => {
    if (currentPage < windowStart || currentPage >= windowStart + WINDOW_SIZE) {
      setWindowStart(Math.max(1, currentPage - 20));
    }
  }, [currentPage, windowStart]);
  const windowPages = pageSummaries.filter(
    (p) => p.page_number >= windowStart && p.page_number < windowStart + WINDOW_SIZE
  );

  const byPage = new Map(pageSummaries.map((p) => [p.page_number, p]));

  return (
    <aside className="w-64 shrink-0 border-r border-border bg-surface flex flex-col h-full" aria-label="目录与页面导航">
      <div className="flex items-center justify-between px-3.5 h-11 border-b border-border shrink-0">
        <span className="flex items-center gap-1.5 text-xs font-semibold text-ink">
          <ListTree className="h-3.5 w-3.5 text-accent" />
          目录导航
        </span>
        <button type="button" aria-label="关闭目录" onClick={onClose} className="p-1 rounded text-muted hover:text-ink hover:bg-surface-subtle">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto py-2">
        {toc.length > 0 ? (
          <ul className="space-y-0.5 px-2">
            {toc.map((t, idx) => (
              <li key={`${idx}-${t.title}`}>
                <button
                  type="button"
                  onClick={() => onJump(t.page_number, t.title)}
                  style={{ paddingLeft: `${8 + Math.max(0, t.level - 1) * 12}px` }}
                  className={`w-full text-left pr-2 py-1.5 rounded-md text-xs leading-snug transition-colors ${
                    idx === activeTocIdx
                      ? "bg-accent-soft text-accent font-medium"
                      : "text-secondary hover:bg-surface-subtle hover:text-ink"
                  }`}
                  title={`${t.title}（第 ${t.page_number} 页）`}
                >
                  <span className="line-clamp-2">{t.title}</span>
                  <span className="ml-1 text-[10px] text-muted">P{t.page_number}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="px-4 py-2 text-xs text-muted">未检测到标题目录，可使用下方页面速览跳转。</p>
        )}

        <details open={toc.length === 0} className="mt-3 border-t border-border pt-2 px-2.5">
          <summary className="cursor-pointer text-[11px] font-semibold text-secondary px-1 py-1 select-none">页面进度速览</summary>
          {pageSummaries.length > WINDOW_SIZE && (
            <div className="flex items-center justify-between text-[10px] text-muted py-1.5 px-1">
              <button
                type="button"
                disabled={windowStart === 1}
                onClick={() => setWindowStart((s) => Math.max(1, s - WINDOW_SIZE / 2))}
                className="hover:text-accent disabled:opacity-30"
              >
                更早
              </button>
              <span>
                {windowStart}–{Math.min(pageSummaries.length, windowStart + WINDOW_SIZE - 1)} 页
              </span>
              <button
                type="button"
                disabled={windowStart + WINDOW_SIZE > pageSummaries.length}
                onClick={() => setWindowStart((s) => Math.min(pageSummaries.length - WINDOW_SIZE + 1, s + WINDOW_SIZE / 2))}
                className="hover:text-accent disabled:opacity-30"
              >
                更后
              </button>
            </div>
          )}
          <div className="grid grid-cols-5 gap-1 py-2">
            {windowPages.map((p) => {
              const cur = p.page_number === currentPage;
              const cls =
                p.status === "completed"
                  ? "bg-accent-soft text-accent border-accent-border/50"
                  : p.status === "failed"
                  ? "bg-surface-subtle text-muted border-border"
                  : p.status === "translating"
                  ? "bg-accent-soft/50 text-accent border-accent/40 animate-pulse-soft"
                  : "bg-surface-subtle text-muted border-border";
              return (
                <button
                  key={p.page_number}
                  type="button"
                  onClick={() => onJump(p.page_number)}
                  title={`第 ${p.page_number} 页 · ${p.status}（完成 ${p.completed_sentences}/${p.sentence_count} 句）`}
                  className={`h-7 rounded border text-[11px] font-medium transition-transform hover:scale-105 ${cls} ${
                    cur ? "ring-2 ring-accent ring-offset-1 ring-offset-surface" : ""
                  }`}
                >
                  {p.page_number}
                </button>
              );
            })}
          </div>
        </details>
      </div>
    </aside>
  );
}

export function SearchPanel({
  docId,
  onClose,
  onJump,
  onQueryChange,
}: {
  docId: string;
  onClose: () => void;
  onJump: (page: number, sentenceId: string) => void;
  onQueryChange?: (q: string) => void;
}) {
  const [query, setQuery] = React.useState("");
  React.useEffect(() => {
    onQueryChange?.(query.trim());
  }, [query, onQueryChange]);
  const [results, setResults] = React.useState<SearchMatch[]>([]);
  const [loading, setLoading] = React.useState(false);
  const [truncated, setTruncated] = React.useState(false);
  const inputRef = React.useRef<HTMLInputElement>(null);
  const seqRef = React.useRef(0);

  React.useEffect(() => {
    inputRef.current?.focus();
  }, []);

  React.useEffect(() => {
    const q = query.trim();
    if (!q) {
      setResults([]);
      setLoading(false);
      return;
    }
    const timer = setTimeout(async () => {
      const seq = ++seqRef.current;
      setLoading(true);
      try {
        const r = await api.searchDocument(docId, q);
        if (seq !== seqRef.current) return;
        setResults(r.items || []);
        setTruncated(Boolean(r.truncated));
      } catch {
        if (seq === seqRef.current) setResults([]);
      } finally {
        if (seq === seqRef.current) setLoading(false);
      }
    }, 260);
    return () => clearTimeout(timer);
  }, [query, docId]);

  return (
    <div className="fixed right-4 top-16 z-40 w-[min(92vw,400px)] rounded-[10px] border border-border-strong bg-surface shadow-modal overflow-hidden" role="search" aria-label="文档内搜索">
      <div className="flex items-center gap-2 px-3.5 py-2.5 border-b border-border">
        <Search className="h-4 w-4 text-muted shrink-0" />
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.stopPropagation();
              onClose();
            }
          }}
          placeholder="搜索英文原文或中文译文…（Enter 跳转首条）"
          aria-label="文档内搜索关键词"
          className="flex-1 bg-transparent text-sm text-ink placeholder:text-muted focus:outline-none"
        />
        <button type="button" aria-label="关闭搜索" onClick={onClose} className="p-1 rounded text-muted hover:text-ink hover:bg-surface-subtle">
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="max-h-[56vh] overflow-y-auto">
        {!query.trim() ? (
          <div className="px-4 py-6 text-xs text-secondary leading-relaxed">
            输入英文或中文关键词即可在全文句子中搜索。点击结果直接跳到对应页并高亮该句及其关联译文。
            <div className="mt-2 text-muted">快捷键：⌘/Ctrl + F 打开搜索，Esc 关闭。</div>
          </div>
        ) : loading && results.length === 0 ? (
          <div className="px-4 py-6 text-xs text-muted text-center">正在搜索…</div>
        ) : results.length === 0 ? (
          <div className="px-4 py-6 text-xs text-muted text-center">未找到包含“{query.trim()}”的内容</div>
        ) : (
          <>
            <div className="px-3.5 py-2 text-[11px] text-muted bg-surface-subtle/50 border-b border-border">
              {results.length} 处匹配{truncated ? "（结果较多，仅显示前 60 条，建议输入更精确的关键词）" : ""}
            </div>
            <ul className="divide-y divide-border">
              {results.map((r) => (
                <li key={`${r.sentence_id}-${r.page_number}`}>
                  <button
                    type="button"
                    onClick={() => onJump(r.page_number, r.sentence_id)}
                    className="w-full text-left px-3.5 py-2.5 hover:bg-accent-soft/35 transition-colors"
                  >
                    <div className="flex items-center gap-1.5 mb-1">
                      <Badge tone="accent" className="text-[10px] px-1.5 py-0">第 {r.page_number} 页</Badge>
                      <span className="text-[10px] text-muted">
                        {r.matched_in === "source" ? "英文匹配" : r.matched_in === "translation" ? "中文匹配" : "中英匹配"}
                      </span>
                    </div>
                    <div className="text-xs text-ink leading-relaxed">
                      <HighlightedText text={r.snippet} query={query.trim()} />
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
