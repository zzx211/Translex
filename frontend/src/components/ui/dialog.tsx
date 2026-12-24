import * as React from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { cn } from "../../lib/utils";

export const Dialog = DialogPrimitive.Root;
export const DialogTrigger = DialogPrimitive.Trigger;

export function DialogContent({
  children,
  className,
  onClose,
  hideClose = false,
  wide = false,
  onPointerDownOutside,
  onEscapeKeyDown,
}: {
  children: React.ReactNode;
  className?: string;
  onClose?: () => void;
  hideClose?: boolean;
  wide?: boolean;
  onPointerDownOutside?: (e: Event) => void;
  onEscapeKeyDown?: (e: KeyboardEvent) => void;
}) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay
        className="fixed inset-0 z-50 backdrop-blur-[2px]"
        style={{ backgroundColor: "var(--backdrop)" }}
      />
      <DialogPrimitive.Content
        onPointerDownOutside={onPointerDownOutside}
        onEscapeKeyDown={onEscapeKeyDown}
        className={cn(
          "fixed left-1/2 top-1/2 z-50 flex max-h-[88vh] w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-[12px] border border-border-strong bg-surface shadow-modal focus:outline-none",
          wide ? "max-w-3xl" : "max-w-lg",
          className
        )}
      >
        {!hideClose && onClose && (
          <button
            type="button"
            aria-label="关闭对话框"
            onClick={onClose}
            className="absolute right-4 top-4 z-10 rounded-[6px] p-1.5 text-muted transition-colors hover:bg-surface-subtle hover:text-ink focus-visible:outline-none focus-visible:shadow-focus"
          >
            <X className="h-4 w-4" />
          </button>
        )}
        {children}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}

export function DialogHeader({
  title,
  description,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
}) {
  return (
    <div className="border-b border-border px-6 pt-5 pb-4 pr-12">
      <DialogPrimitive.Title className="text-[20px] font-semibold text-ink leading-snug tracking-tight">
        {title}
      </DialogPrimitive.Title>
      {description && (
        <DialogPrimitive.Description className="mt-1.5 text-xs text-secondary leading-relaxed">
          {description}
        </DialogPrimitive.Description>
      )}
    </div>
  );
}

export function DialogBody({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("flex-1 overflow-y-auto px-6 py-5", className)}>{children}</div>;
}

export function DialogFooter({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("flex items-center justify-end gap-2.5 border-t border-border bg-surface-subtle/60 px-6 py-3.5", className)}>
      {children}
    </div>
  );
}
