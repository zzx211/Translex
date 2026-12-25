import * as React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import App from "../App";
import { installFakeFetch, makeModelStatus, makeSettings } from "./fakeFetch";

describe("Onboarding first-run model install guide", () => {
  it("auto-opens on first run, triggers real install API and reflects SSE progress then completion", async () => {
    let modelStatus = makeModelStatus({
      state: "not_installed",
      model_installed: false,
      binary_installed: false,
      server_running: false,
      verified: false,
      ready_for_translation: false,
      self_test: null,
      download: { active: false, phase: "", percent: 0, downloaded_bytes: 0, total_bytes: 0, speed_bps: 0, filename: "", cancellable: true },
    });
    const installCalls: any[] = [];

    installFakeFetch(async (method, path, _q, body) => {
      if (path === "/api/settings") return makeSettings(false); // onboarding not completed
      if (path === "/api/settings/onboarding/complete" && method === "POST") return { onboarding_completed: true };
      if (path === "/api/model/status") return modelStatus;
      if (path === "/api/model/install" && method === "POST") {
        installCalls.push(body);
        modelStatus = {
          ...modelStatus,
          state: "installing",
          download: { ...modelStatus.download, active: true, phase: "model", percent: 10, filename: "Hy-MT3" },
        };
        return { started: true };
      }
      if (path === "/api/library/summary") return { all: 0, recent: 0, uncategorized: 0, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/documents" && method === "GET") return { items: [], total: 0, limit: 50, offset: 0 };
      return {};
    });

    window.history.pushState({}, "", "/");
    render(<App />);

    expect(await screen.findByText("欢迎使用 Translex")).toBeInTheDocument();
    expect(screen.getByText(/文献与译文不上传任何云端服务/)).toBeInTheDocument();

    // User chose Q4 lightweight or default Q8? Select Q8 radio explicitly then install.
    fireEvent.click(screen.getByRole("radio", { name: /Hy-MT3 1.8B Q8_0/ }));
    fireEvent.click(screen.getByRole("button", { name: /一键安装并测试本地模型/ }));
    await waitFor(() => expect(installCalls.length).toBe(1));
    expect(installCalls[0].model_key).toBe("hy-mt3-1.8b-q8");

    // Real SSE progress events update the download bar and byte counts.
    await screen.findByText(/正在下载本地学术翻译模型/);
    const es = (window as any).EventSource.instances[0] as any;
    act(() => {
      es.emit("model.progress", {
        phase: "model",
        active: true,
        percent: 46.5,
        downloaded_bytes: 900000000,
        total_bytes: 1938000000,
        speed_bps: 8500000,
        filename: "Hy-MT3 1.8B Q8_0",
      });
    });
    expect(await screen.findByText("46.5%")).toBeInTheDocument();
    expect(screen.getByText(/MB\/s/)).toBeInTheDocument();

    // Installation complete event delivers genuine self-test proof and start button.
    modelStatus = {
      ...modelStatus,
      state: "running",
      model_installed: true,
      binary_installed: true,
      server_running: true,
      verified: true,
      self_test: {
        ok: true,
        message: "模型自检通过",
        sample_source: "The method improves accuracy by 12.5%.",
        sample_zh: "该方法将准确率提高了 12.5%。",
        latency_ms: 1234,
        memory_mb: 2050,
      },
      download: { ...modelStatus.download, active: false, percent: 100 },
    };
    act(() => {
      es.emit("model.status", modelStatus);
      es.emit("model.installed", { model_key: "hy-mt3-1.8b-q8", self_test: modelStatus.self_test });
    });

    expect(await screen.findByText(/真实本地推理自检通过/)).toBeInTheDocument();
    expect(screen.getAllByText(/该方法将准确率提高了 12.5%。/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /完成，开始使用/ }));
    await waitFor(() => expect(screen.queryByText("欢迎使用 Translex")).not.toBeInTheDocument());
    expect(screen.getByText("开始你的本地学术双语阅读")).toBeInTheDocument();
  });

  it("reuses already-present local model without install, auto-starts and runs self-test, and supports cancel during startup", async () => {
    let modelStatus = makeModelStatus({
      state: "stopped",
      model_installed: true,
      binary_installed: true,
      server_running: false,
      verified: false,
      self_test: null,
      last_error: null,
      download: { active: false, phase: "", percent: 0, downloaded_bytes: 0, total_bytes: 0, speed_bps: 0, filename: "", cancellable: true },
    });
    const startCalls: string[] = [];
    const testCalls: string[] = [];
    const installCalls: string[] = [];
    const cancelCalls: string[] = [];

    installFakeFetch(async (method, path) => {
      if (path === "/api/settings") return makeSettings(false);
      if (path === "/api/settings/onboarding/complete" && method === "POST") return { onboarding_completed: true };
      if (path === "/api/model/status") return modelStatus;
      if (path === "/api/model/start" && method === "POST") {
        startCalls.push(path);
        modelStatus = {
          ...modelStatus,
          state: "starting",
          server_running: false,
          download: { ...modelStatus.download, active: true, phase: "starting", percent: 99, speed_bps: 28600000, downloaded_bytes: 1908528448, total_bytes: 1908528448, cancellable: true },
        };
        return modelStatus;
      }
      if (path === "/api/model/test" && method === "POST") {
        testCalls.push(path);
        modelStatus = {
          ...modelStatus,
          state: "running",
          server_running: true,
          verified: true,
          self_test: { ok: true, message: "ok", sample_source: "The method works.", sample_zh: "该方法有效。", latency_ms: 880, memory_mb: 2100 },
          download: { ...modelStatus.download, active: false, phase: "done", percent: 100, speed_bps: 0 },
        };
        return modelStatus.self_test;
      }
      if (path === "/api/model/install" && method === "POST") {
        installCalls.push(path);
        return { started: true };
      }
      if (path === "/api/model/cancel-install" && method === "POST") {
        cancelCalls.push(path);
        modelStatus = { ...modelStatus, state: "stopped", download: { ...modelStatus.download, active: false, phase: "cancelled" } };
        return { cancelled: true };
      }
      if (path === "/api/library/summary") return { all: 0, recent: 0, uncategorized: 0, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/documents" && method === "GET") return { items: [], total: 0, limit: 50, offset: 0 };
      return {};
    });

    window.history.pushState({}, "", "/");
    render(<App />);

    expect(await screen.findByText(/已检测到本机已有的翻译模型与 llama.cpp 推理引擎/)).toBeInTheDocument();
    await waitFor(() => expect(startCalls.length).toBe(1));
    expect(installCalls.length).toBe(0); // never downloads when model already on disk
    await waitFor(() => expect(testCalls.length).toBe(1));
    expect((await screen.findAllByText(/该方法有效。/)).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /完成，开始使用/ })).toBeInTheDocument();
  });

  it("allows cancelling non-download starting phase without greyed-out button or stale speed readout", async () => {
    const modelStatus = makeModelStatus({
      state: "installing",
      model_installed: true,
      binary_installed: true,
      server_running: false,
      verified: false,
      self_test: null,
      download: {
        active: true,
        phase: "starting",
        percent: 99,
        downloaded_bytes: 1908528448,
        total_bytes: 1908528448,
        speed_bps: 28600000,
        filename: "Hy-MT3 1.8B Q8_0",
        cancellable: true,
      },
    });
    let cancelCalled = 0;
    installFakeFetch(async (method, path) => {
      if (path === "/api/settings") return makeSettings(false);
      if (path === "/api/model/status") return modelStatus;
      if (path === "/api/model/cancel-install" && method === "POST") { cancelCalled += 1; return { cancelled: true }; }
      if (path === "/api/library/summary") return { all: 0, recent: 0, uncategorized: 0, trash: 0, folders: [] };
      if (path === "/api/tasks/active") return { items: [] };
      if (path === "/api/documents" && method === "GET") return { items: [], total: 0, limit: 50, offset: 0 };
      return {};
    });
    window.history.pushState({}, "", "/");
    render(<App />);
    expect(await screen.findByText("正在本机内存中加载模型（无需下载）")).toBeInTheDocument();
    expect(screen.queryByText(/MB\/s/)).toBeNull();
    const cancelBtn = screen.getByRole("button", { name: "取消当前任务" });
    expect(cancelBtn).toBeEnabled();
    fireEvent.click(cancelBtn);
    await waitFor(() => expect(cancelCalled).toBe(1));
  });
});
