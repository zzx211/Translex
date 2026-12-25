import * as React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import App from "../App";
import { installFakeFetch, makeModelStatus, makeSettings } from "./fakeFetch";

function baseMock(opts: {
  provider?: string;
  supportsLlama?: boolean;
  ocr?: { nmt: boolean; llama: boolean; api: boolean };
  onPut?: (body: any, query: URLSearchParams) => void;
  onCall?: (method: string, path: string, query: URLSearchParams, body: any) => void;
  settingsRef?: { current: any };
}) {
  const env = opts.settingsRef?.current ?? (makeSettings(true) as any);
  if (opts.settingsRef) opts.settingsRef.current = env;
  env.app.supports_llama = opts.supportsLlama !== false;
  if (opts.provider) env.settings.model.provider = opts.provider;
  if (opts.ocr) {
    env.settings.translation.ocr_enabled_nmt = opts.ocr.nmt;
    env.settings.translation.ocr_enabled_llama = opts.ocr.llama;
    env.settings.translation.ocr_enabled_api = opts.ocr.api;
  }

  installFakeFetch(async (method, path, query, body) => {
    opts.onCall?.(method, path, query, body);
    if (path === "/api/settings" && method === "GET") return env;
    if (path === "/api/settings" && method === "PUT") {
      opts.onPut?.(body, query);
      for (const [group, vals] of Object.entries(body)) {
        env.settings[group] = { ...env.settings[group], ...(vals as Record<string, any>) };
      }
      return { settings: env.settings };
    }
    if (path === "/api/model/status") {
      const p = env.settings.model.provider;
      return makeModelStatus({
        provider: p,
        provider_setting: p,
        supports_llama: env.app.supports_llama,
        nmt_installed: true,
        verified: true,
      });
    }
    if (path === "/api/model/stop" || path === "/api/model/ocr/stop") return { ok: true };
    if (path === "/api/library/summary") return { all: 0, recent: 0, uncategorized: 0, trash: 0, folders: [] };
    if (path === "/api/tasks/active") return { items: [] };
    if (path === "/api/ocr/runtime/status") {
      return { installed: false, installing: false, progress: {}, glm: { installed: false, download: { active: false } } };
    }
    if (path === "/api/data/storage") {
      return {
        data_dir: "/tmp/ATData", pdf_dir: "/tmp/ATData/pdfs", backup_dir: "/tmp/ATData/backups",
        size_bytes: { total: 1000, pdfs: 500, models: 0, backups: 200, database: 300 },
        disk: { total_bytes: 100000, free_bytes: 50000, used_percent: 50 },
        counts: { documents: 0, folders: 0, sentences: 0, edit_history: 0 },
        locked_by_env: false, maintenance_active: false, maintenance_reason: null, last_operation: null,
        health: { ok: true, errors: [] },
      };
    }
    if (path === "/api/data/backups") return { items: [] };
    if (path === "/api/diagnostics/translation-issues") return { items: [], log_lines: [] };
    return {};
  });
  return env;
}

afterEach(() => {
  cleanup();
});

