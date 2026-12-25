<p align="right">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/readme-assets/logo.svg" alt="Translex logo" width="92" />
</p>

<h1 align="center">Translex</h1>

<p align="center">
  <strong>Local-first academic bilingual reading — native PDFKit speed or browser convenience, every page and sentence aligned.</strong><br/>
  <sub>OPUS-MT local NMT · PLaMo 3 / Hy-MT3 LLMs · Third-party OpenAI API · Optional on-demand OCR · Layout &amp; citations preserved</sub>
</p>

<p align="center">
  <img alt="macOS · arm64 &amp; x86_64" src="docs/readme-assets/badge-platform.svg" height="22" />&nbsp;
  <img alt="React 18 · TypeScript" src="docs/readme-assets/badge-frontend.svg" height="22" />&nbsp;
  <img alt="Local-first" src="docs/readme-assets/badge-local.svg" height="22" />&nbsp;
  <img alt="OPUS-MT · PLaMo · Hy-MT3" src="docs/readme-assets/badge-models.svg" height="22" />
</p>

<p align="center">
  <a href="#why-translex">Why</a> ·
  <a href="#two-clients-at-a-glance">Clients</a> ·
  <a href="#key-features">Features</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#how-it-works">Pipeline</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#usage-settings--api">Usage</a> ·
  <a href="#privacy--license">License</a>
</p>

<p align="center">
  <img src="docs/readme-assets/reader-bilingual.jpg" alt="Translex bilingual reader" width="96%" />
</p>

---

## Why Translex

- **Fast by default, deep when you want it.** Default translation is **OPUS-MT on CTranslate2 (int8)** (~80 MB, pure CPU, zero `llama-server`). Switch anytime to **PLaMo 3 0.8B** / **Hy-MT3 1.8B** on `llama.cpp`, or any **OpenAI-compatible API**.
- **Page-to-page &amp; sentence-to-sentence.** Page `N` matches page `N` in continuous scrolling. Hover (no click) highlights exact source/translated lines via permanent `sentence_id` + bbox bindings.
- **Protects formulas, citations &amp; layout.** Protected spans stay verbatim and are preserved as vector PDF content — never covered by white boxes, never reflowing your paper into text blobs.
- **Your edits always win.** Auto-save, undo, version rollback, split/merge, and CAS (`is_manually_edited` + `revision`) transactions that background jobs can never overwrite.

---

## Two Clients at a Glance

| | **Native macOS App** (`native-macos/`) | **Browser Version** (`./start.sh`) |
|---|---|---|
| Stack &amp; rendering | SwiftUI + AppKit + PDFKit vector pages; multi-document tabs | React 18 + TypeScript + Tailwind; original PDF + positioned text |
| Install | Lightweight `.app` / `.dmg` with embedded Python 3.12 — **nothing to preinstall** | `./start.sh` auto-prepares `.venv` &amp; frontend (domestic PyPI mirrors first) |
| Settings | **Identical 6 tabs** (5 on Intel) | **Identical 6 tabs** (5 on Intel) |
| Support matrix | **Apple Silicon**: all features · **Intel**: NMT + third-party API only (no llama/OCR anywhere) | Same routes; shared data-directory pointer |

Both share the same engine and database, and can reuse one already-running local backend sidecar on the same data directory.

---

## Key Features

| # | Feature | Summary |
|---|---|---|
| 1 | **Local-first &amp; private** | OPUS-MT runs in-process on CPU; optional `llama.cpp` binds strictly to `127.0.0.1` with random API key. Domestic-first mirrors + pinned SHA-256 downloads. |
| 2 | **Page alignment** | Side-by-side equal-width pages, continuous scroll, cursor-anchored zoom (pinch / `⌘`+wheel / `+`/`−`). |
| 3 | **Sentence alignment** | 1:1 `alignment_groups` + line boxes; hover to preview, click to edit, cross-page segment tracking. |
| 4 | **Proofreading** | Edit popover with undo, history restore, restore-machine, split/merge, non-blocking re-translate. |
| 5 | **Formulas &amp; citations kept** | Whole-unit `preserved` + literal protection + redaction islands that only remove translatable text. |
| 6 | **In-figure text** | Vector labels translated directly without OCR on all routes; optional GLM-OCR off by default &amp; per-route switch. |
| 7 | **Library &amp; trash** | Folders, auto-extracted titles, filters, undo, visible **恢复 / 彻底删除** buttons in native Trash rows. |
| 8 | **Third-party API** | Dedicated **第三方 API** tab; non-destructive probe, auto-release of local llama on enable. |
| 9 | **Calm grey status** | `≥90%` coverage → grey 已完成, `<90%` → grey 待确认; reasons in **设置 → 高级**, page counts in `⋯` menu. |
| 10 | **Multi-format export** | Bilingual / ZH / EN PDF, dual-page layout PDF, `.docx`, `.md` — page ranges &amp; manual edits included. |

