import * as React from "react";

export function SectionBlock({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <section className="w-full">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-[15.5px] font-semibold text-ink tracking-tight leading-snug">{title}</h3>
          {description && <p className="mt-1 text-xs text-muted leading-relaxed">{description}</p>}
        </div>
        {actions && <div className="ml-auto flex items-center gap-2 shrink-0">{actions}</div>}
      </div>
      <div className="mt-4 border-t border-border" />
      {children && <div className="pt-1">{children}</div>}
    </section>
  );
}

export function AdvancedBox({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <details className="pt-2">
      <summary className="cursor-pointer text-[15.5px] font-semibold text-ink select-none hover:text-accent">{label}</summary>
      <div className="mt-4 pt-2 border-t border-border">{children}</div>
    </details>
  );
}

export function SegmentedOptions<T extends string | number>({
  value,
  options,
  onChange,
  ariaLabel,
  disabled = false,
}: {
  value: T;
  options: Array<{ value: T; label: string }>;
  onChange: (v: T) => void;
  ariaLabel: string;
  disabled?: boolean;
}) {
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className="inline-flex flex-wrap items-center rounded-[10px] bg-surface-subtle p-1 gap-1"
    >
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={String(opt.value)}
            type="button"
            role="radio"
            aria-checked={active}
            disabled={disabled}
            onClick={() => onChange(opt.value)}
            className={`h-8 px-3 rounded-[7px] text-xs transition-colors disabled:opacity-50 ${
              active ? "bg-surface text-ink font-semibold shadow-sm" : "text-secondary hover:text-ink font-medium"
            }`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
