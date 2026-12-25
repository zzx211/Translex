import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

// jsdom polyfills needed by Radix & scroll helpers.
if (!Element.prototype.scrollTo) {
  Element.prototype.scrollTo = function (this: Element, options?: ScrollToOptions | number, y?: number) {
    if (typeof options === "number") {
      this.scrollLeft = options;
      this.scrollTop = y || 0;
    } else if (options) {
      if (typeof options.left === "number") this.scrollLeft = options.left;
      if (typeof options.top === "number") this.scrollTop = options.top;
    }
  };
}
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}
if (!(window as any).matchMedia) {
  (window as any).matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
}
if (!(globalThis as any).ResizeObserver) {
  (globalThis as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}
if (!(globalThis as any).requestAnimationFrame) {
  (globalThis as any).requestAnimationFrame = (cb: FrameRequestCallback) => setTimeout(() => cb(performance.now()), 16) as unknown as number;
  (globalThis as any).cancelAnimationFrame = (id: number) => clearTimeout(id);
}
if (!(globalThis as any).URL.createObjectURL) {
  (globalThis as any).URL.createObjectURL = () => "blob:mock";
  (globalThis as any).URL.revokeObjectURL = () => {};
}

// Stub EventSource so AppProvider never opens real sockets in jsdom.
class FakeEventSource {
  static instances: FakeEventSource[] = [];
  url: string;
  onopen: ((ev?: any) => void) | null = null;
  onerror: ((ev?: any) => void) | null = null;
  listeners: Record<string, Array<(ev: any) => void>> = {};
  readyState = 1;
  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, fn: (ev: any) => void) {
    (this.listeners[type] ||= []).push(fn);
  }
  removeEventListener() {}
  close() {
    this.readyState = 2;
  }
  emit(type: string, payload: any) {
    const ev = { data: JSON.stringify({ type, data: payload }) };
    (this.listeners[type] || []).forEach((fn) => fn(ev));
  }
}
(globalThis as any).EventSource = FakeEventSource;
(window as any).EventSource = FakeEventSource;

// Node 26+ exposes a built-in localStorage getter that is unavailable without --localstorage-file.
// Override with a clean in-memory Storage implementation for deterministic jsdom tests.
class MemoryStorage implements Storage {
  private map = new Map<string, string>();
  get length() {
    return this.map.size;
  }
  clear() {
    this.map.clear();
  }
  getItem(key: string) {
    return this.map.has(key) ? this.map.get(key)! : null;
  }
  key(index: number) {
    return Array.from(this.map.keys())[index] ?? null;
  }
  removeItem(key: string) {
    this.map.delete(key);
  }
  setItem(key: string, value: string) {
    this.map.set(String(key), String(value));
  }
}

const memoryStorage = new MemoryStorage();
Object.defineProperty(globalThis, "localStorage", { value: memoryStorage, configurable: true, writable: true });
try {
  Object.defineProperty(window, "localStorage", { value: memoryStorage, configurable: true, writable: true });
} catch {
  // already same object
}


// Deterministic IntersectionObserver mock for jsdom: treat observed elements as near-viewport.
class FakeIntersectionObserver {
  static instances: FakeIntersectionObserver[] = [];
  callback: IntersectionObserverCallback;
  elements: Set<Element> = new Set();
  constructor(cb: IntersectionObserverCallback) {
    this.callback = cb;
    FakeIntersectionObserver.instances.push(this);
  }
  observe(el: Element) {
    this.elements.add(el);
    setTimeout(() => {
      if (this.elements.has(el)) {
        this.callback(
          [{ isIntersecting: true, intersectionRatio: 1, target: el, boundingClientRect: el.getBoundingClientRect(), intersectionRect: el.getBoundingClientRect(), rootBounds: null, time: Date.now() } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver
        );
      }
    }, 0);
  }
  unobserve(el: Element) {
    this.elements.delete(el);
  }
  disconnect() {
    this.elements.clear();
  }
  takeRecords() {
    return [];
  }
}
(globalThis as any).IntersectionObserver = FakeIntersectionObserver;
(window as any).IntersectionObserver = FakeIntersectionObserver;

beforeEach(() => {
  FakeEventSource.instances = [];
  FakeIntersectionObserver.instances = [];
  memoryStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});
