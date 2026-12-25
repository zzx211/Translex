import { describe, expect, it } from "vitest";
import {
  ocrFlagForProvider,
  providerShortLabel,
  releaseItemNames,
  resolveSwitchPrompt,
  switchReleasePlan,
} from "../lib/providerSwitch";

describe("providerSwitch pure rules (parity with native AppState)", () => {
  it("matches native switchReleasePlan and releaseItemNames for Ex1 / Ex2 and defaults", () => {
    // Ex1: api (OCR on) -> llama (OCR off): only OCR model is unneeded.
    const ex1 = switchReleasePlan("external_api", true, "llama_cpp", false);
    expect(ex1).toEqual({ llm: false, ocr: true });
    expect(releaseItemNames(ex1.llm, ex1.ocr)).toEqual(["OCR 识别模型"]);

    // Ex2: llama (OCR on) -> NMT (OCR off): both llama service and OCR model become unneeded.
    const ex2 = switchReleasePlan("llama_cpp", true, "ct2_nmt", false);
    expect(ex2).toEqual({ llm: true, ocr: true });
    expect(releaseItemNames(ex2.llm, ex2.ocr)).toEqual(["本地 llama 翻译服务", "OCR 识别模型"]);

    // All defaults off: NMT -> llama shows nothing.
    const noPlan = switchReleasePlan("ct2_nmt", false, "llama_cpp", false);
    expect(noPlan).toEqual({ llm: false, ocr: false });
    expect(releaseItemNames(noPlan.llm, noPlan.ocr)).toEqual([]);

    // Leaving llama to NMT with llama OCR off releases only llama service.
    const llmOnly = switchReleasePlan("llama_cpp", false, "ct2_nmt", false);
    expect(llmOnly).toEqual({ llm: true, ocr: false });
    expect(releaseItemNames(llmOnly.llm, llmOnly.ocr)).toEqual(["本地 llama 翻译服务"]);

    // Target already has its own OCR on -> keep OCR process running.
    expect(switchReleasePlan("llama_cpp", true, "external_api", true).ocr).toBe(false);
  });

  it("handles external_api mandatory llama release truthfully without offering keep-llama", () => {
    const onlyLlm = resolveSwitchPrompt("llama_cpp", false, "external_api", false);
    expect(onlyLlm.mandatoryLlm).toBe(true);
    expect(onlyLlm.promptLlm).toBe(false);
    expect(onlyLlm.items).toEqual([]); // llama auto-released by design, no need to ask.

    const llmAndOcr = resolveSwitchPrompt("llama_cpp", true, "external_api", false);
    expect(llmAndOcr.mandatoryLlm).toBe(true);
    expect(llmAndOcr.items).toEqual(["OCR 识别模型"]); // dialog asks ONLY about optional OCR.

    const toNmt = resolveSwitchPrompt("llama_cpp", true, "ct2_nmt", false);
    expect(toNmt.mandatoryLlm).toBe(false);
    expect(toNmt.items).toEqual(["本地 llama 翻译服务", "OCR 识别模型"]);
  });

  it("maps independent per-route OCR flags and provider labels identically to native", () => {
    const tr = { ocr_enabled_nmt: false, ocr_enabled_llama: true, ocr_enabled_api: true };
    expect(ocrFlagForProvider("ct2_nmt", tr)).toBe(false);
    expect(ocrFlagForProvider("llama_cpp", tr)).toBe(true);
    expect(ocrFlagForProvider("external_api", tr)).toBe(true);
    expect(ocrFlagForProvider("ct2_nmt", undefined)).toBe(false);

    expect(providerShortLabel("ct2_nmt")).toBe("本地机翻");
    expect(providerShortLabel("external_api")).toBe("第三方 API");
    expect(providerShortLabel("llama_cpp")).toBe("本地大模型");
  });
});