describe("Cross-platform settings parity and switch release dialog", () => {
  it("has exact 6 tab order/titles matching native and removes dead style & reading sliders", async () => {
    baseMock({ provider: "ct2_nmt", supportsLlama: true });
    window.history.pushState({}, "", "/settings");
    render(<App />);

    await screen.findByTestId("nmt-provider-panel");
    await waitFor(() =>
      expect(screen.getAllByRole("tab").map((t) => t.textContent?.trim())).toEqual([
        "本地机翻", "本地大模型", "第三方 API", "翻译偏好", "数据与存储", "高级",
      ])
    );

    fireEvent.click(screen.getByRole("tab", { name: "翻译偏好" }));
    expect(await screen.findByRole("switch", { name: "参考文献列表默认保留原文" })).toBeInTheDocument();
    expect(screen.queryByText(/学术严谨|自然流畅/)).toBeNull();
    expect(screen.queryByLabelText(/正文字号|行距|阅读字体/)).toBeNull();
  });

  it("legacy ?tab=model opens 本地机翻 tab", async () => {
    baseMock({ provider: "ct2_nmt", supportsLlama: true });
    window.history.pushState({}, "", "/settings?tab=model");
    render(<App />);
    expect(await screen.findByTestId("nmt-provider-panel")).toBeInTheDocument();
  });

  it("three OCR switches write ONLY their own route flag independently", async () => {
    const ocrPuts: any[] = [];
    const env = baseMock({
      provider: "ct2_nmt",
      supportsLlama: true,
      ocr: { nmt: false, llama: true, api: false },
      onPut: (body) => {
        if (body?.translation && Object.keys(body.translation).some((k) => k.startsWith("ocr_enabled"))) {
          ocrPuts.push(body);
        }
      },
    });
    window.history.pushState({}, "", "/settings");
    render(<App />);

    await screen.findByTestId("nmt-provider-panel");

    const cases = [
      { tab: "本地机翻", key: "ocr_enabled_nmt", initial: false, expectedAfter: true },
      { tab: "本地大模型", key: "ocr_enabled_llama", initial: true, expectedAfter: false },
      { tab: "第三方 API", key: "ocr_enabled_api", initial: false, expectedAfter: true },
    ];

    for (const c of cases) {
      const beforeCount = ocrPuts.length;
      fireEvent.click(screen.getByRole("tab", { name: c.tab }));
      fireEvent.click(await screen.findByText("高级设置"));
      const sw = await screen.findByRole("switch", { name: "启用本路线的图内文字识别" });
      expect(sw.getAttribute("data-state")).toBe(c.initial ? "checked" : "unchecked");

      fireEvent.click(sw);
      await waitFor(() => expect(ocrPuts.length).toBe(beforeCount + 1), { timeout: 5000 });

      expect(ocrPuts[beforeCount]).toEqual({ translation: { [c.key]: c.expectedAfter } });
      expect(env.settings.translation[c.key]).toBe(c.expectedAfter);
    }

    // Cross-check other routes were not clobbered.
    expect(env.settings.translation.ocr_enabled_nmt).toBe(true);
    expect(env.settings.translation.ocr_enabled_llama).toBe(false);
    expect(env.settings.translation.ocr_enabled_api).toBe(true);
  });

  it("release dialog handles 取消 / 释放并切换 / 保留运行并切换 with exact stop calls and auto_stop_llama", async () => {
    const puts: Array<{ body: any; autoStop: string | null }> = [];
    let stopLlm = 0;
    let stopOcr = 0;
    const ref: { current: any } = { current: null };

    baseMock({
      provider: "llama_cpp",
      supportsLlama: true,
      ocr: { nmt: false, llama: true, api: false },
      settingsRef: ref,
      onCall: (method, path) => {
        if (method === "POST" && path === "/api/model/stop") stopLlm += 1;
        if (method === "POST" && path === "/api/model/ocr/stop") stopOcr += 1;
      },
      onPut: (body, query) => {
        puts.push({ body, autoStop: query.get("auto_stop_llama") });
      },
    });

    window.history.pushState({}, "", "/settings");
    render(<App />);
    await screen.findByTestId("nmt-provider-panel");
    await waitFor(() => expect(screen.getByRole("button", { name: "设为默认机翻" })).toBeEnabled(), { timeout: 5000 });

    // 1) Cancel branch: nothing stopped, nothing saved.
    fireEvent.click(screen.getByRole("button", { name: "设为默认机翻" }));
    const m1 = await screen.findByTestId("provider-switch-modal");
    expect(m1.textContent).toContain("切换翻译路线：释放不再使用的模型进程？");
    expect(m1.textContent).toContain("从「本地大模型」切换到「本地机翻」后");
    expect(m1.textContent).toContain("本地 llama 翻译服务");
    expect(m1.textContent).toContain("OCR 识别模型");
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    await waitFor(() => expect(screen.queryByTestId("provider-switch-modal")).toBeNull(), { timeout: 5000 });
    expect(stopLlm).toBe(0);
    expect(stopOcr).toBe(0);
    expect(ref.current.settings.model.provider).toBe("llama_cpp");
    expect(puts).toHaveLength(0);

    // 2) Release branch: stops BOTH llama and OCR, passes auto_stop_llama=false so backend doesn't double-stop.
    fireEvent.click(screen.getByRole("button", { name: "设为默认机翻" }));
    await screen.findByTestId("provider-switch-modal");
    fireEvent.click(screen.getByRole("button", { name: "释放并切换" }));
    await waitFor(() => expect(ref.current.settings.model.provider).toBe("ct2_nmt"), { timeout: 5000 });
    await waitFor(() => expect(screen.queryByTestId("provider-switch-modal")).toBeNull(), { timeout: 5000 });
    expect(stopLlm).toBe(1);
    expect(stopOcr).toBe(1);
    expect(puts.some((p) => p.body?.model?.provider === "ct2_nmt" && p.autoStop === "false")).toBe(true);

    // Switch back to llama (ct2_nmt OCR off -> llama OCR on: oldOcr=false so plan empty, direct switch).
    fireEvent.click(screen.getByRole("tab", { name: "本地大模型" }));
    fireEvent.click(await screen.findByRole("button", { name: "改用本地大模型" }));
    await waitFor(() => expect(ref.current.settings.model.provider).toBe("llama_cpp"), { timeout: 5000 });

    // 3) Keep branch: stops nothing, passes auto_stop_llama=false.
    const llmBefore = stopLlm;
    const ocrBefore = stopOcr;
    fireEvent.click(screen.getByRole("tab", { name: "本地机翻" }));
    fireEvent.click(await screen.findByRole("button", { name: "设为默认机翻" }));
    await screen.findByTestId("provider-switch-modal");
    fireEvent.click(screen.getByRole("button", { name: "保留运行并切换" }));
    await waitFor(() => expect(ref.current.settings.model.provider).toBe("ct2_nmt"), { timeout: 5000 });
    expect(stopLlm).toBe(llmBefore);
    expect(stopOcr).toBe(ocrBefore);
    expect(puts.filter((p) => p.body?.model?.provider === "ct2_nmt").pop()?.autoStop).toBe("false");
  });

  it("Intel build (supports_llama=false) hides 本地大模型 tab and renders zero llama/OCR text across all visible tabs", async () => {
    baseMock({ provider: "ct2_nmt", supportsLlama: false });
    window.history.pushState({}, "", "/settings?tab=llm");
    render(<App />);

    await screen.findByTestId("nmt-provider-panel");
    await waitFor(() =>
      expect(screen.getAllByRole("tab").map((t) => t.textContent?.trim())).toEqual([
        "本地机翻", "第三方 API", "翻译偏好", "数据与存储", "高级",
      ])
    );
    expect(screen.queryByRole("tab", { name: "本地大模型" })).toBeNull();
    expect(screen.queryByText("高级设置")).toBeNull();

    for (const label of ["本地机翻", "第三方 API", "翻译偏好", "数据与存储", "高级"]) {
      fireEvent.click(screen.getByRole("tab", { name: label }));
      await waitFor(() => expect(screen.getByRole("tab", { name: label })).toHaveAttribute("aria-selected", "true"), { timeout: 5000 });
      const mainText = (document.querySelector("main")?.textContent || "").toLowerCase();
      expect(mainText).not.toContain("ocr");
      expect(mainText).not.toContain("llama");
    }
  });
});

