import * as React from "react";
import { SmoothPageImage } from "./SmoothPageImage";
import type { PdfLinkBox, PdfTextSpan } from "../../types";

export interface OverlayRect {
  key: string;
  rect: number[]; // [x0,y0,x1,y1] in PDF points
  tone: "hover" | "linked" | "selected" | "editing";
  targetKey: string;
}

// Note: never use stroke-dasharray on overlay rects — Skia dashed-stroke rasterization over an
// <img> layer under non-uniform SVG scaling produces thick black band artifacts in Chrome.
const TONE_STYLE: Record<
  OverlayRect["tone"],
  { fill: string; fillOpacity: number; stroke: string; strokeOpacity: number }
> = {
  // One proof blue-ink family across hover, linked, selected and editing (never amber/red).
  hover: { fill: "#2563eb", fillOpacity: 0.12, stroke: "#2563eb", strokeOpacity: 0.85 },
  linked: { fill: "#2563eb", fillOpacity: 0.07, stroke: "#2563eb", strokeOpacity: 0.5 },
  selected: { fill: "#2563eb", fillOpacity: 0.1, stroke: "#2563eb", strokeOpacity: 0.95 },
  editing: { fill: "#2563eb", fillOpacity: 0.08, stroke: "#1d4ed8", strokeOpacity: 1 },
};

function OverlaySvg({ rects, pageW, pageH }: { rects: OverlayRect[]; pageW: number; pageH: number }) {
  return (
    <svg
      className="absolute inset-0 w-full h-full pointer-events-none"
      viewBox={`0 0 ${pageW || 612} ${pageH || 792}`}
      preserveAspectRatio="none"
    >
      {rects.map((o, idx) => {
        const [x0, y0, x1, y1] = o.rect;
        const st = TONE_STYLE[o.tone];
        const padX = 2.0;
        const padY = 1.4;
        return (
          <rect
            key={`${o.key}-${idx}-${x0.toFixed(1)}-${y0.toFixed(1)}`}
            x={x0 - padX}
            y={y0 - padY}
            width={Math.max(0.5, x1 - x0) + padX * 2}
            height={Math.max(0.5, y1 - y0) + padY * 2}
            rx={1}
            vectorEffect="non-scaling-stroke"
            className="transition-opacity duration-75"
            style={{
              fill: st.fill,
              fillOpacity: st.fillOpacity,
              stroke: st.stroke,
              strokeOpacity: st.strokeOpacity,
            }}
            strokeWidth={o.tone === "editing" ? 1.4 : o.tone === "selected" ? 1.3 : 1.0}
            data-overlay-tone={o.tone}
            data-overlay-key={o.targetKey}
          />
        );
      })}
    </svg>
  );
}

