import * as React from "react";
import { useApp } from "../../context/AppContext";
import { api } from "../../lib/api";
import {
  ocrFlagForProvider,
  providerShortLabel,
  resolveSwitchPrompt,
  type SwitchPromptPlan,
} from "../../lib/providerSwitch";
import { Button } from "../ui/button";
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader } from "../ui/dialog";

type SwitchAction = (autoStopLlama: boolean) => Promise<void>;

interface PendingSwitch {
  oldLabel: string;
  newLabel: string;
  plan: SwitchPromptPlan;
  switchAction: SwitchAction;
  resolve: (ok: boolean) => void;
}

export interface ProviderSwitchController {
  requestSwitch: (toProvider: string, switchAction: SwitchAction) => Promise<boolean>;
  modal: React.ReactNode;
}

export function useProviderSwitchController(): ProviderSwitchController {
  const { modelStatus, settings, refreshSettings, refreshModelStatus } = useApp();
  const [pending, setPending] = React.useState<PendingSwitch | null>(null);
  const [busy, setBusy] = React.useState(false);

  const requestSwitch = React.useCallback(
    async (toProvider: string, switchAction: SwitchAction): Promise<boolean> => {
      let oldProvider = settings.model.provider || modelStatus?.provider || "ct2_nmt";
      let oldOcr = ocrFlagForProvider(oldProvider, settings.translation);
      let newOcr = ocrFlagForProvider(toProvider, settings.translation);
      try {
        const fresh = await api.getSettings();
        oldProvider = fresh.settings.model.provider || oldProvider;
        oldOcr = ocrFlagForProvider(oldProvider, fresh.settings.translation);
        newOcr = ocrFlagForProvider(toProvider, fresh.settings.translation);
      } catch {
        // Fall back to context snapshot if settings endpoint is momentarily unreachable.
      }

      if (oldProvider === toProvider) {
        try {
          await switchAction(true);
          await Promise.all([refreshSettings(), refreshModelStatus()]);
          return true;
        } catch {
          return false;
        }
      }

      const plan = resolveSwitchPrompt(oldProvider, oldOcr, toProvider, newOcr);
      if (plan.items.length === 0) {
        try {
          if (plan.mandatoryLlm) {
            await api.stopModel().catch(() => undefined);
          }
          await switchAction(true);
          await Promise.all([refreshSettings(), refreshModelStatus()]);
          return true;
        } catch {
          return false;
        }
      }

      return new Promise<boolean>((resolve) => {
        setPending({
          oldLabel: providerShortLabel(oldProvider),
          newLabel: providerShortLabel(toProvider),
          plan,
          switchAction,
          resolve,
        });
      });
    },
    [settings, modelStatus, refreshSettings, refreshModelStatus]
  );

  const finish = (ok: boolean) => {
    const p = pending;
    setPending(null);
    setBusy(false);
    p?.resolve(ok);
  };

  const choose = async (choice: "release" | "keep" | "cancel") => {
    if (!pending || busy) return;
    if (choice === "cancel") {
      finish(false);
      return;
    }
    const p = pending;
    setBusy(true);
    try {
      if (choice === "release") {
        if (p.plan.mandatoryLlm || p.plan.promptLlm) {
          await api.stopModel().catch(() => undefined);
        }
        if (p.plan.promptOcr) {
          await api.ocrStop().catch(() => undefined);
        }
      } else if (choice === "keep" && p.plan.mandatoryLlm) {
        // external_api always releases llama by design; dialog never offered llama as a keep item.
        await api.stopModel().catch(() => undefined);
      }
      await p.switchAction(false);
      await Promise.all([refreshSettings(), refreshModelStatus()]);
      finish(true);
    } catch {
      finish(false);
    }
  };

  const modal = (
    <Dialog
      open={Boolean(pending)}
      onOpenChange={(open) => {
        if (!open) choose("cancel");
      }}
    >
      {pending && (
        <DialogContent
          className="max-w-md"
          onClose={() => choose("cancel")}
          onPointerDownOutside={(e) => e.preventDefault()}
        >
          <div data-testid="provider-switch-modal">
            <DialogHeader title="切换翻译路线：释放不再使用的模型进程？" />
            <DialogBody className="space-y-4">
              <p className="text-sm text-secondary leading-relaxed">
                从「{pending.oldLabel}」切换到「{pending.newLabel}」后，以下进程不再被当前路线使用：
              </p>
              <div className="space-y-2">
                {pending.plan.items.map((item) => (
                  <div
                    key={item}
                    className="rounded-[7px] bg-surface-subtle px-3 py-2 text-[13px] font-medium text-ink border border-border/60"
                  >
                    {item}
                  </div>
                ))}
              </div>
              <p className="text-xs text-muted leading-relaxed">
                是否现在停止这些进程以释放内存？选择「保留运行」则继续留着它们。
              </p>
            </DialogBody>
            <DialogFooter>
              <Button variant="ghost" onClick={() => choose("cancel")} disabled={busy}>
                取消
              </Button>
              <Button variant="secondary" onClick={() => choose("keep")} loading={busy}>
                保留运行并切换
              </Button>
              <Button variant="default" onClick={() => choose("release")} disabled={busy}>
                释放并切换
              </Button>
            </DialogFooter>
          </div>
        </DialogContent>
      )}
    </Dialog>
  );

  return { requestSwitch, modal };
}
