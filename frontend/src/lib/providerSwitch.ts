export interface SwitchReleasePlan {
  llm: boolean;
  ocr: boolean;
}

export interface SwitchPromptPlan {
  mandatoryLlm: boolean;
  promptLlm: boolean;
  promptOcr: boolean;
  items: string[];
}

export const OCR_FLAG_KEYS = {
  nmt: "ocr_enabled_nmt",
  api: "ocr_enabled_api",
  llama: "ocr_enabled_llama",
} as const;

export function ocrFlagKeyForProvider(provider: string): string {
  if (provider === "ct2_nmt") return OCR_FLAG_KEYS.nmt;
  if (provider === "external_api") return OCR_FLAG_KEYS.api;
  return OCR_FLAG_KEYS.llama;
}

export function ocrFlagForProvider(provider: string, translation: Record<string, unknown> | undefined): boolean {
  if (!translation) return false;
  return Boolean(translation[ocrFlagKeyForProvider(provider)]);
}

/** Pure rule mirroring native AppState.switchReleasePlan. */
export function switchReleasePlan(
  oldProvider: string,
  oldOcr: boolean,
  newProvider: string,
  newOcr: boolean
): SwitchReleasePlan {
  return {
    llm: oldProvider === "llama_cpp" && newProvider !== "llama_cpp",
    ocr: Boolean(oldOcr) && !newOcr,
  };
}

export function releaseItemNames(llm: boolean, ocr: boolean): string[] {
  const items: string[] = [];
  if (llm) items.push("本地 llama 翻译服务");
  if (ocr) items.push("OCR 识别模型");
  return items;
}

export function providerShortLabel(p: string): string {
  if (p === "ct2_nmt") return "本地机翻";
  if (p === "external_api") return "第三方 API";
  return "本地大模型";
}

/**
 * Third-party API route has a product-level rule to always release local llama,
 * so llama release is mandatory (never offered as a keep option) for external_api targets.
 * Only OCR choice (and non-external llama release) is presented in the prompt dialog.
 */
export function resolveSwitchPrompt(
  oldProvider: string,
  oldOcr: boolean,
  newProvider: string,
  newOcr: boolean
): SwitchPromptPlan {
  const raw = switchReleasePlan(oldProvider, oldOcr, newProvider, newOcr);
  const mandatoryLlm = newProvider === "external_api" && raw.llm;
  const promptLlm = raw.llm && !mandatoryLlm;
  const promptOcr = raw.ocr;
  return {
    mandatoryLlm,
    promptLlm,
    promptOcr,
    items: releaseItemNames(promptLlm, promptOcr),
  };
}
