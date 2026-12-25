import * as React from "react";
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSentenceEditor, type SaveResult } from "../hooks/useSentenceEditor";
import { ApiError } from "../lib/api";

function setupHook(overrides: Partial<Parameters<typeof useSentenceEditor>[0]> = {}) {
  const onSave = vi.fn(async (text: string, rev: number): Promise<SaveResult> => ({ savedText: text, revision: rev + 1 }));
  const utils = renderHook((props: { value: string; revision: number }) =>
    useSentenceEditor({
      storageKey: props ? "test-doc:g1" : "test-doc:g1",
      serverValue: props.value,
      serverRevision: props.revision,
      onSave: (text, rev) => onSave(text, rev),
      debounceMs: 600,
      retryDelayMs: 2000,
      ...overrides,
    }),
    { initialProps: { value: "初始译文", revision: 1 } }
  );
  return { ...utils, onSave };
}

describe("sentence inline editor autosave & reliability", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  it("debounces rapid typing into one autosave and updates revision/status", async () => {
    const { result, onSave } = setupHook();
    act(() => result.current.startEditing());
    act(() => {
      result.current.setDraft("新");
      vi.advanceTimersByTime(100);
      result.current.setDraft("新的");
      vi.advanceTimersByTime(100);
      result.current.setDraft("新的中文译文");
    });
    expect(result.current.status).toBe("dirty");
    expect(onSave).not.toHaveBeenCalled();

    await act(async () => {
      vi.advanceTimersByTime(600);
      await Promise.resolve();
    });

    expect(onSave).toHaveBeenCalledTimes(1);
    expect(onSave).toHaveBeenCalledWith("新的中文译文", 1);
    expect(result.current.status).toBe("saved");
    expect(result.current.knownRevision).toBe(2);
  });

  it("never autosaves during IME composition and flushes after compositionend", async () => {
    const { result, onSave } = setupHook();
    act(() => result.current.startEditing());
    act(() => {
      result.current.beginComposition();
      result.current.setDraft("pin");
      result.current.setDraft("拼音");
      vi.advanceTimersByTime(5000);
    });
    expect(onSave).not.toHaveBeenCalled();
    expect(result.current.draft).toBe("拼音");

    await act(async () => {
      result.current.endComposition();
      vi.advanceTimersByTime(600);
      await Promise.resolve();
    });
    expect(onSave).toHaveBeenCalledTimes(1);
  });

  it("cancelEdit discards unsaved changes and restores last saved text", () => {
    const { result, onSave } = setupHook();
    act(() => result.current.startEditing());
    act(() => result.current.setDraft("还没保存的改动"));
    act(() => result.current.cancelEdit());
    expect(result.current.editing).toBe(false);
    expect(result.current.draft).toBe("初始译文");
    expect(result.current.status).toBe("clean");
    expect(onSave).not.toHaveBeenCalled();
  });

  it("flushes dirty draft on unmount via keepalive save function", async () => {
    const { result, onSave, unmount } = setupHook();
    act(() => result.current.startEditing());
    act(() => result.current.setDraft("切换页面前输入的内容"));
    unmount();
    await act(async () => {
      await Promise.resolve();
    });
    expect(onSave).toHaveBeenCalledWith("切换页面前输入的内容", 1);
  });

  it("handles 409 revision conflict without losing user draft and resolves keep-mine", async () => {
    let callCount = 0;
    const onSave = vi.fn(async (text: string, rev: number): Promise<SaveResult> => {
      callCount += 1;
      if (callCount === 1) {
        throw new ApiError(409, "版本冲突", "REVISION_CONFLICT", {
          current: { final_translation: "别人刚保存的译文", revision: 9 },
        });
      }
      return { savedText: text, revision: rev + 1 };
    });

    const { result } = renderHook(() =>
      useSentenceEditor({
        storageKey: "conflict:g",
        serverValue: "旧译文",
        serverRevision: 1,
        onSave,
        debounceMs: 500,
      })
    );

    act(() => result.current.startEditing());
    await act(async () => {
      result.current.setDraft("我的版本");
      vi.advanceTimersByTime(500);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(result.current.status).toBe("conflict");
    expect(result.current.draft).toBe("我的版本"); // User input preserved!

    await act(async () => {
      await result.current.resolveConflictKeepMine();
    });
    expect(onSave).toHaveBeenLastCalledWith("我的版本", 9); // Retries with fresh base revision.
    expect(result.current.status).toBe("saved");
  });

  it("retries automatically on transient network failure", async () => {
    let attempts = 0;
    const onSave = vi.fn(async (text: string): Promise<SaveResult> => {
      attempts += 1;
      if (attempts === 1) throw new ApiError(0, "无法连接本地后台服务", "NETWORK_OFFLINE");
      return { savedText: text, revision: 2 };
    });
    const { result } = renderHook(() =>
      useSentenceEditor({
        storageKey: "retry:g",
        serverValue: "初始",
        serverRevision: 1,
        onSave,
        debounceMs: 400,
        retryDelayMs: 2000,
      })
    );
    act(() => result.current.startEditing());
    await act(async () => {
      result.current.setDraft("断网重试测试");
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(result.current.status).toBe("error");
    expect(onSave).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(2000);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(onSave).toHaveBeenCalledTimes(2);
    expect(result.current.status).toBe("saved");
  });

  it("does not clobber dirty local draft when SSE sends stale server value", () => {
    const { result, rerender } = setupHook();
    act(() => result.current.startEditing());
    act(() => result.current.setDraft("正在输入中的本地文字"));
    // Simulate SSE page refresh arriving with old server translation.
    rerender({ value: "服务端旧译文", revision: 1 });
    expect(result.current.draft).toBe("正在输入中的本地文字");
  });

  it("adoptValue replaces baseline for undo/restore actions", () => {
    const { result } = setupHook();
    act(() => result.current.adoptValue("恢复后的机器译文", 5));
    expect(result.current.draft).toBe("恢复后的机器译文");
    expect(result.current.savedText).toBe("恢复后的机器译文");
    expect(result.current.knownRevision).toBe(5);
  });
});