---

## Screenshots

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/sentence-hover.jpg" width="100%" alt="Sentence hover" />
      <br/><sub><b>Sentence hover</b> — line-level highlights on both sides + translation tooltip</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/formula-preservation.jpg" width="100%" alt="Formula preservation" />
      <br/><sub><b>Formula preservation</b> — equations stay pixel-identical in place</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/figure-translation.jpg" width="100%" alt="In-figure translation" />
      <br/><sub><b>In-figure labels translated in place</b> — arrows and boxes untouched</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/library.jpg" width="100%" alt="Library" />
      <br/><sub><b>Smart library</b> — folders, real paper titles, calm grey status</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="native-macos/docs/screenshots/native-reader-multitab.jpg" width="100%" alt="Native PDFKit reader" />
      <br/><sub><b>Native PDFKit reader</b> — vector pages &amp; multi-document tabs</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/edit-popover.jpg" width="100%" alt="Edit popover" />
      <br/><sub><b>Inline proofreading</b> — undo, history, re-translate, split &amp; merge</sub>
    </td>
  </tr>
</table>

---

## How It Works

<p align="center">
  <img src="docs/readme-assets/pipeline.svg" alt="Translex translation pipeline" width="100%" />
</p>

Translex binds translation to **geometry and fixed sentence IDs**: **layout parsing → literal protection → three translation routes (OPUS-MT / local LLM / third-party API) → 4-factor validation &amp; retry of only failed sentences → vector PDF reflow with CAS locks**.

Full parser, model-layer, validation, layout and database design: [Architecture](docs/ARCHITECTURE.md).

---

## Quick Start

**Requirements:** macOS 14+. Browser source build needs Python 3.12+ and Node.js ≥ 20. Embedded native app needs no preinstalled Python/backend/database.

**Native macOS App — build lightweight app with embedded runtime:**

```bash
# Apple Silicon (.app output: native-macos/dist/Translex.app)
./native-macos/scripts/build_app.sh --bundle-runtime --out dist
```

**Browser Version (macOS):**

```bash
./start.sh                 # foreground, auto-builds & opens browser at http://127.0.0.1:8787
./start.sh --daemon --no-browser
./stop.sh                  # graceful stop
```

**Models &amp; mirrors in one glance:** default OPUS-MT (~80 MB, hf-mirror first); default llama LLM PLaMo 3 0.8B (~0.57 GB); optional Hy-MT3, third-party API, or on-demand GLM-OCR (off by default, non-Intel only). Weights never enter Git; downloads use domestic-first mirrors with pinned SHA-256 checks.

Full build/DMG/signing commands, data directory rules and model specifications: [Installation](docs/INSTALL.md).

---

## Usage, Settings &amp; API

- **Library &amp; reader:** folders with auto paper titles; hover previews translation, click edits; **退出编辑模式** lets you select original text and click PDF links; Trash rows support restore and confirmed permanent deletion.
- **Settings (identical 6 tabs, 5 on Intel):** **本地机翻、本地大模型（仅非 Intel）、第三方 API、翻译偏好、数据与存储、高级**. Each route has its **own independent OCR switch** under collapsed **高级设置**. Switching provider shows a shared release dialog (**取消 / 保留运行并切换 / 释放并切换**) so you choose whether to stop unused model processes.
- **Third-party OpenAI-compatible API** (fill in **第三方 API** tab, click **保存并启用**; **检测连接并获取模型** tests connectivity without switching provider; API keys stored only in local SQLite):

<p align="center">
  <img src="docs/readme-assets/third-party-api.jpg" alt="Third-party API settings" width="80%" />
</p>

UI walkthroughs, shortcuts, Trash rules and settings details: [User Guide](docs/USER_GUIDE.md).

---

## Testing

```bash
npm run test:backend    # pytest (backend/tests)
npm run test:frontend   # Vitest (frontend/src/test)
npm test                # backend + frontend
npm run test:native     # Swift suites & isolated sidecar E2E (native-macos/Tests)
```

Tests use isolated temp data directories and mock/scripted providers (never touching your library or downloading multi-GB models). Native tests require Xcode/CLT and the repo `.venv`. Frontend type-check and production build: `npm run build`.

---

## Privacy &amp; License

- **Local data:** PDFs, SQLite database, models and backups live in your active data directory (pointer `~/.academic-translator/data-location.json`). **设置 → 数据与存储** handles verified backups and safe migration (never hard-deletes old directories).
- **Network &amp; keys:** local routes never send text out; **third-party API** sends protected sentence text to your configured endpoint. API keys are stored **only in local SQLite**.
- **License:** [AGPL-3.0](LICENSE) (Copyright (c) 2026 zzx211; PyMuPDF is AGPL-3.0/commercial). Model weights and bundled CJK font follow their own terms: [Third-Party Licenses](docs/THIRD_PARTY_LICENSES.md).
