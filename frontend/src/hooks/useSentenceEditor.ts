import * as React from "react";
import { ApiError } from "../lib/api";

export type SaveStatus = "clean" | "dirty" | "saving" | "saved" | "error" | "conflict";

export interface SaveResult {
  savedText: string;
  revision?: number;
}

export interface EditorOptions {
  storageKey: string;
  serverValue: string;
  serverRevision: number;
  debounceMs?: number;
  retryDelayMs?: number;
  onSave: (text: string, baseRevision: number) => Promise<SaveResult>;
  onSavedCallback?: (text: string) => void;
  onEditingChange?: (editing: boolean) => void;
}

function readDraft(key: string): string | null {
  try {
    return localStorage.getItem(`at:draft:${key}`);
  } catch {
    return null;
  }
}

function writeDraft(key: string, value: string) {
  try {
    localStorage.setItem(`at:draft:${key}`, value);
  } catch {
    // Quota errors non-fatal.
  }
}

function clearDraft(key: string) {
  try {
    localStorage.removeItem(`at:draft:${key}`);
  } catch {
    // ignore
  }
}

export function useSentenceEditor(opts: EditorOptions) {
  const {
    storageKey,
    serverValue,
    serverRevision,
    debounceMs = 700,
    retryDelayMs = 3500,
    onSave,
    onSavedCallback,
    onEditingChange,
  } = opts;

  const initialRecovered = React.useMemo(() => {
    const stored = readDraft(storageKey);
    if (stored !== null && stored.trim() && stored !== serverValue) return stored;
    return null;
  }, []);

  const [draft, setDraftState] = React.useState(initialRecovered ?? serverValue);
  const [savedText, setSavedText] = React.useState(serverValue);
  const [editing, setEditingState] = React.useState(false);
  const [status, setStatus] = React.useState<SaveStatus>(initialRecovered ? "dirty" : "clean");
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  const [conflictCurrent, setConflictCurrent] = React.useState<any>(null);
  const [lastSavedAt, setLastSavedAt] = React.useState<string | null>(null);
  const [recoveredDraft, setRecoveredDraft] = React.useState<string | null>(initialRecovered);
  const [knownRevision, setKnownRevision] = React.useState(serverRevision);

  // Mutable mirrors for timers/unmount cleanup.
  const mountedRef = React.useRef(true);
  const draftRef = React.useRef(draft);
  const savedRef = React.useRef(savedText);
  const revRef = React.useRef(knownRevision);
  const statusRef = React.useRef(status);
  const editingRef = React.useRef(editing);
  const composingRef = React.useRef(false);
  const timerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const retryRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const inFlightRef = React.useRef<Promise<boolean> | null>(null);
  const onSaveRef = React.useRef(onSave);
  const onSavedRef = React.useRef(onSavedCallback);
  const storageKeyRef = React.useRef(storageKey);

  onSaveRef.current = onSave;
  onSavedRef.current = onSavedCallback;
  storageKeyRef.current = storageKey;

  const syncStatus = (s: SaveStatus) => {
    statusRef.current = s;
    if (mountedRef.current) setStatus(s);
  };

  const syncEditing = (v: boolean) => {
    editingRef.current = v;
    if (mountedRef.current) setEditingState(v);
    onEditingChange?.(v);
  };

  const clearTimers = React.useCallback(() => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (retryRef.current) {
      clearTimeout(retryRef.current);
      retryRef.current = null;
    }
  }, []);

  const flush = React.useCallback((): Promise<boolean> => {
    clearTimers();

    const run = async (): Promise<boolean> => {
      const text = draftRef.current;
      if (text.trim() === "") {
        if (mountedRef.current) setErrorMessage("译文不能为空；如需自动译文请点击“恢复机翻”。");
        return false;
      }
      if (text === savedRef.current && statusRef.current !== "error" && statusRef.current !== "conflict") {
        syncStatus("clean");
        clearDraft(storageKeyRef.current);
        return true;
      }

      syncStatus("saving");
      const revToSend = revRef.current;
      try {
        const result = await onSaveRef.current(text, revToSend);
        // Always clear/update localStorage based on latest draft so unmounted flushes are safe.
        const noNewerTyping = draftRef.current === text;
        savedRef.current = result.savedText;
        if (result.revision !== undefined) revRef.current = result.revision;

        if (noNewerTyping) {
          draftRef.current = result.savedText;
          clearDraft(storageKeyRef.current);
          if (mountedRef.current) {
            setDraftState(result.savedText);
            setSavedText(result.savedText);
            if (result.revision !== undefined) setKnownRevision(result.revision);
            setErrorMessage(null);
            setConflictCurrent(null);
            setLastSavedAt(
              new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })
            );
          }
          syncStatus("saved");
          onSavedRef.current?.(result.savedText);
        } else {
          // User kept typing while request was in flight: save newer text shortly.
          if (mountedRef.current) {
            setSavedText(result.savedText);
            if (result.revision !== undefined) setKnownRevision(result.revision);
          }
          syncStatus("dirty");
          timerRef.current = setTimeout(() => {
            flush();
          }, 250);
        }
        return true;
      } catch (err: any) {
        if (!mountedRef.current) return false;
        if (err instanceof ApiError && err.status === 409 && err.code === "REVISION_CONFLICT") {
          setConflictCurrent(err.details?.current || null);
          setErrorMessage(err.message);
          syncStatus("conflict");
          return false;
        }
        setErrorMessage(err?.message || "保存失败，请检查网络或后台服务。");
        syncStatus("error");
        retryRef.current = setTimeout(() => {
          if (mountedRef.current && draftRef.current !== savedRef.current) flush();
        }, retryDelayMs);
        return false;
      }
    };

    if (inFlightRef.current) {
      const chained = inFlightRef.current.then(() => run());
      inFlightRef.current = chained;
      chained.finally(() => {
        if (inFlightRef.current === chained) inFlightRef.current = null;
      });
      return chained;
    }

    const p = run();
    inFlightRef.current = p;
    p.finally(() => {
      if (inFlightRef.current === p) inFlightRef.current = null;
    });
    return p;
  }, [clearTimers, retryDelayMs]);

  const setDraft = React.useCallback(
    (value: string) => {
      draftRef.current = value;
      if (mountedRef.current) setDraftState(value);
      if (value !== savedRef.current) {
        writeDraft(storageKeyRef.current, value);
        syncStatus("dirty");
      } else {
        clearDraft(storageKeyRef.current);
        syncStatus("clean");
      }
      if (timerRef.current) clearTimeout(timerRef.current);
      if (!composingRef.current) {
        timerRef.current = setTimeout(() => {
          flush();
        }, debounceMs);
      }
    },
    [debounceMs, flush]
  );

  const startEditing = React.useCallback(() => {
    syncEditing(true);
  }, []);

  const cancelEdit = React.useCallback(() => {
    clearTimers();
    draftRef.current = savedRef.current;
    if (mountedRef.current) {
      setDraftState(savedRef.current);
      setErrorMessage(null);
      setConflictCurrent(null);
    }
    clearDraft(storageKeyRef.current);
    syncStatus("clean");
    syncEditing(false);
  }, [clearTimers]);

  const finishEditing = React.useCallback(async (): Promise<boolean> => {
    const ok = await flush();
    if (ok) syncEditing(false);
    return ok;
  }, [flush]);

  const beginComposition = React.useCallback(() => {
    composingRef.current = true;
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const endComposition = React.useCallback(() => {
    composingRef.current = false;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      flush();
    }, debounceMs);
  }, [debounceMs, flush]);

  const resolveConflictKeepMine = React.useCallback(async () => {
    if (conflictCurrent?.revision !== undefined) {
      revRef.current = conflictCurrent.revision;
      if (mountedRef.current) setKnownRevision(conflictCurrent.revision);
    }
    setConflictCurrent(null);
    setErrorMessage(null);
    syncStatus("dirty");
    return flush();
  }, [conflictCurrent, flush]);

  const resolveConflictUseServer = React.useCallback(() => {
    if (!conflictCurrent) return;
    const serverText = conflictCurrent.final_translation || "";
    draftRef.current = serverText;
    savedRef.current = serverText;
    revRef.current = conflictCurrent.revision ?? revRef.current;
    clearDraft(storageKeyRef.current);
    if (mountedRef.current) {
      setDraftState(serverText);
      setSavedText(serverText);
      setKnownRevision(revRef.current);
      setConflictCurrent(null);
      setErrorMessage(null);
    }
    syncStatus("clean");
  }, [conflictCurrent]);

  const adoptValue = React.useCallback(
    (nextText: string, nextRevision?: number) => {
      clearTimers();
      draftRef.current = nextText;
      savedRef.current = nextText;
      if (nextRevision !== undefined) revRef.current = nextRevision;
      clearDraft(storageKeyRef.current);
      if (mountedRef.current) {
        setDraftState(nextText);
        setSavedText(nextText);
        if (nextRevision !== undefined) setKnownRevision(nextRevision);
        setErrorMessage(null);
        setConflictCurrent(null);
      }
      syncStatus("clean");
    },
    [clearTimers]
  );

  const recoverDraft = React.useCallback(() => {
    if (recoveredDraft === null) return;
    draftRef.current = recoveredDraft;
    if (mountedRef.current) setDraftState(recoveredDraft);
    setRecoveredDraft(null);
    syncStatus("dirty");
    syncEditing(true);
    writeDraft(storageKeyRef.current, recoveredDraft);
    timerRef.current = setTimeout(() => flush(), 200);
  }, [recoveredDraft, flush]);

  const dismissRecoveredDraft = React.useCallback(() => {
    setRecoveredDraft(null);
    clearDraft(storageKeyRef.current);
    if (!editingRef.current) {
      draftRef.current = savedRef.current;
      if (mountedRef.current) setDraftState(savedRef.current);
      syncStatus("clean");
    }
  }, []);

  // Sync external updates (SSE, undo, restore machine) when editor is clean / not editing.
  React.useEffect(() => {
    const isClean = statusRef.current === "clean" || statusRef.current === "saved";
    if (!editingRef.current || isClean) {
      // Avoid overwriting in-flight typing with stale echo of an earlier save:
      // only sync if not actively dirty.
      if (statusRef.current !== "dirty" && statusRef.current !== "saving" && statusRef.current !== "error" && statusRef.current !== "conflict") {
        draftRef.current = serverValue;
        savedRef.current = serverValue;
        revRef.current = serverRevision;
        setDraftState(serverValue);
        setSavedText(serverValue);
        setKnownRevision(serverRevision);
        clearDraft(storageKey);
      }
    } else {
      // Even while editing clean text, keep revision fresh if server revision advances cleanly.
      if (statusRef.current === "clean" || statusRef.current === "saved") {
        revRef.current = serverRevision;
        setKnownRevision(serverRevision);
      }
    }
  }, [serverValue, serverRevision, storageKey]);

  // Flush unsaved edits on unmount (page switch, route change, reader close) using keepalive request.
  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearTimers();
      if (draftRef.current !== savedRef.current && draftRef.current.trim() !== "" && !composingRef.current) {
        // Fire-and-forget keepalive save; localStorage still holds draft if network fails.
        onSaveRef.current(draftRef.current, revRef.current)
          .then(() => clearDraft(storageKeyRef.current))
          .catch(() => {});
      }
    };
  }, [clearTimers]);

  return {
    draft,
    savedText,
    editing,
    status,
    errorMessage,
    conflictCurrent,
    lastSavedAt,
    recoveredDraft,
    knownRevision,
    setDraft,
    startEditing,
    cancelEdit,
    finishEditing,
    flush,
    beginComposition,
    endComposition,
    resolveConflictKeepMine,
    resolveConflictUseServer,
    recoverDraft,
    dismissRecoveredDraft,
    adoptValue,
  };
}
