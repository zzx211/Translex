import * as React from "react";
import * as RadixSwitch from "@radix-ui/react-switch";
import { cn } from "../../lib/utils";

export type BadgeTone = "neutral" | "accent" | "success" | "warning" | "danger" | "outline";

// User rule: status badges never use jarring red/amber/green fills.
const toneClasses: Record<BadgeTone, string> = {
  neutral: "bg-surface-subtle text-secondary border-border",
  accent: "bg-accent-soft text-accent border-accent-border",
  success: "bg-surface-subtle text-ink border-border",
  warning: "bg-surface-subtle text-ink border-border-strong",
  danger: "bg-surface-subtle text-secondary border-border",
  outline: "bg-transparent text-secondary border-border-strong",
};

export function Badge({
  tone = "neutral",
  className,
  children,
  title,
  testId,
}: {
  tone?: BadgeTone;
  className?: string;
  children: React.ReactNode;
  title?: string;
  testId?: string;
}) {
  return (
    <span
      data-testid={testId}
      title={title}
      className={cn(
        "inline-flex items-center gap-1 rounded-[5px] border px-2 py-0.5 text-[11px] font-medium leading-4 whitespace-nowrap",
        toneClasses[tone],
        className
      )}
    >
      {children}
    </span>
  );
}

export function ProgressBar({
  value,
  className,
  indeterminate = false,
  tone = "accent",
}: {
  value: number;
  className?: string;
  indeterminate?: boolean;
  tone?: "accent" | "danger" | "warning";
}) {
  const clamped = Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
  return (
    <div
      role="progressbar"
      aria-valuenow={Math.round(clamped)}
      aria-valuemin={0}
      aria-valuemax={100}
      className={cn("h-1 w-full overflow-hidden rounded-full bg-border", className)}
    >
      <div
        className={cn(
          "h-full rounded-full transition-[width] duration-200 ease-out",
          indeterminate && "animate-pulse-soft w-1/3",
          tone === "accent" && "bg-accent",
          (tone === "danger" || tone === "warning") && "bg-muted"
        )}
        style={indeterminate ? undefined : { width: `${clamped}%` }}
      />
    </div>
  );
}

export function Switch({
  checked,
  onCheckedChange,
  label,
  description,
  disabled,
  id,
}: {
  checked: boolean;
  onCheckedChange: (v: boolean) => void;
  label: string;
  description?: string;
  disabled?: boolean;
  id?: string;
}) {
  return (
    <div className="flex items-center justify-between gap-6 py-4">
      <div className="min-w-0">
        <label htmlFor={id} className="text-[13.5px] font-medium text-ink cursor-pointer">
          {label}
        </label>
        {description && <p className="mt-1 text-xs text-muted leading-relaxed max-w-[64ch]">{description}</p>}
      </div>
      <RadixSwitch.Root
        id={id}
        checked={checked}
        onCheckedChange={onCheckedChange}
        disabled={disabled}
        aria-label={label}
        className="relative mt-0.5 h-5 w-9 shrink-0 rounded-full border border-border-strong bg-surface-hover transition-colors data-[state=checked]:bg-primary data-[state=checked]:border-primary focus:outline-none focus-visible:shadow-focus disabled:opacity-50"
      >
        <RadixSwitch.Thumb className="block h-3.5 w-3.5 translate-x-[2px] rounded-full bg-ink transition-transform data-[state=checked]:translate-x-[17px] data-[state=checked]:bg-on-primary" />
      </RadixSwitch.Root>
    </div>
  );
}

export function Tabs({
  tabs,
  value,
  onChange,
  className,
}: {
  tabs: Array<{ value: string; label: string; count?: number }>;
  value: string;
  onChange: (v: string) => void;
  className?: string;
}) {
  return (
    <div role="tablist" className={cn("flex items-center gap-6 min-w-0 overflow-x-auto border-b border-border", className)}>
      {tabs.map((t) => {
        const active = t.value === value;
        return (
          <button
            key={t.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(t.value)}
            className={cn(
              "relative min-h-[44px] shrink-0 border-b-2 -mb-px px-0.5 py-2.5 text-[13.5px] font-medium transition-colors focus-visible:outline-none focus-visible:shadow-focus",
              active
                ? "border-accent text-ink font-semibold"
                : "border-transparent text-secondary hover:text-ink hover:border-border-strong"
            )}
          >
            {t.label}
            {typeof t.count === "number" && (
              <span className="ml-1.5 text-xs font-normal text-muted">{t.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  actions,
}: {
  icon?: React.ReactNode;
  title: string;
  description?: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center text-center py-20 px-6">
      {icon && (
        <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-[10px] bg-surface-subtle text-secondary">
          {icon}
        </div>
      )}
      <h3 className="text-xl font-semibold text-ink tracking-tight">{title}</h3>
      {description && <p className="mt-2 max-w-md text-sm text-secondary leading-relaxed">{description}</p>}
      {actions && <div className="mt-6 flex flex-wrap items-center justify-center gap-2.5">{actions}</div>}
    </div>
  );
}

// Simple, accessible dropdown menu (keyboard Escape & outside click supported).
export function Menu({
  trigger,
  children,
  align = "right",
  widthClass = "w-48",
  label = "更多操作",
}: {
  trigger: (props: { open: boolean; toggle: () => void }) => React.ReactNode;
  children: (close: () => void) => React.ReactNode;
  align?: "left" | "right";
  widthClass?: string;
  label?: string;
}) {
  const [open, setOpen] = React.useState(false);
  const rootRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  const close = React.useCallback(() => setOpen(false), []);
  return (
    <div ref={rootRef} className="relative inline-block" onClick={(e) => e.stopPropagation()}>
      {trigger({ open, toggle: () => setOpen((v) => !v) })}
      {open && (
        <div
          role="menu"
          aria-label={label}
          className={cn(
            "absolute z-50 mt-1.5 text-left rounded-[10px] border border-border-strong bg-surface p-1.5 shadow-soft",
            widthClass,
            align === "right" ? "right-0" : "left-0"
          )}
        >
          {children(close)}
        </div>
      )}
    </div>
  );
}

export function MenuItem({
  children,
  onClick,
  danger = false,
  disabled = false,
  icon,
}: {
  children: React.ReactNode;
  onClick?: () => void;
  danger?: boolean;
  disabled?: boolean;
  icon?: React.ReactNode;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "flex w-full items-center gap-2 rounded-[6px] px-2.5 py-2 text-left text-[13px] font-normal transition-colors focus:outline-none focus:bg-surface-subtle disabled:opacity-40",
        danger ? "text-secondary hover:bg-surface-subtle hover:text-ink" : "text-ink hover:bg-surface-subtle"
      )}
    >
      {icon && <span className="text-muted [&_svg]:h-3.5 [&_svg]:w-3.5">{icon}</span>}
      {children}
    </button>
  );
}
