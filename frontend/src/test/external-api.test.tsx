import * as React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import App from "../App";
import { installFakeFetch, makeModelStatus, makeSettings } from "./fakeFetch";

describe("Third-party OpenAI-compatible API settings panel", () => {
  it("uses dedicated save/probe/self-test buttons, never switches provider on probe, masks key and stays grey-only", async () => {
    const envelope = makeSettings(true) as any;
    envelope.app.supports_llama = true;
    const settings = envelope.settings;
    settings.model.provider = "llama_cpp";
    (settings.model as any).external_base_url = "http://192.0.2.10:8888/v1";
    (settings.model as any).external_model = "Hy-MT3-7B-Q4_K_M";
    (settings.model as any).external_api_key = "";
    (settings.model as any).external_api_key_set = false;
    (settings.translation as any).ocr_enabled_llama = false;
    (settings.translation as any).ocr_enabled_api = false;

    let localRunning = true;
    const calls: Array<{ method: string; path: string; query: URLSearchParams; body: any }> = [];

    installFakeFetch(async (method, path, query, body) => {
      calls.push({ method, path, query, body });
      if (path === "/api/model/stop" && method === "POST") {
        localRunning = false;
        return {};
      }
      if (path === "/api/settings" && method === "GET") {
        return { settings, app: envelope.app };
      }
      if (path === "/api/settings" && method === "PUT") {
        const mPatch = body?.model || {};
        for (const [k, v] of Object.entries(mPatch)) {
          if (k === "external_api_key" || k === "external_api_key_set" || k === "external_api_key_clear") continue;
          (settings.model as any)[k] = v;
        }
        if (mPatch.external_api_key_clear === true) {
          (settings.model as any).external_api_key = "";
          (settings.model as any).external_api_key_set = false;
        } else if (typeof mPatch.external_api_key === "string" && mPatch.external_api_key.trim()) {
          (settings.model as any).external_api_key = mPatch.external_api_key.trim();
          (settings.model as any).external_api_key_set = true;
        }
        if (settings.model.provider === "external_api" && query.get("auto_stop_llama") !== "false") {
          localRunning = false;
        }
        return { settings, saved_at: true };
      }
      if (path === "/api/model/status") {
        const isExt = settings.model.provider === "external_api";
        const ms = makeModelStatus({
          state: isExt ? "running" : localRunning ? "running" : "stopped",
          server_running: isExt ? true : localRunning,
          owns_process: isExt ? false : localRunning,
          provider: isExt ? "external_api" : settings.model.provider,
          provider_setting: settings.model.provider,
          supports_llama: true,
        });
        (ms as any).external_api = isExt
          ? {
              base_url: (settings.model as any).external_base_url,
              model: (settings.model as any).external_model,
              key_configured: Boolean((settings.model as any).external_api_key),
              reachable: true,
              model_present: true,
              models: ["Hy-MT3-7B-Q4_K_M", "Other-Model"],
              detail: "",
            }
          : null;
        return ms;
      }
      if (path === "/api/library/summary") return { all: 0, recent: 0, uncategorized: 0, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/model/external-probe" && method === "POST") {
        return {
          ok: true,
          reachable: true,
          model_present: true,
          models: ["Hy-MT3-7B-Q4_K_M", "Other-Model"],
          model: body?.model || "Hy-MT3-7B-Q4_K_M",
          message: "连接成功，模型 Hy-MT3-7B-Q4_K_M 可用。",
        };
      }
      if (path === "/api/model/test" && method === "POST") {
        return {
          ok: true,
          message: "模型自检通过",
          latency_ms: 980,
          sample_zh: "结果表明我们的方法准确率提升了 12.5%。",
        };
      }
      return {};
    });

    window.history.pushState({}, "", "/settings?tab=external");
    render(<App />);

    const card = await screen.findByTestId("external-api-card", {}, { timeout: 5000 });
    expect(card).toBeVisible();
    // No legacy provider dropdown inside third-party panel.
    expect(screen.queryByTestId("provider-mode-select")).toBeNull();

    // Click 保存并启用 -> switching from llama_cpp to external_api automatically releases llama.
    await waitFor(() => expect(screen.getByTestId("external-save-btn")).toBeEnabled(), { timeout: 5000 });
    fireEvent.click(screen.getByTestId("external-save-btn"));
    await waitFor(
      () => expect(calls.some((c) => c.method === "PUT" && c.path === "/api/settings" && c.body?.model?.provider === "external_api")).toBe(true),
      { timeout: 5000 }
    );
    await waitFor(() => expect(card.textContent).toContain("第三方 API 已启用"), { timeout: 5000 });
    expect(localRunning).toBe(false);

    // Type API key and probe connection -> probe receives key, settings saves it WITHOUT provider, UI never echoes plaintext.
    fireEvent.change(screen.getByTestId("external-api-key-input"), { target: { value: "sk-test-plain-123" } });
    fireEvent.click(screen.getByTestId("external-probe-btn"));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/model/external-probe" && c.body?.api_key === "sk-test-plain-123")).toBe(true), { timeout: 5000 });
    await screen.findByTestId("external-probe-result");
    expect(screen.getByTestId("external-probe-result").textContent).toContain("连接成功");
    await waitFor(() => expect((screen.getByTestId("external-api-key-input") as HTMLInputElement).value).toBe(""), { timeout: 5000 });
    expect((settings.model as any).external_api_key_set).toBe(true);

    const probeSaves = calls.filter((c) => c.method === "PUT" && c.path === "/api/settings" && c.body?.model?.external_api_key === "sk-test-plain-123");
    expect(probeSaves.length).toBeGreaterThan(0);
    expect(probeSaves.every((c) => c.body.model.provider === undefined)).toBe(true);

    // Run real self-test -> renders grey result box with translation.
    fireEvent.click(screen.getByTestId("external-selftest-btn"));
    const stBox = await screen.findByTestId("external-selftest-result", {}, { timeout: 5000 });
    expect(stBox.textContent).toContain("自检通过");
    expect(stBox.textContent).toContain("12.5%");

    // Grey-only status prompts inside external card.
    expect(card.innerHTML).not.toMatch(/text-danger|bg-danger|text-warning|bg-warning/);

    // Switch back to local llama.cpp via 本地大模型 tab -> 改用本地大模型.
    fireEvent.click(screen.getByRole("tab", { name: "本地大模型" }));
    fireEvent.click(await screen.findByRole("button", { name: "改用本地大模型" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.body?.model?.provider === "llama_cpp")).toBe(true), { timeout: 5000 });
    fireEvent.click(screen.getByRole("tab", { name: "第三方 API" }));
    await waitFor(() => expect(screen.getByTestId("external-api-card").textContent).toContain("第三方 API 当前未启用"), { timeout: 5000 });
  });
});
