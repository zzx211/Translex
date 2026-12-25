import * as React from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  ArrowLeft,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  Info,
  ListTree,
  Loader2,
  Maximize2,
  Minus,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  SunMoon,
  Check,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { computeLinkedGroupIds } from "../lib/alignment";
import type { AlignmentItem, DocumentDetails, DocumentItem, FigureLabelInfo, PageResponse } from "../types";
import { findHitBBox, type PdfBBox } from "../lib/pdfHit";
import { documentStatusInfo, isDocumentInProgress, pauseReasonText } from "../lib/format";
import { useApp } from "../context/AppContext";
import { Button } from "../components/ui/button";
import { Badge, Menu, MenuItem, ProgressBar } from "../components/ui/primitives";
import { useToast } from "../components/ui/toast";
import { TocSidebar, SearchPanel, type PageSummary } from "../components/reader/Panels";
import { ExportDialog, HistoryModal, SplitDialog } from "../components/reader/ReaderDialogs";
import { ReaderPagePair, type OverlayRect } from "../components/reader/ReaderPagePair";
import { PageEditPopover, type EditTarget } from "../components/reader/PageEditPopover";

interface HoverState {
  pageNumber: number;
  targetKey: string;
  title: string;
  mainText: string;
  leftRects: number[][];
  rightRects: number[][];
  clientX: number;
  clientY: number;
}

interface EditState {
  pageNumber: number;
  target: EditTarget;
  anchorX: number;
  anchorY: number;
  canMergeNext: boolean;
}

function doubleRaf(): Promise<void> {
  return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
}

