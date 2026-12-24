import * as React from "react";

/**
 * Page image with preloaded swap: when url changes (zoom DPI switch, translation refresh),
 * keep displaying the previous image until the new one finishes loading (no white flash).
 * On load failure after bounded retries, shows an explicit retry card instead of a blank box.
 */
export function SmoothPageImage({
  url,
  alt,
  testId,
  aspectWidth,
  aspectHeight,
}: {
  url: string;
  alt: string;
  testId?: string;
  aspectWidth: number;
  aspectHeight: number;
}) {
  const [displayUrl, setDisplayUrl] = React.useState(url);
  const [failed, setFailed] = React.useState(false);
  const [reloadTick, setReloadTick] = React.useState(0);
  const loadedUrlRef = React.useRef<string>("");

  React.useEffect(() => {
    if (loadedUrlRef.current === url) return;
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let attempt = 0;
    const loadOnce = () => {
      if (cancelled) return;
      const pre = new Image();
      pre.decoding = "async";
      pre.onload = () => {
        if (!cancelled) {
          loadedUrlRef.current = url;
          setDisplayUrl(url);
          setFailed(false);
        }
      };
      pre.onerror = () => {
        if (cancelled) return;
        attempt += 1;
        if (attempt <= 3) {
          retryTimer = setTimeout(loadOnce, 600 * attempt);
        } else {
          setFailed(true);
        }
      };
      pre.src = url;
    };
    loadOnce();
    return () => {
      cancelled = true;
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [url, reloadTick]);

  return (
    <div
      className="relative w-full h-full bg-white overflow-hidden"
      style={{ aspectRatio: `${aspectWidth || 612} / ${aspectHeight || 792}` }}
      data-target-src={url}
    >
      {displayUrl && !failed ? (
        <img
          src={displayUrl}
          alt={alt}
          data-testid={testId}
          draggable={false}
          decoding="async"
          onError={() => {
            if (loadedUrlRef.current !== displayUrl) setFailed(true);
          }}
          className="block w-full h-full object-contain select-none"
        />
      ) : (
        <div className="w-full h-full flex flex-col items-center justify-center gap-2.5 text-xs text-muted bg-[#f7f7f5] px-4 text-center">
          <span>{failed ? "本页图像暂未加载成功，可点击下方按钮重新加载。" : "页面渲染加载中…"}</span>
          {failed && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                loadedUrlRef.current = "";
                setFailed(false);
                setReloadTick((t) => t + 1);
              }}
              className="px-3 py-1.5 rounded border border-border bg-white text-ink hover:bg-surface-subtle shadow-sm"
            >
              重新加载本页
            </button>
          )}
        </div>
      )}
    </div>
  );
}
