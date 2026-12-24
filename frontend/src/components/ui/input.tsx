import * as React from "react";
import { cn } from "../../lib/utils";

export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <input
      ref={ref}
      className={cn(
        "flex h-9 w-full rounded-[7px] border border-border-strong bg-surface px-3 text-[13px] text-ink placeholder:text-muted transition-colors duration-150 hover:border-accent-border focus:outline-none focus:border-accent focus:shadow-focus disabled:opacity-50",
        className
      )}
      {...props}
    />
  )
);
Input.displayName = "Input";

export const Textarea = React.forwardRef<HTMLTextAreaElement, React.TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...props }, ref) => (
    <textarea
      ref={ref}
      className={cn(
        "flex min-h-[76px] w-full rounded-[7px] border border-border-strong bg-surface px-3 py-2 text-[13px] leading-relaxed text-ink placeholder:text-muted transition-colors duration-150 hover:border-accent-border focus:outline-none focus:border-accent focus:shadow-focus disabled:opacity-50",
        className
      )}
      {...props}
    />
  )
);
Textarea.displayName = "Textarea";

export const Select = React.forwardRef<HTMLSelectElement, React.SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, children, ...props }, ref) => (
    <select
      ref={ref}
      className={cn(
        "flex h-9 rounded-[9px] border border-border bg-surface px-3 pr-8 text-[13px] text-ink transition-colors duration-150 hover:border-border-strong focus:outline-none focus:border-accent focus:shadow-focus disabled:opacity-50",
        className
      )}
      {...props}
    >
      {children}
    </select>
  )
);
Select.displayName = "Select";

export function FieldLabel({ children, hint }: { children: React.ReactNode; hint?: string }) {
  return (
    <div className="mb-2">
      <div className="text-[13px] font-medium text-ink leading-snug">{children}</div>
      {hint && <p className="mt-1 text-xs text-muted leading-relaxed">{hint}</p>}
    </div>
  );
}