export function ReaderPage() {
  const { documentId = "" } = useParams();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { settings, updateSettings, modelStatus, startModel, setOnboardingOpen, subscribeEvent, modelBusyAction, summary } = useApp();
  const { toast } = useToast();

  const [doc, setDoc] = React.useState<DocumentDetails | null>(null);
  const [pageSummaries, setPageSummaries] = React.useState<PageSummary[]>([]);
  const [currentVisiblePage, setCurrentVisiblePage] = React.useState(() => {
    if (typeof window === "undefined") return 1;
    const q = Number(new URLSearchParams(window.location.search).get("page"));
    return Number.isFinite(q) && q >= 1 ? Math.round(q) : 1;
  });
  const [pageInput, setPageInput] = React.useState("1");
  const [initialLoading, setInitialLoading] = React.useState(true);
  const [fatalError, setFatalError] = React.useState<string | null>(null);

  const [tocOpen, setTocOpen] = React.useState(false);
  const [searchOpen, setSearchOpen] = React.useState(false);
  const [searchQuery, setSearchQuery] = React.useState("");
  const [exportOpen, setExportOpen] = React.useState(false);
  const [historyItem, setHistoryItem] = React.useState<AlignmentItem | null>(null);
  const [splitItem, setSplitItem] = React.useState<AlignmentItem | null>(null);
  const [modelBannerDismissed, setModelBannerDismissed] = React.useState(false);

  const [zoom, setZoom] = React.useState(1.0); // 1.0 = fit-width for two pages side by side
  const [fitPageWidth, setFitPageWidth] = React.useState(600);

  const [hover, setHover] = React.useState<HoverState | null>(null);
  const [selectedGroupId, setSelectedGroupId] = React.useState<string | null>(null);
  const [selectedPage, setSelectedPage] = React.useState<number | null>(null);
  const [editState, setEditState] = React.useState<EditState | null>(null);
  const [editMode, setEditMode] = React.useState(true); // true=点击弹编辑；false=阅读模式（框选复制原文/点超链接/只读复制译文）
  const [readView, setReadView] = React.useState<{ source: string; text: string; x: number; y: number } | null>(null);
  const pendingZoomAnchorRef = React.useRef<{ testId: string; relX: number; relY: number; clientX: number; clientY: number } | null>(null);
  const lastMousePosRef = React.useRef<{ x: number; y: number } | null>(null);

  // Per-page image version counters to bust browser cache after edits/label OCR without touching URL layout.
  const imageVerRef = React.useRef<Map<number, number>>(new Map());
  const [, forceImageVerTick] = React.useReducer((x: number) => x + 1, 0);
  const bumpImageVersion = React.useCallback((pn: number) => {
    imageVerRef.current.set(pn, (imageVerRef.current.get(pn) || 0) + 1);
    forceImageVerTick();
  }, []);

  // Page JSON cache (bounded LRU).
  const pagesCacheRef = React.useRef<Map<number, PageResponse>>(new Map());
  const lastAccessRef = React.useRef<Map<number, number>>(new Map());
  const inFlightRef = React.useRef<Map<number, Promise<PageResponse | undefined>>>(new Map());
  const reqSeqRef = React.useRef<Map<number, number>>(new Map());
  const scrollerRef = React.useRef<HTMLDivElement>(null);

  const [, forceTick] = React.useReducer((x: number) => x + 1, 0);
  const currentVisibleRef = React.useRef(1);
  const zoomRef = React.useRef(1.0);
  zoomRef.current = zoom;
  const restoredRef = React.useRef(false);
  const mountedRef = React.useRef(true);
  const scrollSaveTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastReportTsRef = React.useRef(Date.now());
  const lastRatioInPageRef = React.useRef(0);
  const sessionIdRef = React.useRef(
    typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `s-${Date.now()}`
  );
  const docRefreshTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const pageRefreshTimersRef = React.useRef<Map<number, ReturnType<typeof setTimeout>>>(new Map());

  const summaryMap = React.useMemo(() => new Map(pageSummaries.map((s) => [s.page_number, s])), [pageSummaries]);
  const pageCount = Math.max(1, doc?.page_count || pageSummaries.length || 1);

  const pageCssWidth = Math.round(fitPageWidth * zoom);
  const dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
  // Match rendered image pixels to physical screen pixels (~1.05-1.25x oversampling for crisp CJK strokes
  // on both Retina DPR=2 and standard DPR=1 displays), instead of fixed DPI steps that cause hairline aliasing.
  const dpiForPage = React.useCallback(
    (pdfW: number) => {
      // >=1.25x oversampling of physical screen pixels with a 150 DPI floor so small IEEE fonts stay crisp
      // at default fit-width and DPI still increases on zoom.
      const ideal = ((pageCssWidth * dpr * 72) / Math.max(1, pdfW || 595)) * 1.25;
      return Math.max(150, Math.min(300, Math.ceil(ideal / 10) * 10));
    },
    [pageCssWidth, dpr]
  );

  const ensurePageLoaded = React.useCallback(
    (pn: number, force = false): Promise<PageResponse | undefined> => {
      const existing = pagesCacheRef.current.get(pn);
      if (existing && !force) {
        lastAccessRef.current.set(pn, Date.now());
        return Promise.resolve(existing);
      }
      const inflight = inFlightRef.current.get(pn);
      if (inflight && !force) return inflight;

      const seq = (reqSeqRef.current.get(pn) || 0) + 1;
      reqSeqRef.current.set(pn, seq);

      const p = api
        .getPage(documentId, pn)
        .then((res) => {
          if (!mountedRef.current) return res;
          if (reqSeqRef.current.get(pn) === seq) {
            pagesCacheRef.current.set(pn, res);
            lastAccessRef.current.set(pn, Date.now());
            setPageSummaries((prev) =>
              prev.map((s) =>
                s.page_number === pn
                  ? {
                      ...s,
                      status: res.page.status,
                      sentence_count: res.page.sentence_count,
                      completed_sentences: res.page.completed_sentences,
                      error_message: res.page.error_message,
                    }
                  : s
              )
            );
            forceTick();
          }
          return res;
        })
        .catch(() => undefined)
        .finally(() => {
          if (inFlightRef.current.get(pn) === p) inFlightRef.current.delete(pn);
        });

      inFlightRef.current.set(pn, p);
      return p;
    },
    [documentId]
  );

  const trimCacheIfNeeded = React.useCallback(() => {
    const cache = pagesCacheRef.current;
    if (cache.size <= 40) return;
    const entries = Array.from(lastAccessRef.current.entries()).sort((a, b) => a[1] - b[1]);
    let toRemove = cache.size - 30;
    const current = currentVisibleRef.current;
    for (const [pn] of entries) {
      if (toRemove <= 0) break;
      if (Math.abs(pn - current) <= 3) continue;
      cache.delete(pn);
      lastAccessRef.current.delete(pn);
      toRemove -= 1;
    }
    if (toRemove !== 0) forceTick();
  }, []);

  const reportPosition = React.useCallback(
    (page: number, ratioInPage: number, keepalive = false) => {
      if (!documentId || !restoredRef.current) return;
      const now = Date.now();
      const delta = Math.max(0, Math.round((now - lastReportTsRef.current) / 1000));
      lastReportTsRef.current = now;
      lastRatioInPageRef.current = ratioInPage;
      const body = {
        page_number: page,
        scroll_ratio: Math.max(0, Math.min(1, ratioInPage)),
        client_session_id: sessionIdRef.current,
        duration_delta: delta,
      };
      if (keepalive) {
        fetch(`/api/documents/${documentId}/reading-position`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          keepalive: true,
        }).catch(() => {});
      } else {
        api.saveReadingPosition(documentId, body).catch(() => {});
      }
    },
    [documentId]
  );

  const computeCurrentFromScroll = React.useCallback(() => {
    const sc = scrollerRef.current;
    if (!sc) return 1;
    const scRect = sc.getBoundingClientRect();
    const anchorY = scRect.top + sc.clientHeight * 0.32;
    const sections = sc.querySelectorAll("[data-page-section]");
    let bestPn = currentVisibleRef.current;
    let bestDist = Infinity;
    let ratio = lastRatioInPageRef.current;
    sections.forEach((el) => {
      const pn = Number((el as HTMLElement).dataset.pageSection || 0);
      if (!pn) return;
      const r = el.getBoundingClientRect();
      if (r.top <= anchorY && r.bottom >= anchorY) {
        bestPn = pn;
        bestDist = 0;
        ratio = Math.max(0, Math.min(1, (anchorY - r.top) / Math.max(1, r.height)));
      }
      if (bestDist !== 0) {
        const d = Math.min(Math.abs(r.top - anchorY), Math.abs(r.bottom - anchorY));
        if (d < bestDist) {
          bestDist = d;
          bestPn = pn;
          ratio = Math.max(0, Math.min(1, (anchorY - r.top) / Math.max(1, r.height)));
        }
      }
    });
    if (bestPn !== currentVisibleRef.current) {
      currentVisibleRef.current = bestPn;
      setCurrentVisiblePage(bestPn);
      setPageInput(String(bestPn));
    }
    lastRatioInPageRef.current = ratio;
    return bestPn;
  }, []);

  // Always-mounted scroller native scroll listener.
  React.useEffect(() => {
    const sc = scrollerRef.current;
    if (!sc) return;
    let raf: number | null = null;
    const onScroll = () => {
      if (raf !== null) return;
      raf = window.requestAnimationFrame(() => {
        raf = null;
        const pn = computeCurrentFromScroll();
        for (let p = Math.max(1, pn - 1); p <= Math.min(pageCount, pn + 2); p++) ensurePageLoaded(p);
        trimCacheIfNeeded();
        if (scrollSaveTimerRef.current) clearTimeout(scrollSaveTimerRef.current);
        scrollSaveTimerRef.current = setTimeout(() => {
          reportPosition(currentVisibleRef.current, lastRatioInPageRef.current);
        }, 800);
      });
    };
    sc.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      sc.removeEventListener("scroll", onScroll);
      if (raf !== null) window.cancelAnimationFrame(raf);
      if (scrollSaveTimerRef.current) clearTimeout(scrollSaveTimerRef.current);
    };
  }, [computeCurrentFromScroll, ensurePageLoaded, pageCount, reportPosition, trimCacheIfNeeded]);

  // Precise cursor-anchored zoom: anchor a PDF point inside a specific page image so centered mx-auto
  // layout never drifts. Works for Ctrl/Cmd+wheel (and pinch), +/- buttons and keyboard shortcuts.
  const zoomTo = React.useCallback((nextZ: number, clientPos?: { x: number; y: number }) => {
    const clampedZ = Math.max(0.4, Math.min(4.0, Number(nextZ.toFixed(3))));
    const sc = scrollerRef.current;
    if (!sc) {
      zoomRef.current = clampedZ;
      setZoom(clampedZ);
      return;
    }
    const scr = sc.getBoundingClientRect();
    if (scr.width <= 0 || scr.height <= 0) {
      zoomRef.current = clampedZ;
      setZoom(clampedZ);
      return;
    }
    const lm = lastMousePosRef.current;
    const pt =
      clientPos ||
      (lm && lm.x >= scr.left && lm.x <= scr.right && lm.y >= scr.top && lm.y <= scr.bottom
        ? lm
        : { x: scr.left + scr.width / 2, y: scr.top + scr.height / 2 });

    // Match only outer page wrappers on either side (left pdf-page-N or right trans-page-N), never inner images/text layers.
    const hosts = Array.from(
      sc.querySelectorAll<HTMLElement>('[data-testid^="pdf-page-"], [data-testid^="trans-page-"]')
    )
      .filter((el) => {
        const tid = el.getAttribute("data-testid") || "";
        return /^(pdf-page|trans-page)-\d+$/.test(tid);
      })
      .map((el) => ({ el, r: el.getBoundingClientRect() }))
      .filter((h) => h.r.width > 0 && h.r.height > 0);
    let best: { el: HTMLElement; r: DOMRect } | null = null;
    let bestDist = Infinity;
    for (const h of hosts) {
      const { r } = h;
      // Distance to rectangle (0 when cursor is inside this page) so hovering the translated page anchors on it.
      const dx = pt.x < r.left ? r.left - pt.x : pt.x > r.right ? pt.x - r.right : 0;
      const dy = pt.y < r.top ? r.top - pt.y : pt.y > r.bottom ? pt.y - r.bottom : 0;
      const dist = Math.hypot(dx, dy);
      if (dist < bestDist) {
        bestDist = dist;
        best = h;
      }
    }
    if (best) {
      const { el, r } = best;
      const testId = el.getAttribute("data-testid") || "pdf-page-1";
      const relX = Math.max(0, Math.min(1, (pt.x - r.left) / r.width));
      const relY = Math.max(0, Math.min(1, (pt.y - r.top) / r.height));
      pendingZoomAnchorRef.current = { testId, relX, relY, clientX: pt.x, clientY: pt.y };
    }
    zoomRef.current = clampedZ;
    setZoom(clampedZ);
  }, []);

  // Apply scroll correction synchronously before paint once DOM has the new page sizes.
  React.useLayoutEffect(() => {
    const a = pendingZoomAnchorRef.current;
    if (!a) return;
    pendingZoomAnchorRef.current = null;
    const sc = scrollerRef.current;
    if (!sc) return;
    const el = sc.querySelector<HTMLElement>(`[data-testid="${a.testId}"]`);
    if (!el) return;
    const r2 = el.getBoundingClientRect();
    const scr = sc.getBoundingClientRect();
    if (r2.width <= 0 || scr.width <= 0) return;
    const leftInContent = (r2.left - scr.left) + sc.scrollLeft;
    const topInContent = (r2.top - scr.top) + sc.scrollTop;
    sc.scrollLeft = Math.max(0, leftInContent + a.relX * r2.width - (a.clientX - scr.left));
    sc.scrollTop = Math.max(0, topInContent + a.relY * r2.height - (a.clientY - scr.top));
  }, [zoom]);

  // Cursor-anchored zoom:
  // - Chromium trackpad pinch sends wheel with ctrlKey=true; Ctrl/Cmd/Alt + wheel for mouse users.
  // - Safari / WKWebView (incl. in-app preview) sends gesturestart/gesturechange instead of wheel.
  React.useEffect(() => {
    const sc = scrollerRef.current;
    if (!sc) return;

    const onPointerMove = (e: PointerEvent) => {
      lastMousePosRef.current = { x: e.clientX, y: e.clientY };
    };

    const onWheel = (e: WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey || e.altKey)) return;
      e.preventDefault();
      const unit = e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? Math.max(200, sc.clientHeight) : 1;
      const rawDelta = e.deltaY * unit;
      const delta = Math.max(-240, Math.min(240, rawDelta));
      if (delta === 0) return;
      const factor = Math.exp(-delta * 0.0032);
      const oldZ = zoomRef.current;
      const newZ = oldZ * factor;
      if (Math.abs(newZ - oldZ) < 0.0005) return;
      zoomTo(newZ, { x: e.clientX, y: e.clientY });
    };

    let gesturePrevScale = 1;
    const onGestureStart = (ev: Event) => {
      const e = ev as Event & { scale?: number; clientX?: number; clientY?: number };
      e.preventDefault();
      gesturePrevScale = typeof e.scale === "number" && e.scale > 0 ? e.scale : 1;
    };
    const onGestureChange = (ev: Event) => {
      const e = ev as Event & { scale?: number; clientX?: number; clientY?: number };
      e.preventDefault();
      const scale = typeof e.scale === "number" && e.scale > 0 ? e.scale : gesturePrevScale;
      const ratio = scale / gesturePrevScale;
      gesturePrevScale = scale;
      if (!Number.isFinite(ratio) || Math.abs(ratio - 1) < 0.0005) return;
      const clientX = typeof e.clientX === "number" && e.clientX > 0 ? e.clientX : undefined;
      const clientY = typeof e.clientY === "number" && e.clientY > 0 ? e.clientY : undefined;
      zoomTo(zoomRef.current * ratio, clientX !== undefined && clientY !== undefined ? { x: clientX, y: clientY } : undefined);
    };
    const onGestureEnd = (ev: Event) => {
      ev.preventDefault();
      gesturePrevScale = 1;
    };

    sc.addEventListener("pointermove", onPointerMove, { passive: true });
    sc.addEventListener("wheel", onWheel, { passive: false });
    sc.addEventListener("gesturestart", onGestureStart, { passive: false });
    sc.addEventListener("gesturechange", onGestureChange, { passive: false });
    sc.addEventListener("gestureend", onGestureEnd, { passive: false });
    return () => {
      sc.removeEventListener("pointermove", onPointerMove);
      sc.removeEventListener("wheel", onWheel);
      sc.removeEventListener("gesturestart", onGestureStart);
      sc.removeEventListener("gesturechange", onGestureChange);
      sc.removeEventListener("gestureend", onGestureEnd);
    };
  }, [zoomTo]);

  // Track scroller width for fit-width page width computation.
  React.useEffect(() => {
    const sc = scrollerRef.current;
    if (!sc) return;
    const update = () => {
      const w = sc.clientWidth || 1200;
      setFitPageWidth(Math.max(260, Math.floor((w - 96) / 2)));
    };
    update();
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(update);
      ro.observe(sc);
      return () => ro.disconnect();
    }
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, []);

  // Flush position on pagehide/visibility hidden.
  React.useEffect(() => {
    const flush = () => {
      if (scrollSaveTimerRef.current) {
        clearTimeout(scrollSaveTimerRef.current);
        scrollSaveTimerRef.current = null;
      }
      if (restoredRef.current) {
        reportPosition(currentVisibleRef.current, lastRatioInPageRef.current, true);
      }
    };
    const onVis = () => {
      if (document.visibilityState === "hidden") flush();
    };
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.removeEventListener("pagehide", flush);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [reportPosition]);

  const scrollToRow = React.useCallback(
    async (
      pn: number,
      opts: { sentenceId?: string; groupId?: string; anchorTitle?: string; smooth?: boolean } = {}
    ) => {
      const clamped = Math.max(1, Math.min(Math.round(pn), pageCount));
      setCurrentVisiblePage(clamped);
      const data = await ensurePageLoaded(clamped);
      if (opts.sentenceId) {
        const item = data?.items.find((it) => it.sentence_ids.includes(opts.sentenceId!));
        if (item) {
          setSelectedGroupId(item.id);
          setSelectedPage(clamped);
        }
      } else if (opts.groupId) {
        setSelectedGroupId(opts.groupId);
        setSelectedPage(clamped);
      }

      await doubleRaf();
      const sc = scrollerRef.current;
      if (!sc) return;
      const rowEl = sc.querySelector(`[data-page-section="${clamped}"]`) as HTMLElement | null;
      if (!rowEl) return;

      // Center horizontally on the two pages.
      const rowLeftContent = rowEl.getBoundingClientRect().left - sc.getBoundingClientRect().left + sc.scrollLeft;
      const targetLeft = sc.clientWidth < rowEl.clientWidth ? Math.max(0, rowLeftContent) : Math.max(0, rowLeftContent + rowEl.clientWidth / 2 - sc.clientWidth / 2);

      let targetTop = rowEl.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop - 12;
      const sum = summaryMap.get(clamped);
      const pdfW = sum?.width || data?.page.width || 612;
      const scale = pageCssWidth / (pdfW || 612);

      if (opts.sentenceId && data) {
        const item = data.items.find((it) => it.sentence_ids.includes(opts.sentenceId!));
        const rects = item ? (data.translated_boxes?.[item.id] || []) : [];
        const sidRects = item ? item.sentence_ids.flatMap((s) => data.sentence_bboxes?.[s] || []) : [];
        const useR = rects[0] || sidRects[0];
        if (useR) {
          targetTop = rowEl.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop + 34 + useR[1] * scale - sc.clientHeight * 0.25;
        }
      } else if (opts.anchorTitle && data) {
        const clean = opts.anchorTitle.replace(/\s+/g, " ").trim().toLowerCase().slice(0, 24);
        const it = data.items.find((x) => x.source_text.replace(/\s+/g, " ").toLowerCase().includes(clean));
        const r0 = it ? data.translated_boxes?.[it.id]?.[0] : undefined;
        if (r0) {
          targetTop = rowEl.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop + 34 + r0[1] * scale - sc.clientHeight * 0.22;
        }
      }

      const useSmooth = opts.smooth !== undefined ? opts.smooth : Math.abs(clamped - currentVisibleRef.current) <= 3;
      sc.scrollTo({ top: Math.max(0, targetTop), left: targetLeft, behavior: useSmooth ? "smooth" : "auto" });
      currentVisibleRef.current = clamped;
      setCurrentVisiblePage(clamped);
      setPageInput(String(clamped));

      for (let p = Math.max(1, clamped - 1); p <= Math.min(pageCount, clamped + 1); p++) ensurePageLoaded(p);
    },
    [ensurePageLoaded, pageCount, pageCssWidth, summaryMap]
  );

  // Initial load & restore reading position (after sections are committed).
  React.useEffect(() => {
    mountedRef.current = true;
    restoredRef.current = false;
    let cancelled = false;

    (async () => {
      setInitialLoading(true);
      try {
        const d = await api.getDocument(documentId);
        if (cancelled) return;
        setDoc(d);
        const pr = await api.listPages(documentId);
        if (cancelled) return;
        setPageSummaries(pr.items || []);

        if (d.parse_status === "ready" || d.parse_status === "failed") {
          const qPage = Number(searchParams.get("page") || 0);
          const targetPage =
            qPage >= 1 && qPage <= Math.max(1, d.page_count)
              ? qPage
              : Math.max(1, d.last_page || 1);
          await Promise.all([
            ensurePageLoaded(targetPage),
            targetPage < (pr.items?.length || d.page_count) ? ensurePageLoaded(targetPage + 1) : Promise.resolve(),
            ensurePageLoaded(Math.max(1, targetPage - 1)),
          ]);
          if (cancelled || !mountedRef.current) return;
          setInitialLoading(false);
          await doubleRaf();
          if (cancelled || !mountedRef.current) return;
          const sc = scrollerRef.current;
          const row = sc?.querySelector(`[data-page-section="${targetPage}"]`) as HTMLElement | null;
          if (sc && row) {
            const sum = pr.items.find((s: PageSummary) => s.page_number === targetPage);
            const pdfW = sum?.width || 612;
            const pdfH = sum?.height || 792;
            const rowLeft = row.getBoundingClientRect().left - sc.getBoundingClientRect().left + sc.scrollLeft;
            const targetLeft = sc.clientWidth < row.clientWidth ? Math.max(0, rowLeft) : Math.max(0, rowLeft + row.clientWidth / 2 - sc.clientWidth / 2);
            const rowTop = row.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop;
            const rowApproxH = (pageCssWidth * pdfH) / (pdfW || 1) + 60;
            const offset = qPage >= 1 ? 0 : (d.scroll_ratio || 0) * Math.max(0, rowApproxH);
            sc.scrollTo({ top: Math.max(0, rowTop + offset - 12), left: targetLeft, behavior: "auto" });
            currentVisibleRef.current = targetPage;
            setCurrentVisiblePage(targetPage);
            setPageInput(String(targetPage));
          }
        } else {
          setInitialLoading(false);
        }
        restoredRef.current = true;
      } catch (err) {
        if (!cancelled) {
          setFatalError(err instanceof ApiError ? err.message : "无法打开该文献。");
          setInitialLoading(false);
          restoredRef.current = true;
        }
      }
    })();

    const heartbeat = setInterval(() => {
      if (document.visibilityState === "visible" && restoredRef.current) {
        reportPosition(currentVisibleRef.current, lastRatioInPageRef.current);
      }
    }, 20_000);

    return () => {
      cancelled = true;
      mountedRef.current = false;
      clearInterval(heartbeat);
      if (docRefreshTimerRef.current) clearTimeout(docRefreshTimerRef.current);
      reportPosition(currentVisibleRef.current, lastRatioInPageRef.current, true);
    };
  }, [documentId]);

  // Poll while PDF parsing.
  React.useEffect(() => {
    if (doc && doc.parse_status !== "ready" && doc.parse_status !== "failed") {
      const t = setInterval(async () => {
        try {
          const d = await api.getDocument(documentId);
          setDoc(d);
          if (d.parse_status === "ready" || d.parse_status === "failed") {
            const pr = await api.listPages(documentId);
            setPageSummaries(pr.items || []);
            setInitialLoading(false);
            restoredRef.current = true;
            for (let p = 1; p <= Math.min(2, d.page_count); p++) ensurePageLoaded(p);
          }
        } catch {
          // ignore
        }
      }, 1800);
      return () => clearInterval(t);
    }
  }, [doc?.parse_status, documentId, ensurePageLoaded]);

  // SSE live updates: refresh affected page JSON & translated image without disrupting scroll.
  React.useEffect(() => {
    const timers = pageRefreshTimersRef.current;
    const schedulePageRefresh = (pn: number, bumpImage: boolean, delayMs = 220, replaceExisting = false) => {
      if (timers.has(pn)) {
        if (!replaceExisting) return;
        clearTimeout(timers.get(pn)!);
        timers.delete(pn);
      }
      timers.set(
        pn,
        setTimeout(() => {
          timers.delete(pn);
          ensurePageLoaded(pn, true).then(() => {
            if (bumpImage) bumpImageVersion(pn);
          });
        }, delayMs)
      );
    };

    const unsubs = [
      subscribeEvent("page.status", (p) => {
        if (p.document_id !== documentId) return;
        setPageSummaries((prev) => prev.map((s) => (s.page_number === p.page_number ? { ...s, status: p.status } : s)));
        schedulePageRefresh(p.page_number, p.status !== "translating", 400);
      }),
      subscribeEvent("page.updated", (p) => {
        if (p.document_id !== documentId) return;
        // Throttle partial-batch re-renders (~3.2s per page) so background translation never hogs
        // image connections while reading/zooming; final page completion refreshes promptly.
        if (p.partial_batch) {
          schedulePageRefresh(p.page_number, true, 3200);
        } else {
          schedulePageRefresh(p.page_number, true, 120, true);
        }
        refreshDocQuiet();
      }),
      subscribeEvent("sentence.updated", (p) => {
        if (p.document_id !== documentId) return;
        schedulePageRefresh(p.page_number, true, 150);
      }),
      subscribeEvent("page.alignment_changed", (p) => {
        if (p.document_id !== documentId) return;
        ensurePageLoaded(p.page_number, true).then(() => bumpImageVersion(p.page_number));
      }),
      subscribeEvent("page.layout_updated", (p) => {
        if (p.document_id !== documentId) return;
        ensurePageLoaded(p.page_number, true).then(() => bumpImageVersion(p.page_number));
      }),
      subscribeEvent("page.retranslate_error", (p) => {
        if (p.document_id !== documentId) return;
        toast({ type: "error", title: "重新翻译提示", description: p.message });
        schedulePageRefresh(p.page_number, true, 100);
      }),
      subscribeEvent("document.parsed", (p) => {
        if (p.document_id !== documentId) return;
        api.getDocument(documentId).then(async (d) => {
          if (!mountedRef.current) return;
          setDoc(d);
          const pr = await api.listPages(documentId);
          setPageSummaries(pr.items || []);
          setInitialLoading(false);
          restoredRef.current = true;
          for (const pn of Array.from(pagesCacheRef.current.keys())) ensurePageLoaded(pn, true);
        });
      }),
      subscribeEvent("document.updated", (p) => {
        if (p.document_id !== documentId) return;
        if (p.document) setDoc((prev) => (prev ? { ...prev, ...p.document } : prev));
      }),
      subscribeEvent("task.paused", (p) => {
        if (p.document_id !== documentId) return;
        setDoc((prev) => (prev ? { ...prev, status: "paused" } : prev));
        if (p.pause_reason !== "user") toast({ type: "warning", title: "翻译已暂停", description: p.message, durationMs: 6500 });
        refreshDocQuiet();
      }),
      subscribeEvent("task.finished", (p) => {
        if (p.document_id !== documentId) return;
        refreshDocQuiet();
        for (let pn = 1; pn <= pageCount; pn++) {
          if (pagesCacheRef.current.has(pn)) ensurePageLoaded(pn, true);
        }
      }),
    ];
    return () => {
      unsubs.forEach((u) => u());
      timers.forEach((t) => clearTimeout(t));
      timers.clear();
    };
  }, [subscribeEvent, documentId, ensurePageLoaded, bumpImageVersion, pageCount, toast]);

  const refreshDocQuiet = React.useCallback(() => {
    if (docRefreshTimerRef.current) return;
    docRefreshTimerRef.current = setTimeout(() => {
      docRefreshTimerRef.current = null;
      api.getDocument(documentId).then((d) => {
        if (mountedRef.current) setDoc((prev) => (prev ? { ...prev, ...d } : d));
      }).catch(() => {});
    }, 1200);
  }, [documentId]);

  // Keyboard shortcuts: search + zoom.
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setSearchOpen(true);
      } else if ((e.metaKey || e.ctrlKey) && (e.key === "=" || e.key === "+")) {
        e.preventDefault();
        zoomTo(zoomRef.current * 1.15);
      } else if ((e.metaKey || e.ctrlKey) && e.key === "-") {
        e.preventDefault();
        zoomTo(zoomRef.current / 1.15);
      } else if ((e.metaKey || e.ctrlKey) && e.key === "0") {
        e.preventDefault();
        zoomTo(1.0);
      } else if (e.key === "Escape" && !editState) {
        if (searchOpen) { setSearchOpen(false); setSearchQuery(""); }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [searchOpen, editState, zoomTo]);

  // Hover linkage: find hit sentence group or figure label on page -> overlay both pages & tooltip without click.
  const findTargetOnPage = React.useCallback(
    (pn: number, side: "left" | "right", px: number, py: number) => {
      const data = pagesCacheRef.current.get(pn);
      if (!data) return null;
      const sum = summaryMap.get(pn);
      const pw = sum?.width || data.page.width || 612;
      const ph = sum?.height || data.page.height || 792;

      const flabels = data.figure_labels || [];
      // 1) Figure labels (small specific boxes take priority on both sides).
      const flBoxes: PdfBBox[] = flabels.map((fl) => ({ key: `fl:${fl.label_id}`, bbox: fl.bbox }));
      const flHit = findHitBBox(flBoxes, px, py, pw, ph);
      if (flHit) {
        const fl = flabels.find((f) => `fl:${f.label_id}` === flHit.key)!;
        return {
          kind: "flabel" as const,
          targetKey: `fl:${fl.label_id}`,
          item: null,
          flabel: fl,
          leftRects: [fl.bbox],
          rightRects: [fl.bbox],
        };
      }

      // 2) Sentence groups (including cross-page continuation segments on this page).
      const groupBoxes: PdfBBox[] = [];
      if (side === "left") {
        for (const it of data.items) {
          for (const sid of it.sentence_ids) {
            for (const r of data.sentence_bboxes?.[sid] || []) {
              groupBoxes.push({ key: it.id, bbox: r });
            }
          }
        }
        for (const c of data.continuations || []) {
          for (const r of data.sentence_bboxes?.[c.sentence_id] || []) {
            groupBoxes.push({ key: `cont:${c.sentence_id}`, bbox: r });
          }
        }
        // Do NOT fall back to translated_boxes on the left page (different layout coordinates).
      } else {
        for (const [gid, rects] of Object.entries(data.translated_boxes || {})) {
          const key = gid.startsWith("cont-") ? `cont:${gid.slice(5)}` : gid;
          for (const r of rects) groupBoxes.push({ key, bbox: r });
        }
      }
      const hit = findHitBBox(groupBoxes, px, py, pw, ph);
      if (!hit) return null;

      if (hit.key.startsWith("cont:")) {
        const csid = hit.key.slice(5);
        const cont = (data.continuations || []).find((c) => c.sentence_id === csid);
        if (!cont) return null;
        return {
          kind: "cont" as const,
          targetKey: `cont:${csid}`,
          item: null,
          flabel: null,
          cont,
          leftRects: data.sentence_bboxes?.[csid] || [],
          rightRects: data.translated_boxes?.[`cont-${csid}`] || [],
        };
      }

      const item = data.items.find((i) => i.id === hit.key);
      if (!item) return null;

      const linkedGroupIds = computeLinkedGroupIds(data.items, item.sentence_ids.length ? [item.sentence_ids[0]] : []);
      const allGids = Array.from(new Set([item.id, ...linkedGroupIds]));

      const leftRects: number[][] = [];
      const rightRects: number[][] = [];
      for (const it of data.items) {
        if (!allGids.includes(it.id)) continue;
        for (const sid of it.sentence_ids) {
          for (const r of data.sentence_bboxes?.[sid] || []) leftRects.push(r);
        }
        for (const r of data.translated_boxes?.[it.id] || []) rightRects.push(r);
      }
      if (!rightRects.length && item) {
        for (const sid of item.sentence_ids) for (const r of data.sentence_bboxes?.[sid] || []) rightRects.push(r);
      }
      return {
        kind: "group" as const,
        targetKey: `g:${item.id}`,
        item,
        flabel: null,
        leftRects,
        rightRects,
      };
    },
    [summaryMap]
  );

  const handleHoverPoint = React.useCallback(
    (pn: number, side: "left" | "right", px: number, py: number, clientX: number, clientY: number) => {
      if (settings.reading.highlight_active === false) {
        if (hover) setHover(null);
        return;
      }
      const found = findTargetOnPage(pn, side, px, py);
      if (!found) {
        setHover((prev) => (prev ? null : prev));
        return;
      }
      setHover({
        pageNumber: pn,
        targetKey: found.targetKey,
        title:
          found.kind === "group"
            ? (found.item?.source_text || "").slice(0, 160)
            : found.kind === "cont"
              ? (found.cont.segment_text || "").slice(0, 160)
              : found.flabel?.source_text || "",
        mainText:
          found.kind === "group"
            ? found.item?.translation || "（待翻译）"
            : found.kind === "cont"
              ? found.cont.translation || "（待翻译）"
              : found.flabel?.translation || found.flabel?.source_text || "",
        leftRects: found.leftRects,
        rightRects: found.rightRects,
        clientX,
        clientY,
      });
    },
    [findTargetOnPage, hover, settings.reading.highlight_active]
  );

  const handleLeavePair = React.useCallback(() => {
    setHover(null);
  }, []);

  const handleClickPoint = React.useCallback(
    (pn: number, side: "left" | "right", px: number, py: number, clientX: number, clientY: number) => {
      const found = findTargetOnPage(pn, side, px, py);
      if (!found) return;
      const data = pagesCacheRef.current.get(pn);
      if (found.kind === "cont") {
        // Continuation segment of a sentence starting on an earlier page: show full translation popup
        // without opening group editor (group lives on start_page_number).
        setSelectedGroupId(null);
        setReadView({
          source: found.cont.segment_text,
          text: found.cont.translation || "（该句尚未翻译完成）",
          x: clientX,
          y: clientY,
        });
        return;
      }
      if (!editMode) {
        if (found.kind === "flabel" && found.flabel) {
          setReadView({
            source: found.flabel.source_text,
            text: found.flabel.translation || found.flabel.source_text,
            x: clientX,
            y: clientY,
          });
          return;
        }
        const rItem = found.item;
        if (!rItem) return;
        setSelectedGroupId(rItem.id);
        setSelectedPage(pn);
        setReadView({
          source: rItem.source_text,
          text: rItem.translation || "（该句尚未翻译完成）",
          x: clientX,
          y: clientY,
        });
        return;
      }
      if (found.kind === "flabel" && found.flabel) {
        setEditState({
          pageNumber: pn,
          target: {
            kind: "flabel",
            labelId: found.flabel.label_id,
            text: found.flabel.translation || found.flabel.source_text,
            sourceText: found.flabel.source_text,
          },
          anchorX: clientX,
          anchorY: clientY,
          canMergeNext: false,
        });
        return;
      }
      const item = found.item;
      if (!item) return;
      setSelectedGroupId(item.id);
      setSelectedPage(pn);
      // canMergeNext: next item in same paragraph & kind & paragraph kind.
      const items = data?.items || [];
      const idx = items.findIndex((i) => i.id === item.id);
      const nxt = idx >= 0 ? items[idx + 1] : undefined;
      const canMergeNext = Boolean(
        nxt && item.paragraph_id && nxt.paragraph_id === item.paragraph_id && item.kind === nxt.kind && item.kind === "paragraph" && !item.is_group && !item.is_split
      );
      setEditState({
        pageNumber: pn,
        target: { kind: "group", item },
        anchorX: clientX,
        anchorY: clientY,
        canMergeNext,
      });
    },
    [findTargetOnPage, editMode]
  );

  const handleMergeNext = async (item: AlignmentItem) => {
    const pageData = pagesCacheRef.current.get(item.page_number);
    const items = pageData?.items || [];
    const idx = items.findIndex((x) => x.id === item.id);
    const next = idx >= 0 ? items[idx + 1] : undefined;
    if (!next) return;
    try {
      const res = (await api.mergeSentences(documentId, [...item.sentence_ids, ...next.sentence_ids])) as {
        merged_group_id: string;
      };
      await ensurePageLoaded(item.page_number, true);
      bumpImageVersion(item.page_number);
      toast({
        type: "success",
        title: "已合并为多对一译文块",
        actionLabel: "撤销合并",
        onAction: async () => {
          await api.resetAlignment(documentId, res.merged_group_id);
          await ensurePageLoaded(item.page_number, true);
          bumpImageVersion(item.page_number);
        },
      });
    } catch (err) {
      toast({ type: "error", title: "合并失败", description: err instanceof Error ? err.message : undefined });
    }
  };

  const handleTaskAction = async (kind: "pause" | "resume" | "retry") => {
    try {
      if (kind === "pause") await api.pauseTask(documentId);
      if (kind === "resume") await api.resumeTask(documentId);
      if (kind === "retry") await api.retryTask(documentId);
      const d = await api.getDocument(documentId);
      setDoc(d);
    } catch (err) {
      toast({ type: "error", title: "任务操作失败", description: err instanceof Error ? err.message : undefined });
    }
  };

  const commitPageInput = () => {
    const n = Number(pageInput);
    if (!Number.isFinite(n) || n < 1) {
      setPageInput(String(currentVisiblePage));
      return;
    }
    scrollToRow(n);
  };

  const toc = (doc?.toc || []) as any[];
  const completedFromSummaries = pageSummaries.length ? pageSummaries.filter((s) => s.status === "completed").length : doc?.completed_pages || 0;
  const displayCompletedPages = Math.max(doc?.completed_pages || 0, completedFromSummaries);
  const progressPercent = doc && doc.page_count > 0 ? Math.round((displayCompletedPages / doc.page_count) * 1000) / 10 : 0;
  const taskStatus = doc?.active_task?.status || "";
  const pauseReason = doc?.active_task?.pause_reason || null;
  const modelOffline =
    !modelStatus ||
    (modelStatus.provider === "llama_cpp" && !modelStatus.server_running) ||
    modelStatus.state === "stopped" ||
    modelStatus.state === "not_installed";
  const hasUnfinished = Boolean(doc && (displayCompletedPages < doc.page_count || doc.status === "translating" || doc.status === "paused"));
  const autoPaused = pauseReason && ["model_unavailable", "model_offline", "low_memory"].includes(pauseReason);

  const highlightEnabled = settings.reading.highlight_active !== false;

  // Hover switcher on '文献库': shows recent documents and folders for fast switching.
  const [libHoverOpen, setLibHoverOpen] = React.useState(false);
  const [recentDocs, setRecentDocs] = React.useState<DocumentItem[]>([]);
  const libOpenTimer = React.useRef<number | null>(null);
  const libCloseTimer = React.useRef<number | null>(null);

  const clearLibTimers = React.useCallback(() => {
    if (libOpenTimer.current !== null) { window.clearTimeout(libOpenTimer.current); libOpenTimer.current = null; }
    if (libCloseTimer.current !== null) { window.clearTimeout(libCloseTimer.current); libCloseTimer.current = null; }
  }, []);

  const closeLibHoverNow = React.useCallback(() => {
    clearLibTimers();
    setLibHoverOpen(false);
  }, [clearLibTimers]);

  React.useEffect(() => {
    return () => clearLibTimers();
  }, [clearLibTimers, documentId]);

  React.useEffect(() => {
    if (!libHoverOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLibHoverOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [libHoverOpen]);

  const handleLibHoverEnter = React.useCallback(() => {
    clearLibTimers();
    libOpenTimer.current = window.setTimeout(() => {
      setLibHoverOpen(true);
      api.listDocuments({ view: "recent", sort_by: "last_read_at", sort_order: "desc", limit: 8, offset: 0 })
        .then((res) => {
          const items = res.items || [];
          if (items.length > 0) {
            setRecentDocs(items);
          } else {
            api.listDocuments({ view: "all", sort_by: "last_read_at", sort_order: "desc", limit: 8, offset: 0 })
              .then((r2) => setRecentDocs(r2.items || []))
              .catch(() => {});
          }
        })
        .catch(() => {});
    }, 120);
  }, [clearLibTimers]);

  const handleLibHoverLeave = React.useCallback(() => {
    if (libOpenTimer.current !== null) { window.clearTimeout(libOpenTimer.current); libOpenTimer.current = null; }
    libCloseTimer.current = window.setTimeout(() => setLibHoverOpen(false), 220);
  }, []);

  const rdocSt = doc ? documentStatusInfo(doc) : { label: "未开始", tone: "neutral" as const };

  return (
    <div className="relative h-screen w-screen flex flex-col overflow-hidden bg-desk">
      {/* Top header */}
      <header className="h-14 shrink-0 border-b border-border bg-surface px-4 flex items-center justify-between gap-3 z-30">
        <div className="flex items-center gap-2 min-w-0 flex-1">
          <div className="relative" data-testid="library-hover-entry" onMouseEnter={handleLibHoverEnter} onMouseLeave={handleLibHoverLeave}>
            <Button variant="ghost" size="sm" onClick={() => { closeLibHoverNow(); navigate("/"); }} title="返回文献资料库（鼠标悬停可快速切换最近文献与文件夹）">
              <ArrowLeft className="h-4 w-4" />
              <span className="hidden sm:inline">文献库</span>
            </Button>
            {libHoverOpen && (
              <div
                data-testid="library-hover-popover"
                role="dialog"
                aria-label="最近阅读与文件夹快捷切换"
                className="absolute left-0 top-full mt-1.5 z-50 w-[340px] max-h-[72vh] overflow-y-auto rounded-[10px] border border-border-strong bg-surface p-2 shadow-modal"
              >
                <div className="flex items-center justify-between px-2 pb-2 text-xs font-medium text-muted">
                  <span>最近阅读</span>
                  <button type="button" onClick={() => { closeLibHoverNow(); navigate("/"); }} className="text-secondary hover:underline">全部文献</button>
                </div>
                <div className="space-y-0.5">
                  {recentDocs.length === 0 ? (
                    <div className="px-2 py-2 text-xs text-muted">暂无最近阅读记录</div>
                  ) : (
                    recentDocs.map((rd) => (
                      <button
                        key={rd.id}
                        type="button"
                        data-testid={`recent-doc-${rd.id}`}
                        onClick={() => {
                          closeLibHoverNow();
                          if (rd.id !== documentId) navigate(`/reader/${rd.id}`);
                        }}
                        className={`flex w-full items-center justify-between gap-2 rounded-[7px] px-2.5 py-2 text-left transition-colors hover:bg-surface-subtle ${rd.id === documentId ? "bg-surface-subtle" : ""}`}
                      >
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-xs font-medium text-ink">{rd.title}</span>
                          <span className="block truncate text-[11px] text-muted">{rd.folder_name || "未分类"}</span>
                        </span>
                        {rd.id === documentId && <span className="shrink-0 text-[10px] text-secondary">当前</span>}
                      </button>
                    ))
                  )}
                </div>
                <div className="my-2 border-t border-border" />
                <div className="px-2 pb-1 text-[11px] text-muted">文件夹（点击进入该文件夹）</div>
                <div className="space-y-0.5">
                  <button
                    type="button"
                    data-testid="hover-folder-all"
                    onClick={() => { closeLibHoverNow(); navigate("/"); }}
                    className="flex w-full items-center justify-between rounded-[7px] px-2.5 py-2 text-left text-xs text-ink hover:bg-surface-subtle"
                  >
                    <span>全部文献</span>
                    {summary && <span className="text-[11px] text-muted">{summary.all}</span>}
                  </button>
                  {(summary?.folders || []).map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      data-testid={`hover-folder-${f.id}`}
                      onClick={() => { closeLibHoverNow(); navigate(`/?view=folder&folder_id=${f.id}`); }}
                      className="flex w-full items-center justify-between rounded-[7px] px-2.5 py-2 text-left text-xs text-ink hover:bg-surface-subtle"
                    >
                      <span className="truncate">{f.name}</span>
                      {typeof f.document_count === "number" && <span className="text-[11px] text-muted">{f.document_count}</span>}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
          <div className="h-4 w-px bg-border mx-1 hidden sm:block" />
          <h1 className="text-[15.5px] font-semibold text-ink truncate max-w-[360px]" title={doc?.title || ""}>
            {doc?.title || "加载文献中…"}
          </h1>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <Menu
            widthClass="w-80"
            label="翻译任务详情与控制"
            trigger={({ toggle }) => (
              <button
                type="button"
                onClick={toggle}
                className="flex items-center gap-2.5 rounded-md px-2.5 py-1.5 hover:bg-surface-subtle transition-colors"
                aria-label="查看翻译进度与任务控制"
                title={doc ? `已翻译 ${doc.translated_sentences}/${doc.total_sentences} 句` : undefined}
              >
                {doc && isDocumentInProgress(doc) ? (
                  <>
                    <ProgressBar value={progressPercent} className="w-20 hidden sm:block" />
                    <span className="text-xs text-secondary tabular-nums">
                      {doc.parse_status === "ready" ? `${displayCompletedPages}/${doc.page_count} 页` : "解析中"}
                    </span>
                  </>
                ) : null}
                <Badge tone="neutral" testId="reader-doc-status-badge">
                  {doc && isDocumentInProgress(doc) && <Loader2 className="h-2.5 w-2.5 animate-spin text-secondary" />}
                  {rdocSt.label}
                </Badge>
                <ChevronDown className="h-3 w-3 text-muted" />
              </button>
            )}
          >
            {(close) => (
              <div className="p-3 space-y-3 text-xs">
                <div className="space-y-1.5">
                  <div className="flex justify-between font-medium text-ink">
                    <span>后台逐页翻译进度</span>
                    <span>{progressPercent}%</span>
                  </div>
                  <ProgressBar value={progressPercent} />
                  {doc && (
                    <div className="text-[11px] text-secondary">
                      句子 {doc.translated_sentences}/{doc.total_sentences} 句，失败页 {doc.failed_pages}
                    </div>
                  )}
                  {pauseReason && <div className="text-[11px] text-secondary">{pauseReasonText(pauseReason)}</div>}
                </div>
                <div className="flex flex-wrap gap-1.5 border-t border-border pt-2.5">
                  {(taskStatus === "running" || taskStatus === "queued" || doc?.status === "translating") && (
                    <Button size="xs" variant="outline" onClick={() => { close(); handleTaskAction("pause"); }}>
                      <Pause className="h-3 w-3" /> 暂停
                    </Button>
                  )}
                  {doc?.status === "paused" && (
                    <Button size="xs" variant="default" onClick={() => { close(); handleTaskAction("resume"); }}>
                      <Play className="h-3 w-3" /> 继续翻译
                    </Button>
                  )}
                  {(doc?.failed_pages || 0) > 0 && (
                    <Button size="xs" variant="outline" onClick={() => { close(); handleTaskAction("retry"); }}>
                      <RefreshCw className="h-3 w-3" /> 重试失败页
                    </Button>
                  )}
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => {
                      close();
                      api.prioritizePage(documentId, currentVisiblePage).then(() => {
                        toast({ type: "info", title: `已将第 ${currentVisiblePage} 页排到翻译队列最前` });
                      }).catch(() => {});
                    }}
                  >
                    优先翻译当前页
                  </Button>
                </div>
              </div>
            )}
          </Menu>
        </div>

        <div className="flex items-center gap-1 shrink-0 flex-1 justify-end">
          <Button variant={searchOpen ? "secondary" : "ghost"} size="sm" onClick={() => setSearchOpen((o) => !o)} title="搜索全文（⌘/Ctrl+F）">
            <Search className="h-4 w-4" />
            <span className="hidden xl:inline">搜索</span>
          </Button>
          <Button variant={tocOpen ? "secondary" : "ghost"} size="sm" onClick={() => setTocOpen((o) => !o)} title="目录与页面速览">
            <ListTree className="h-4 w-4" />
            <span className="hidden xl:inline">目录</span>
          </Button>
          <Button variant="outline" size="sm" onClick={() => setExportOpen(true)}>
            <Download className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">导出</span>
          </Button>
        </div>
      </header>

      {/* Page & zoom toolbar */}
      <div className="h-11 shrink-0 border-b border-border bg-surface px-2 sm:px-4 flex items-center justify-between gap-2 sm:gap-3 z-20 overflow-x-auto">
        <div className="text-xs text-secondary flex items-center gap-3 min-w-0 shrink-0">
          <Button
            size="sm"
            variant={editMode ? "default" : "outline"}
            aria-label={editMode ? "退出编辑模式" : "进入编辑模式"}
            data-testid="toggle-edit-mode"
            title={editMode ? "退出编辑模式后：左页可框选复制原文、可点击超链接、右页点击只读复制译文" : "进入编辑模式后：点击任意句子或图标签弹出编辑框"}
            onClick={() => {
              const next = !editMode;
              setEditMode(next);
              setEditState(null);
              setReadView(null);
              setHover(null);
            }}
            className="shrink-0 px-2 sm:px-3"
          >
            {editMode ? "退出编辑模式" : "进入编辑模式"}
          </Button>
          <span className="hidden xl:inline truncate text-muted">
            {editMode
              ? "点击弹窗编辑，悬停显示译文，⌘/Ctrl+滚轮从鼠标位置缩放"
              : "阅读模式：左页可框选复制原文，超链接可点击，右页点句复制译文"}
          </span>
        </div>

        <div className="inline-flex h-8 items-center gap-1 rounded-[7px] border border-border-strong bg-surface px-1 text-xs text-secondary shrink-0">
          <Button size="icon-sm" variant="ghost" className="w-6 px-0" title="快速定位上一页" aria-label="上一页" disabled={currentVisiblePage <= 1} onClick={() => scrollToRow(currentVisiblePage - 1)}>
            <ChevronLeft className="h-3.5 w-3.5" />
          </Button>
          <span className="hidden sm:inline px-0.5 tabular-nums">第</span>
          <input
            type="number"
            min={1}
            max={pageCount}
            value={pageInput}
            onChange={(e) => setPageInput(e.target.value)}
            onBlur={() => { if (Number(pageInput) !== currentVisiblePage) commitPageInput(); }}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); commitPageInput(); } }}
            aria-label="页码跳转输入框"
            className="h-6 w-9 rounded-[4px] border border-transparent bg-surface-subtle text-center text-xs text-ink tabular-nums focus:outline-none focus:border-accent focus:bg-surface"
          />
          <span className="tabular-nums">/ {pageCount} 页</span>
          <Button size="icon-sm" variant="ghost" className="w-6 px-0" title="快速定位下一页" aria-label="下一页" disabled={currentVisiblePage >= pageCount} onClick={() => scrollToRow(currentVisiblePage + 1)}>
            <ChevronRight className="h-3.5 w-3.5" />
          </Button>
        </div>

        <div className="inline-flex h-8 items-center justify-end gap-0.5 rounded-[7px] border border-border-strong bg-surface px-1 text-xs text-secondary shrink-0" aria-label="缩放控制">
          <Button size="icon-sm" variant="ghost" className="w-6 px-0" title="缩小页面（以鼠标当前位置为中心）" aria-label="缩小页面" disabled={zoom <= 0.42} onClick={() => zoomTo(zoomRef.current / 1.2)}>
            <Minus className="h-3.5 w-3.5" />
          </Button>
          <div className="relative inline-flex items-center h-6">
            <select
              aria-label="缩放比例"
              title="缩放比例（⌘/Ctrl/Alt + 滚轮或触控板捏合，以鼠标位置为中心）"
              value={String(Math.round(zoom * 100))}
              onChange={(e) => zoomTo(Number(e.target.value) / 100)}
              className="h-6 w-[70px] appearance-none rounded-[4px] bg-transparent pl-1.5 pr-5 text-xs text-ink tabular-nums cursor-pointer focus:outline-none focus:bg-surface-subtle"
            >
              {Array.from(new Set([50, 75, 100, 125, 150, 200, 250, 300, 400, Math.round(zoom * 100)])).sort((a, b) => a - b).map((pct) => (
                <option key={pct} value={String(pct)}>{pct}%</option>
              ))}
            </select>
            <ChevronDown className="pointer-events-none absolute right-1 h-3 w-3 text-muted" />
          </div>
          <Button size="icon-sm" variant="ghost" className="w-6 px-0" title="放大页面（以鼠标当前位置为中心）" aria-label="放大页面" disabled={zoom >= 3.9} onClick={() => zoomTo(zoomRef.current * 1.2)}>
            <Plus className="h-3.5 w-3.5" />
          </Button>
          <Button size="sm" variant="ghost" title="适应窗口宽度（⌘/Ctrl+0）" onClick={() => zoomTo(1.0)} className="hidden sm:inline-flex">
            <Maximize2 className="h-3 w-3 mr-1" /> 适应宽度
          </Button>
        </div>

        <Menu
          label="阅读显示设置"
          align="right"
          widthClass="w-56"
          trigger={({ toggle }) => (
            <Button
              size="sm"
              variant="outline"
              className="h-8 px-2.5 shrink-0"
              aria-label="阅读显示设置"
              title="界面主题与悬停联动设置"
              onClick={toggle}
            >
              <SunMoon className="h-3.5 w-3.5 sm:mr-1" />
              <span className="hidden sm:inline">显示</span>
            </Button>
          )}
        >
          {() => (
            <div className="space-y-0.5">
              <div className="px-2.5 py-1 text-[11px] font-medium text-muted">界面主题</div>
              {[
                { key: "light", label: "浅色" },
                { key: "dark", label: "深色" },
                { key: "system", label: "跟随系统" },
              ].map((t) => (
                <MenuItem
                  key={t.key}
                  icon={settings.reading.theme === t.key ? <Check /> : undefined}
                  onClick={() => { void updateSettings({ reading: { theme: t.key } as any }).catch(() => {}); }}
                >
                  {t.label}
                </MenuItem>
              ))}
              <div className="my-1 border-t border-border" />
              <MenuItem
                icon={settings.reading.highlight_active !== false ? <Check /> : undefined}
                onClick={() => {
                  void updateSettings({ reading: { highlight_active: settings.reading.highlight_active === false } } as any).catch(() => {});
                }}
              >
                悬停联动高亮与译文浮窗
              </MenuItem>
            </div>
          )}
        </Menu>
      </div>

      {!modelBannerDismissed && hasUnfinished && (autoPaused || (modelOffline && doc?.status !== "completed")) && (
        <div className="shrink-0 border-b border-border bg-surface px-4 py-2 flex flex-wrap items-center justify-between gap-2 text-xs z-10">
          <div className="flex items-center gap-2 text-ink">
            <Info className="h-3.5 w-3.5 text-secondary shrink-0" />
            <span>
              {modelStatus && !modelStatus.model_installed && modelStatus.provider === "llama_cpp"
                ? "本地模型尚未安装。原文 PDF 与已翻译页面可正常向下滚动阅读。"
                : pauseReason === "low_memory"
                ? "系统可用内存不足，翻译已自动暂停保护；恢复后会自动继续。"
                : "本地模型当前未运行，已翻译页面可正常滚动阅读。"}
            </span>
          </div>
          <div className="flex items-center gap-2">
            {modelStatus?.model_installed && modelOffline && (
              <Button size="xs" variant="default" loading={modelBusyAction === "start"} onClick={startModel}>
                启动模型
              </Button>
            )}
            {!modelStatus?.model_installed && (
              <Button size="xs" variant="default" onClick={() => setOnboardingOpen(true)}>安装模型</Button>
            )}
            <button type="button" aria-label="关闭模型提示" onClick={() => setModelBannerDismissed(true)} className="p-1 text-muted hover:text-ink">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* Continuous workspace */}
      <div className="flex-1 flex min-h-0 overflow-hidden relative">
        {tocOpen && (
          <div className="h-full bg-surface z-20 shrink-0">
            <TocSidebar
              toc={toc}
              currentPage={currentVisiblePage}
              pageSummaries={pageSummaries}
              onJump={(p, anchor) => scrollToRow(p, { anchorTitle: anchor })}
              onClose={() => setTocOpen(false)}
            />
          </div>
        )}

        <div
          ref={scrollerRef}
          data-testid="continuous-reader-scroll"
          className="flex-1 h-full overflow-auto relative bg-desk"
        >
          {initialLoading ? (
            <div className="min-h-full flex items-center justify-center text-sm text-secondary gap-2 bg-surface">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在加载原始 PDF 与版式译文…
            </div>
          ) : fatalError ? (
            <div className="min-h-full flex flex-col items-center justify-center text-center px-6 space-y-4 bg-surface">
              <div className="text-base font-semibold text-ink">无法打开此文献</div>
              <p className="text-sm text-secondary max-w-md">{fatalError}</p>
              <Button variant="default" onClick={() => navigate("/")}>返回文献库</Button>
            </div>
          ) : doc && doc.parse_status !== "ready" && doc.parse_status !== "failed" ? (
            <div className="min-h-full flex flex-col items-center justify-center text-center px-6 space-y-3 bg-surface">
              <Loader2 className="h-7 w-7 animate-spin text-accent" />
              <div className="text-sm font-medium text-ink">正在解析 PDF 页面与段落…</div>
              <p className="text-xs text-secondary">解析完成后会自动显示左右并排版式页面并开始翻译。</p>
            </div>
          ) : (
            <div className="py-5" style={{ minWidth: `${pageCssWidth * 2 + 96}px` }}>
              {Array.from({ length: pageCount }, (_, i) => i + 1).map((pn) => {
                const summary = summaryMap.get(pn);
                const pageData = pagesCacheRef.current.get(pn);
                const pdfW = summary?.width || pageData?.page.width || 612;
                const pdfH = summary?.height || pageData?.page.height || 792;

                const leftOverlays: OverlayRect[] = [];
                const rightOverlays: OverlayRect[] = [];

                const editTargetKey = editState && editState.pageNumber === pn
                  ? (editState.target.kind === "group" ? editState.target.item.id : `fl:${editState.target.labelId}`)
                  : null;
                const editHoverKey = editState && editState.pageNumber === pn
                  ? (editState.target.kind === "group" ? `g:${editState.target.item.id}` : `fl:${editState.target.labelId}`)
                  : null;
                const pushUnique = (arr: OverlayRect[], rect: number[], tone: OverlayRect["tone"], targetKey: string, prefix: string) => {
                  const sig = `${rect.map((v) => Math.round(v * 2) / 2).join(",")}`;
                  if (arr.some((x) => x.tone === tone && `${x.rect.map((v) => Math.round(v * 2) / 2).join(",")}` === sig)) return;
                  arr.push({ key: `${prefix}-${sig}`, rect, tone, targetKey });
                };

                // Persistent selected highlight (search / TOC sentence jump).
                if (selectedGroupId && selectedPage === pn && editTargetKey !== selectedGroupId) {
                  for (const r of pageData?.translated_boxes?.[selectedGroupId] || []) {
                    pushUnique(rightOverlays, r, "selected", selectedGroupId, "sel");
                  }
                  if (pageData) {
                    const selIt = pageData.items.find((i) => i.id === selectedGroupId);
                    for (const sid of selIt?.sentence_ids || []) {
                      for (const r of pageData.sentence_bboxes?.[sid] || []) {
                        pushUnique(leftOverlays, r, "selected", selectedGroupId, "selL");
                      }
                    }
                  }
                }

                // Hover linked overlays (both pages highlighted without click).
                if (hover && hover.pageNumber === pn && highlightEnabled && editHoverKey !== hover.targetKey) {
                  for (let i = 0; i < hover.leftRects.length; i++) {
                    pushUnique(leftOverlays, hover.leftRects[i], "hover", hover.targetKey, `hl-${i}`);
                  }
                  for (let i = 0; i < hover.rightRects.length; i++) {
                    pushUnique(rightOverlays, hover.rightRects[i], "hover", hover.targetKey, `hr-${i}`);
                  }
                }

                // Currently editing target highlight (light translucent fill so text stays readable).
                if (editTargetKey && editState) {
                  for (const r of pageData?.translated_boxes?.[editTargetKey] || []) {
                    pushUnique(rightOverlays, r, "editing", editTargetKey, "ed");
                  }
                  if (pageData && editState.target.kind === "group") {
                    for (const sid of editState.target.item.sentence_ids || []) {
                      for (const r of pageData.sentence_bboxes?.[sid] || []) {
                        pushUnique(leftOverlays, r, "editing", editTargetKey, "edL");
                      }
                    }
                  } else {
                    for (const r of pageData?.translated_boxes?.[editTargetKey] || []) {
                      pushUnique(leftOverlays, r, "editing", editTargetKey, "edL");
                    }
                  }
                }

                return (
                  <ReaderPagePair
                    key={pn}
                    docId={documentId}
                    pageNumber={pn}
                    pageW={pdfW}
                    pageH={pdfH}
                    pageCssWidth={pageCssWidth}
                    leftDpi={dpiForPage(pdfW)}
                    rightDpi={dpiForPage(pdfW)}
                    loadImages={Math.abs(pn - currentVisiblePage) <= 2 || pn === selectedPage}
                    editMode={editMode}
                    textSpans={pageData?.text_spans}
                    links={pageData?.links}
                    rightImageVersion={`${pageData?.page?.status || ""}-${imageVerRef.current.get(pn) || 0}`}
                    leftOverlays={leftOverlays}
                    rightOverlays={rightOverlays}
                    onHoverPoint={(side, px, py, cx, cy) => handleHoverPoint(pn, side, px, py, cx, cy)}
                    onLeavePair={handleLeavePair}
                    onClickPoint={(side, px, py, cx, cy) => handleClickPoint(pn, side, px, py, cx, cy)}
                    onInternalLink={(tp) => {
                      void scrollToRow(tp, { smooth: false });
                    }}
                  />
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Hover tooltip showing translation without click */}
      {hover && !editState && highlightEnabled && (
        <div
          data-testid="hover-translation-tooltip"
          className="fixed z-40 pointer-events-none max-w-[400px] rounded-[10px] border border-border-strong bg-surface shadow-modal px-3.5 py-2.5"
          style={{
            left: `${Math.max(8, Math.min((typeof window !== "undefined" ? window.innerWidth : 1440) - 430, hover.clientX + 14))}px`,
            top: `${Math.max(8, Math.min((typeof window !== "undefined" ? window.innerHeight : 900) - 150, hover.clientY + 16))}px`,
          }}
        >
          <div className="text-[11px] text-muted line-clamp-1 leading-snug" title={hover.title}>{hover.title}</div>
          <div className="mt-1.5 pt-1.5 border-t border-border text-[13px] text-ink font-medium leading-relaxed">{hover.mainText}</div>
        </div>
      )}

      {editMode && editState && (
        <PageEditPopover
          key={editState.target.kind === "group" ? `g:${editState.target.item.id}` : `fl:${editState.target.labelId}`}
          docId={documentId}
          target={editState.target}
          anchorX={editState.anchorX}
          anchorY={editState.anchorY}
          canMergeNext={editState.canMergeNext}
          onClose={() => setEditState(null)}
          onChanged={(pn) => {
            ensurePageLoaded(pn, true).then(() => bumpImageVersion(pn));
          }}
          onOpenHistory={(it) => setHistoryItem(it)}
          onOpenSplit={(it) => setSplitItem(it)}
          onMergeNext={handleMergeNext}
        />
      )}

      {readView && (
        <div
          data-testid="read-view-popover"
          tabIndex={-1}
          ref={(el) => {
            if (el && document.activeElement !== el) el.focus({ preventScroll: true });
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              setReadView(null);
            }
          }}
          className="fixed z-50 w-[420px] max-w-[92vw] rounded-[10px] border border-border-strong bg-surface shadow-modal p-3.5 space-y-2.5 outline-none"
          style={{
            left: `${Math.max(12, Math.min((typeof window !== "undefined" ? window.innerWidth : 1440) - 432, Math.round(readView.x - 210)))}px`,
            top: `${Math.max(12, Math.min((typeof window !== "undefined" ? window.innerHeight : 900) - 250, Math.round(readView.y + 14)))}px`,
          }}
          onClick={(e) => e.stopPropagation()}
          onMouseDown={(e) => e.stopPropagation()}
        >
          <div className="flex items-center justify-between text-[11px] text-secondary">
            <span>只读查看（当前为阅读模式，不会修改译文）</span>
            <button type="button" onClick={() => setReadView(null)} className="px-1.5 py-0.5 rounded hover:bg-surface-subtle text-ink">关闭</button>
          </div>
          <div className="text-[11px] text-secondary max-h-16 overflow-y-auto leading-relaxed border-b border-border pb-1.5">{readView.source}</div>
          <div className="text-sm text-ink leading-relaxed max-h-32 overflow-y-auto select-text whitespace-pre-wrap">{readView.text}</div>
          <div className="flex justify-end gap-2 pt-1">
            <Button size="xs" variant="outline" onClick={() => setReadView(null)}>关闭 (Esc)</Button>
            <Button
              size="xs"
              variant="default"
              data-testid="copy-read-translation"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(readView.text);
                } catch {
                  const ta = document.createElement("textarea");
                  ta.value = readView.text;
                  document.body.appendChild(ta);
                  ta.select();
                  try {
                    document.execCommand("copy");
                  } finally {
                    document.body.removeChild(ta);
                  }
                }
                toast({ type: "success", title: "译文已复制到剪贴板" });
              }}
            >
              复制译文
            </Button>
          </div>
        </div>
      )}

      {searchOpen && (
        <SearchPanel
          docId={documentId}
          onClose={() => { setSearchOpen(false); setSearchQuery(""); }}
          onJump={(p, sid) => scrollToRow(p, { sentenceId: sid, smooth: false })}
          onQueryChange={setSearchQuery}
        />
      )}

      <HistoryModal
        docId={documentId}
        item={historyItem}
        onClose={() => setHistoryItem(null)}
        onChanged={async () => {
          if (historyItem) {
            await ensurePageLoaded(historyItem.page_number, true);
            bumpImageVersion(historyItem.page_number);
          }
        }}
      />
      <SplitDialog
        docId={documentId}
        item={splitItem}
        onClose={() => setSplitItem(null)}
        onDone={async () => {
          if (splitItem) {
            await ensurePageLoaded(splitItem.page_number, true);
            bumpImageVersion(splitItem.page_number);
          }
        }}
      />
      <ExportDialog
        open={exportOpen}
        onClose={() => setExportOpen(false)}
        docId={documentId}
        pageCount={pageCount}
        currentPage={currentVisiblePage}
      />
    </div>
  );
}
