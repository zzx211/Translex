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
  <a href="#why-translex">Why Translex</a> ·
  <a href="#key-features">Features</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#how-it-works">Pipeline</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#third-party-api">Third-Party API</a> ·
  <a href="#testing--quality">Testing</a> ·
  <a href="#privacy--license">License</a>
</p>

<p align="center">
  <img src="docs/readme-assets/reader-bilingual.jpg" alt="Translex bilingual reader" width="96%" />
</p>

---

## Why Translex

- **Fast by default, deep when you want it.** Default translation is **OPUS-MT on CTranslate2 (int8)** (~80 MB, pure CPU, zero `llama-server`). Switch anytime to **PLaMo 3 0.8B** / **Hy-MT3 1.8B** on `llama.cpp`, or any **OpenAI-compatible API**.
- **Page-to-page &amp; sentence-to-sentence.** Page `N` matches page `N` in continuous scrolling. Hover (no click) highlights exact source/translated lines via permanent `sentence_id` + bbox bindings.
- **Protects formulas, citations &amp; layout.** Protected spans are kept verbatim and preserved as vector PDF content — never covered by white boxes, never reflowing your paper into text blobs.
- **Your edits always win.** Auto-save, undo, version rollback, split/merge, and CAS (`is_manually_edited` + `revision`) transactions that background jobs can never overwrite.

---

## Two Clients at a Glance

| | **Native macOS App** (`native-macos/`) | **Browser Version** (`./start.sh`) |
|---|---|---|
| Stack &amp; rendering | SwiftUI + AppKit + PDFKit vector pages; multi-document tabs | React 18 + TypeScript + Tailwind; original PDF + positioned text |
| Install | Lightweight `.app` / `.dmg` with embedded Python 3.12 — **nothing to preinstall** | `./start.sh` auto-prepares `.venv` &amp; frontend (domestic PyPI mirrors first) |
| Settings | **Identical 6 tabs** (5 on Intel) | **Identical 6 tabs** (5 on Intel) |
| Support matrix | **Apple Silicon**: all features · **Intel**: NMT + third-party API only (no llama/OCR anywhere) | Same routes; shared data-directory pointer |

Both share the same engine and database, and can **share one running backend sidecar** on the same data directory (details in [Installation](docs/INSTALL.md)).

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

Translex binds translation to **geometry and fixed IDs**, not plain-text reflow: **layout parsing &amp; sentence IDs → literal protection → three translation routes (OPUS-MT / local LLM / third-party API) → 4-factor post-validation &amp; retry of only failed sentences → in-place vector PDF reflow with CAS locks**.