export function ReaderPagePair({
  docId,
  pageNumber,
  pageW,
  pageH,
  pageCssWidth,
  leftDpi,
  rightDpi,
  rightImageVersion,
  loadImages,
  editMode,
  textSpans,
  links,
  leftOverlays,
  rightOverlays,
  onHoverPoint,
  onLeavePair,
  onClickPoint,
  onInternalLink,
}: {
  docId: string;
  pageNumber: number;
  pageW: number;
  pageH: number;
  pageCssWidth: number;
  leftDpi: number;
  rightDpi: number;
  loadImages: boolean;
  editMode: boolean;
  textSpans?: PdfTextSpan[];
  links?: PdfLinkBox[];
  rightImageVersion: string | number;
  leftOverlays: OverlayRect[];
  rightOverlays: OverlayRect[];
  onHoverPoint: (side: "left" | "right", px: number, py: number, clientX: number, clientY: number) => void;
  onLeavePair: () => void;
  onClickPoint: (side: "left" | "right", px: number, py: number, clientX: number, clientY: number, targetRectOnScreen: DOMRect | null) => void;
  onInternalLink?: (targetPage: number) => void;
}) {
  const leftRef = React.useRef<HTMLDivElement>(null);
  const rightRef = React.useRef<HTMLDivElement>(null);
  const rafRef = React.useRef<number | null>(null);
  const lastMoveRef = React.useRef<{ side: "left" | "right"; clientX: number; clientY: number } | null>(null);

  const toPdfCoords = (ref: React.RefObject<HTMLDivElement | null>, clientX: number, clientY: number): [number, number] | null => {
    const el = ref.current;
    if (!el) return null;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return null;
    return [((clientX - r.left) / r.width) * pageW, ((clientY - r.top) / r.height) * pageH];
  };

  const handleMove = (side: "left" | "right", e: React.MouseEvent) => {
    if (e.buttons !== 0) return; // never interrupt text selection drag
    lastMoveRef.current = { side, clientX: e.clientX, clientY: e.clientY };
    if (rafRef.current !== null) return;
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = null;
      const m = lastMoveRef.current;
      if (!m) return;
      const pt = toPdfCoords(m.side === "left" ? leftRef : rightRef, m.clientX, m.clientY);
      if (pt) onHoverPoint(m.side, pt[0], pt[1], m.clientX, m.clientY);
    });
  };

  React.useEffect(() => {
    return () => {
      if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current);
    };
  }, []);

  const handleClick = (side: "left" | "right", e: React.MouseEvent) => {
    if (!editMode) {
      // If user just finished selecting text to copy, don't pop a bubble over their selection.
      const sel = window.getSelection ? window.getSelection() : null;
      if (sel && sel.toString().trim().length > 0) return;
    }
    const ref = side === "left" ? leftRef : rightRef;
    const pt = toPdfCoords(ref, e.clientX, e.clientY);
    if (!pt) return;
    const box = ref.current?.getBoundingClientRect() || null;
    onClickPoint(side, pt[0], pt[1], e.clientX, e.clientY, box);
  };

  const leftUrl = `/api/documents/${encodeURIComponent(docId)}/pages/${pageNumber}/image?dpi=${leftDpi}`;
  const rightUrl = `/api/documents/${encodeURIComponent(docId)}/translated-pages/${pageNumber}/image?dpi=${rightDpi}&v=${encodeURIComponent(String(rightImageVersion))}`;

  const renderLinks = (side: "left" | "right") =>
    links && links.length > 0 ? (
      <div className="absolute inset-0 pointer-events-none">
        {links.map((l, i) => {
          const [x0, y0, x1, y1] = l.bbox;
          const pw = pageW || 612;
          const ph = pageH || 792;
          return (
            <a
              key={`${side}-${i}-${x0.toFixed(1)}-${y0.toFixed(1)}`}
              data-testid={editMode ? undefined : `${side === "left" ? "pdf" : "trans"}-page-${pageNumber}-link-${i}`}
              href={l.uri || "#"}
              target={l.uri && !editMode ? "_blank" : undefined}
              rel={l.uri ? "noopener noreferrer" : undefined}
              title={l.uri || (l.target_page ? `跳转到第 ${l.target_page} 页` : "链接")}
              draggable={false}
              className={`absolute rounded-[1px] transition-colors ${
                editMode
                  ? "pointer-events-none"
                  : "pointer-events-auto hover:bg-blue-500/15 hover:ring-1 hover:ring-blue-400/70 cursor-pointer"
              }`}
              style={{
                left: `${(x0 / pw) * 100}%`,
                top: `${(y0 / ph) * 100}%`,
                width: `${((x1 - x0) / pw) * 100}%`,
                height: `${((y1 - y0) / ph) * 100}%`,
              }}
              onClick={(e) => {
                if (editMode) {
                  e.preventDefault();
                  return;
                }
                e.stopPropagation();
                if (l.target_page) {
                  e.preventDefault();
                  onInternalLink?.(l.target_page);
                }
              }}
            />
          );
        })}
      </div>
    ) : null;

  return (
    <section
      data-page-section={pageNumber}
      className="mx-auto mb-8 group"
      style={{ width: `${pageCssWidth * 2 + 24}px` }}
    >
      <div
        className="grid items-center text-xs text-muted mb-2"
        style={{ gridTemplateColumns: `${pageCssWidth}px ${pageCssWidth}px`, columnGap: "24px" }}
      >
        <div className="flex items-center gap-2 min-w-0 px-0.5">
          <span className="font-semibold text-ink tabular-nums">第 {pageNumber} 页</span>
          <span className="truncate">原页 PDF{!editMode ? "（可框选复制）" : ""}</span>
        </div>
        <div className="truncate text-left px-0.5">
          {editMode ? "译文版式页（点击任意译文编辑）" : "译文版式页（点击句子复制译文）"}
        </div>
      </div>
      <div className="flex flex-row items-start gap-6">
        <div
          ref={leftRef}
          data-testid={`pdf-page-${pageNumber}`}
          onMouseMove={(e) => handleMove("left", e)}
          onMouseLeave={onLeavePair}
          onClick={(e) => handleClick("left", e)}
          className={`relative paper-sheet rounded-[3px] overflow-hidden ${editMode ? "cursor-pointer" : "cursor-text"}`}
          style={{ width: `${pageCssWidth}px`, aspectRatio: `${pageW} / ${pageH}` }}
        >
          {loadImages ? (
            <SmoothPageImage
              url={leftUrl}
              alt={`原始 PDF 第 ${pageNumber} 页`}
              testId={`pdf-page-image-${pageNumber}`}
              aspectWidth={pageW}
              aspectHeight={pageH}
            />
          ) : (
            <div className="w-full h-full bg-[#fbfbfa]" style={{ aspectRatio: `${pageW} / ${pageH}` }} data-testid={`pdf-placeholder-${pageNumber}`} />
          )}
          <OverlaySvg rects={leftOverlays} pageW={pageW} pageH={pageH} />
          {!editMode && textSpans && textSpans.length > 0 && (
            <div
              data-testid={`pdf-text-layer-${pageNumber}`}
              className="pdf-selectable-layer absolute inset-0 select-text overflow-hidden"
            >
              <div
                className="relative origin-top-left"
                style={{
                  width: `${pageW}px`,
                  height: `${pageH}px`,
                  transform: `scale(${pageCssWidth / Math.max(1, pageW)})`,
                  transformOrigin: "0 0",
                }}
              >
                {textSpans.map((sp, i) => (
                  <span
                    key={i}
                    style={{
                      position: "absolute",
                      left: `${sp.bbox[0]}px`,
                      top: `${(sp.baseline || sp.bbox[3]) - sp.size}px`,
                      fontSize: `${sp.size}px`,
                      lineHeight: 1,
                      whiteSpace: "pre",
                    }}
                  >
                    {sp.text}
                  </span>
                ))}
              </div>
            </div>
          )}
          {renderLinks("left")}
        </div>
        <div
          ref={rightRef}
          data-testid={`trans-page-${pageNumber}`}
          onMouseMove={(e) => handleMove("right", e)}
          onMouseLeave={onLeavePair}
          onClick={(e) => handleClick("right", e)}
          className="relative paper-sheet rounded-[3px] overflow-hidden cursor-pointer"
          style={{ width: `${pageCssWidth}px`, aspectRatio: `${pageW} / ${pageH}` }}
        >
          {loadImages ? (
            <SmoothPageImage
              url={rightUrl}
              alt={`版式译文第 ${pageNumber} 页`}
              testId={`trans-page-image-${pageNumber}`}
              aspectWidth={pageW}
              aspectHeight={pageH}
            />
          ) : (
            <div className="w-full h-full bg-[#fbfbfa]" style={{ aspectRatio: `${pageW} / ${pageH}` }} data-testid={`trans-placeholder-${pageNumber}`} />
          )}
          <OverlaySvg rects={rightOverlays} pageW={pageW} pageH={pageH} />
          {renderLinks("right")}
        </div>
      </div>
    </section>
  );
}
