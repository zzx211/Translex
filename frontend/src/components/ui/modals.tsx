import * as React from "react";
import { Button } from "./button";
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader } from "./dialog";
import { Input } from "./input";

export interface ConfirmOptions {
  title: string;
  description?: React.ReactNode;
  confirmText?: string;
  cancelText?: string;
  danger?: boolean;
  requireCheckbox?: string; // Optional checkbox label that must be checked before confirm enables.
}

interface ConfirmContextValue {
  confirm: (opts: ConfirmOptions) => Promise<boolean>;
}

const ConfirmContext = React.createContext<ConfirmContextValue | null>(null);

export function useConfirm(): (opts: ConfirmOptions) => Promise<boolean> {
  const ctx = React.useContext(ConfirmContext);
  if (!ctx) throw new Error("useConfirm must be used inside ConfirmProvider");
  return ctx.confirm;
}

interface PromptOptions {
  title: string;
  description?: string;
  defaultValue?: string;
  placeholder?: string;
  confirmText?: string;
  maxLength?: number;
}

interface PromptContextValue {
  prompt: (opts: PromptOptions) => Promise<string | null>;
}

const PromptContext = React.createContext<PromptContextValue | null>(null);

export function usePrompt(): (opts: PromptOptions) => Promise<string | null> {
  const ctx = React.useContext(PromptContext);
  if (!ctx) throw new Error("usePrompt must be used inside PromptProvider");
  return ctx.prompt;
}

export function ModalProviders({ children }: { children: React.ReactNode }) {
  const [confirmState, setConfirmState] = React.useState<
    (ConfirmOptions & { resolve: (v: boolean) => void }) | null
  >(null);
  const [checked, setChecked] = React.useState(false);

  const [promptState, setPromptState] = React.useState<
    (PromptOptions & { resolve: (v: string | null) => void }) | null
  >(null);
  const [promptValue, setPromptValue] = React.useState("");
  const [promptError, setPromptError] = React.useState<string | null>(null);

  const confirm = React.useCallback((opts: ConfirmOptions) => {
    setChecked(false);
    return new Promise<boolean>((resolve) => {
      setConfirmState({ ...opts, resolve });
    });
  }, []);

  const prompt = React.useCallback((opts: PromptOptions) => {
    setPromptValue(opts.defaultValue ?? "");
    setPromptError(null);
    return new Promise<string | null>((resolve) => {
      setPromptState({ ...opts, resolve });
    });
  }, []);

  const closeConfirm = (result: boolean) => {
    confirmState?.resolve(result);
    setConfirmState(null);
  };

  const closePrompt = (result: string | null) => {
    promptState?.resolve(result);
    setPromptState(null);
  };

  const submitPrompt = () => {
    if (!promptState) return;
    const trimmed = promptValue.trim();
    if (!trimmed) {
      setPromptError("名称不能为空");
      return;
    }
    closePrompt(trimmed);
  };

  return (
    <ConfirmContext.Provider value={{ confirm }}>
      <PromptContext.Provider value={{ prompt }}>
        {children}

        <Dialog
          open={Boolean(confirmState)}
          onOpenChange={(open) => {
            if (!open) closeConfirm(false);
          }}
        >
          {confirmState && (
            <DialogContent onClose={() => closeConfirm(false)}>
              <DialogHeader title={confirmState.title} />
              <DialogBody className="space-y-4">
                {confirmState.description && (
                  <div className="text-sm text-secondary leading-relaxed">{confirmState.description}</div>
                )}
                {confirmState.requireCheckbox && (
                  <label className="flex items-start gap-2.5 rounded-[8px] border border-border bg-surface-subtle p-3 text-xs text-ink cursor-pointer leading-relaxed">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) => setChecked(e.target.checked)}
                      className="mt-0.5"
                    />
                    <span>{confirmState.requireCheckbox}</span>
                  </label>
                )}
              </DialogBody>
              <DialogFooter>
                <Button variant="outline" onClick={() => closeConfirm(false)}>
                  {confirmState.cancelText || "取消"}
                </Button>
                <Button
                  variant={confirmState.danger ? "danger" : "default"}
                  disabled={Boolean(confirmState.requireCheckbox) && !checked}
                  onClick={() => closeConfirm(true)}
                  data-testid="confirm-modal-confirm"
                >
                  {confirmState.confirmText || "确认"}
                </Button>
              </DialogFooter>
            </DialogContent>
          )}
        </Dialog>

        <Dialog
          open={Boolean(promptState)}
          onOpenChange={(open) => {
            if (!open) closePrompt(null);
          }}
        >
          {promptState && (
            <DialogContent onClose={() => closePrompt(null)}>
              <DialogHeader title={promptState.title} description={promptState.description} />
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  submitPrompt();
                }}
              >
                <DialogBody>
                  <Input
                    autoFocus
                    value={promptValue}
                    maxLength={promptState.maxLength || 120}
                    placeholder={promptState.placeholder}
                    onChange={(e) => {
                      setPromptValue(e.target.value);
                      setPromptError(null);
                    }}
                    aria-label={`${promptState.title}输入框`}
                  />
                  {promptError && <p className="mt-2 text-xs font-medium text-ink">{promptError}</p>}
                </DialogBody>
                <DialogFooter>
                  <Button type="button" variant="outline" onClick={() => closePrompt(null)}>
                    取消
                  </Button>
                  <Button type="submit" variant="default">
                    {promptState.confirmText || "保存"}
                  </Button>
                </DialogFooter>
              </form>
            </DialogContent>
          )}
        </Dialog>
      </PromptContext.Provider>
    </ConfirmContext.Provider>
  );
}