Full 5-stage pipeline table, protection example and module breakdown: **[翻译工作流五阶段概览](docs/ARCHITECTURE.md#翻译工作流五阶段概览)** · **[项目目录结构](docs/ARCHITECTURE.md#10-项目目录结构开源软件分发内容)**

---

## Quick Start

> **从旧版本升级 / Upgrading?** Default route is now OPUS-MT, glossary was removed (CSV auto-backed up), settings are 6 tabs, and OCR is opt-in (default off). Read **[升级注意事项 (Upgrade Notes)](docs/INSTALL.md#从旧版本升级注意)** first.

**Requirements:** macOS 14+. Browser build from source needs Python 3.12+ and Node.js ≥ 20. Native embedded app needs no preinstalled Python/backend/database for end users.

**Option A — Native macOS App (build lightweight app):**

```bash
# Apple Silicon (.app output: native-macos/dist/Translex.app)
./native-macos/scripts/build_app.sh --bundle-runtime --out dist
# Or open native-macos/Translex.xcodeproj in Xcode (dev build uses repo .venv).
```

DMG packaging, Intel cross-build, signing/notarization and the `xattr -dr com.apple.quarantine` step for other Macs: **[DMG 打包与跨机运行](docs/INSTALL.md#原生安装包构建dmg-打包与跨机运行)**.

**Option B — Browser Version (macOS):**

```bash
./start.sh                 # foreground, auto-builds & opens browser at http://127.0.0.1:8787
./start.sh --daemon --no-browser
./stop.sh                  # graceful stop
```

Also double-click `start.command` / `stop.command` in Finder. Details &amp; troubleshooting: [Installation Guide](docs/INSTALL.md) · [User Guide](docs/USER_GUIDE.md).

### Models &amp; Mirrors (summary)

- **Default:** OPUS-MT CT2 int8 (~80 MB, Apache-2.0, hf-mirror first). **Local LLM default:** PLaMo 3 0.8B Q4_K_M (~0.57 GB, PLaMo Community License, ModelScope → hf-mirror → HF). **Optional:** Hy-MT3 1.8B Q8/Q4, third-party OpenAI API, on-demand GLM-OCR (~1.43 GB, off by default, non-Intel only).
- Model weights are **never committed to Git**; download with pinned SHA-256 into `<data_dir>/models/` and `runtime/`.
- Full specs, licenses and exact storage directories for manual reuse: **[模型规格与存储目录](docs/INSTALL.md#模型规格许可证与存储目录)** · [模型许可证](docs/THIRD_PARTY_LICENSES.md).

---

## Settings &amp; Interaction (Overview)

Native and browser settings share the **same 6 tabs** in the same order: **本地机翻、本地大模型（仅非 Intel）、第三方 API、翻译偏好、数据与存储、高级**.
Each route has its **own independent OCR switch** under collapsed **高级设置**. Switching routes pops the shared release dialog (**取消 / 保留运行并切换 / 释放并切换**) with independent `auto_stop_llama` handling.

- Full per-tab fields &amp; release dialog rules: **[设置说明](docs/USER_GUIDE.md#三设置settings)** · [模型文件存放位置](docs/USER_GUIDE.md#模型文件存放位置与查找规则)
- Hover, zoom, shortcuts, Trash permanent delete &amp; calm status rules: **[快捷键与交互速查](docs/USER_GUIDE.md#浏览器快捷键与交互速查)** · [文献库与回收站](docs/USER_GUIDE.md#4-文献操作详情与回收站)

---

## Third-Party API

<p align="center">
  <img src="docs/readme-assets/third-party-api.jpg" alt="Third-party API settings" width="80%" />
</p>

1. Open **Settings → 第三方 API**, fill **Base URL**, **model id**, and **API Key** (stored only in local SQLite, never echoed in plaintext).
2. Click **保存并启用** to switch to it (auto-stops local llama), or **检测连接并获取模型** to test connectivity **without switching provider**.
3. Click **真实翻译自检** for a real sample translation. To switch back: **本地机翻 → 设为默认机翻** or **本地大模型 → 改用本地大模型**.

Safety rules, key clearing and terminal `curl` connectivity check: **[第三方 API 接入与排查](docs/USER_GUIDE.md#第三方-api-接入与排查)**.

---

## Testing &amp; Quality

```bash
npm run test:backend    # pytest (backend/tests)
npm run test:frontend   # Vitest (frontend/src/test)
npm test                # backend + frontend
npm run test:native     # Swift suites & isolated sidecar E2E (native-macos/Tests)
```

Tests use isolated temp data directories and mock/scripted providers (never touching your library or downloading multi-GB models). Native tests require Xcode/CLT and the repo `.venv`. Legacy browser E2E scripts are **not included** in the open-source software distribution. Type-check &amp; build frontend with `npm run build`.

---

## Project Layout (top level)

```text
backend/        # FastAPI backend engine & pytest tests
frontend/       # React browser client & Vitest tests
native-macos/   # Native SwiftUI + PDFKit client, build scripts & Swift tests
scripts/        # start/stop, doctor check, dev server & dev font generator
docs/           # User guide, installation, architecture, third-party licenses & assets
package.json    # Root shortcuts (with start.sh / start.command launchers)
```

Module-level details: **[详细目录与模块职责](docs/ARCHITECTURE.md#10-项目目录结构开源软件分发内容)**.

---

## Privacy &amp; License

- **Local data:** documents, SQLite DB, models and backups live in your active data directory (pointer `~/.academic-translator/data-location.json`, default `~/Library/Application Support/AcademicTranslator` unless migrated). **Settings → 数据与存储** handles backups &amp; safe verified migration (never hard-deletes old dirs).
- **Network boundaries:** local routes never send text out (`llama-server` binds `127.0.0.1` with random key). **Third-party API** sends protected sentence text to your configured endpoint. API keys are stored **only in local SQLite**.
- **License:** [AGPL-3.0](LICENSE) (Copyright (c) 2026 zzx211; PyMuPDF is AGPL-3.0/commercial). Model weights follow their own licenses (OPUS-MT/Hy-MT3 Apache-2.0, GLM-OCR MIT, **PLaMo 3 PLaMo Community License**). Bundled `cjk_fast_base.ttf` is pre-subset from macOS STHeiti — check font terms before commercial binary redistribution. Full details: **[第三方许可证](docs/THIRD_PARTY_LICENSES.md)**.
