import { vi } from "vitest";

export type FetchHandler = (method: string, path: string, query: URLSearchParams, body: any, init?: RequestInit) => any | Promise<any>;

export function installFakeFetch(handler: FetchHandler) {
  const mock = vi.fn(async (input: any, init?: RequestInit) => {
    const raw = typeof input === "string" ? input : input.url;
    const url = new URL(raw, "http://localhost:7100");
    let body: any = undefined;
    if (init?.body && typeof init.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    } else if (init?.body instanceof FormData) {
      body = init.body;
    }
    const result = await handler(init?.method || "GET", url.pathname, url.searchParams, body, init);
    if (result instanceof Response) return result;
    if (result && result.__status) {
      return new Response(JSON.stringify(result.body ?? {}), {
        status: result.__status,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(JSON.stringify(result ?? {}), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  globalThis.fetch = mock as any;
  return mock;
}

export function jsonError(status: number, detail: string, code = "ERR", details?: any) {
  return { __status: status, body: { detail, code, details } };
}

export function makeModelStatus(overrides: Record<string, any> = {}) {
  return {
    state: "running",
    provider: "llama_cpp",
    provider_setting: "llama_cpp",
    model_key: "hy-mt3-1.8b-q8",
    model_name: "Hy-MT3 1.8B Q8_0",
    model_description: "默认推荐本地模型",
    min_ram_gb: 6,
    model_installed: true,
    model_path: "/tmp/model.gguf",
    custom_model_active: false,
    binary_installed: true,
    binary_path: "/tmp/llama-server",
    server_running: true,
    server_reachable: true,
    owns_process: true,
    verified: true,
    verified_at: "2026-12-23T00:00:00Z",
    ready_for_translation: true,
    self_test: { ok: true, message: "模型自检通过", sample_source: "Source", sample_zh: "译文", latency_ms: 500, memory_mb: 2000 },
    last_error: null,
    download: { active: false, phase: "", percent: 0, downloaded_bytes: 0, total_bytes: 0, speed_bps: 0, filename: "", cancellable: true },
    hardware: { arch: "arm64", total_ram_gb: 16, available_ram_mb: 8000, low_memory_device: false, process_rss_mb: 2100, disk_free_gb: 50 },
    catalog: [
      { key: "hy-mt3-1.8b-q8", name: "Hy-MT3 1.8B Q8_0", short_name: "Hy-MT3 Q8", size_bytes: 1908528448, min_ram_gb: 6, recommended_ram_gb: 8, recommended: true, description: "高精度版", context_size: 4096, installed: true, selected: true },
      { key: "hy-mt3-1.8b-q4", name: "Hy-MT3 1.8B Q4", short_name: "Hy-MT3 Q4", size_bytes: 1348432160, min_ram_gb: 6, recommended_ram_gb: 6, recommended: false, description: "低内存版", context_size: 4096, installed: false, selected: false },
    ],
    ...overrides,
  };
}

export function makeSettings(onboardingCompleted = true) {
  return {
    settings: {
      model: {
        provider: "llama_cpp", model_key: "hy-mt3-1.8b-q8", custom_model_path: "", binary_path: "",
        context_size: 4096, threads: 8, temperature: 0.7, top_p: 0.6, top_k: 20, repetition_penalty: 1.05,
        ollama_url: "http://127.0.0.1:11434", ollama_model: "qwen2.5:1.5b",
        auto_start: true, auto_resume_on_recovery: true, batch_sentences: 5, batch_max_chars: 1000,
        min_free_memory_mb: 650, max_concurrency: 1,
      },
      translation: { style: "academic", preserve_references: true, target_language: "zh-CN", source_language: "en" },
      reading: { theme: "light", font_size: 16, line_height: 1.8, font_family: "system", sync_scroll: true, highlight_active: true, show_page_markers: true },
    },
    app: { version: "1.0.0", onboarding_completed: onboardingCompleted, data_dir: "/tmp/ATData", platform: "macOS" },
  };
}
