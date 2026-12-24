<p align="right">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/readme-assets/logo.svg" alt="Translex logo" width="104" />
</p>

<h1 align="center">Translex</h1>

<p align="center">
  <strong>Local-first academic bilingual reading — layout intact, every page and sentence aligned.</strong><br/>
  <sub>Offline-capable on macOS · LLM + OCR dual-track translation · Human-in-the-loop proofreading</sub>
</p>

<p align="center">
  <img alt="macOS · Apple Silicon" src="docs/readme-assets/badge-platform.svg" height="22" />&nbsp; <img alt="FastAPI · Python" src="docs/readme-assets/badge-backend.svg" height="22" />&nbsp; <img alt="React 18 · TypeScript" src="docs/readme-assets/badge-frontend.svg" height="22" />&nbsp; <img alt="local-first" src="docs/readme-assets/badge-local.svg" height="22" />&nbsp; <img alt="Hy-MT3 · GLM-OCR" src="docs/readme-assets/badge-models.svg" height="22" />
</p>

<p align="center">
  <a href="#why-translex">Why Translex</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#how-it-works">Pipeline</a> ·
  <a href="#quick-start-macos">Quick Start</a> ·
  <a href="#third-party-model-api">Third-Party API</a> ·
  <a href="#shortcuts--interaction">Shortcuts</a> ·
  <a href="#privacy--data">Privacy &amp; Data</a>
</p>

<p align="center">
  <img src="docs/readme-assets/reader-bilingual.jpg" alt="Translex bilingual reader" width="96%" />
</p>

---

## Why Translex

Academic papers should not force you to choose between **accurate translation**, **faithful layout**, and **privacy**.
Translex runs a dedicated translation model and a vision OCR pipeline locally on your Mac, then writes Chinese back **onto the original PDF canvas** — right next to the original page.

- **Local-first by design.** In pure local mode, body translation and figure OCR run on-device (`llama.cpp` bound strictly to `127.0.0.1` with a per-launch random port and API key). Papers and translations never leave your machine.
- **Built for correspondence, not text blobs.** Every page on the left has its matching page on the right; every translated line is mapped back to its source sentence IDs so hover highlights land on the exact drawn text — not an approximate block.
- **Protects what must never be translated.** Display formulas, equation numbers, citations, DOIs, URLs, code, and reference entries are locked before the model ever sees the sentence — and preserved in the PDF content stream.
- **Proofreading that stays yours.** Edit any sentence, split or merge alignments, undo, or restore an earlier version. A compare-and-swap (CAS) write lock guarantees background re-translation never overwrites your manual edits.

---

## Key Features

| Capability | What you get |
|---|---|
| **1. Fully local & offline-capable** | Tencent **Hy-MT3-1.8B** (GGUF Q8_0 / Q4_K_M) via `llama.cpp` on Metal. Weights verified against official Hugging Face SHA-256. Reading and local translation work offline. |
| **2. Page-to-page correspondence** | Left original PDF page `N`, right translated page `N` — equal width, side by side, continuous vertical scrolling (no page flipping). Cursor-anchored zoom (trackpad pinch, `⌘/Ctrl/Alt + wheel`, toolbar `+/−`). |
| **3. Sentence-to-sentence alignment** | Fixed `sentence_id` + bounding box + 1:1 `alignment_groups` created at parse time. Hover without clicking to preview translation and highlight both sides; move away and it disappears. Cross-page sentences keep per-page segment refs. |
| **4. Edit, undo & history** | Click to edit with auto-save, undo, full version history restore, **restore machine translation**, sentence split/merge & reset, plus manual re-translate (defaults to keeping manual edits). |
| **5. Formulas & citations preserved** | Three-layer defense: whole-unit `preserved` (formulas, references, headers/page numbers), inline `protect_text` placeholders (`__AC0__`), and PDF **redaction islands** that remove only translatable text instructions — never drawing white boxes over formulas or vectors. |
| **6. Text inside figures translated** | Vector labels read directly from the PDF; bitmap labels detected as quadrilaterals by **RapidOCR** (CPU) and recognized box-by-box by **GLM-OCR**, then painted back in place with original background color. Model abbreviations stay intact. |
| **7. Smart library & folders** | Virtual folders, uncategorized root view, auto-extracted paper titles instead of raw filenames (e.g. `Attention Is All You Need` instead of `1706.03762v7.pdf`), search/filter/status filters, batch move, trash with undo, and a **文献库** hover quick-switcher while reading. |
| **8. Third-party model API** | Plug in any OpenAI-compatible `/v1` endpoint (LAN or remote, tested with `Hy-MT3-7B-Q4_K_M`). Enabling third-party API **automatically stops local llama.cpp** to free RAM. Reuses the exact same terminology, protection, and validation engine. |
| **9. Transparent translation pipeline** | Deterministic layout engine + protection-first prompt design + 4-factor post-validation + tiered retry of failed sentences only. Grey, calm status UX with sentence coverage visibility in row menus and Settings → Advanced. |
| **10. Multi-format export & download** | Bilingual PDF, Chinese-only PDF, English-only PDF, **layout-preserved dual-page PDF**, Word (`.docx`), and Markdown (`.md`) — with page ranges and manual edits included. Files are generated locally and downloaded directly. |

---

## Screenshots

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/sentence-hover.jpg" width="100%" alt="Sentence hover correspondence" />
      <br/><sub><b>Sentence-to-sentence hover</b> — real line-level highlights on both pages + instant translation tooltip</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/formula-preservation.jpg" width="100%" alt="Formula preservation same region" />
      <br/><sub><b>Formula preservation</b> — identical region on page 4: equations (6)(7)(8) stay pixel-identical in place</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/citation-preservation.jpg" width="100%" alt="Citation preservation same region" />
      <br/><sub><b>Citation preservation</b> — author-year and numbered citations kept verbatim alongside Chinese prose</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/figure-translation.jpg" width="100%" alt="In-figure text translation" />
      <br/><sub><b>In-figure text translated in place</b> — English framework labels (top) → Chinese in original boxes (bottom)</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/library.jpg" width="100%" alt="Library folders and auto titles" />
      <br/><sub><b>Smart library</b> — folders above uncategorized papers, extracted titles + original filenames, calm grey status</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/export-dialog-card.jpg" width="100%" alt="Multi-format export dialog" />
      <br/><sub><b>Multi-format export</b> — PDF / Word / Markdown × bilingual, Chinese-only, source-only, layout dual-page</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/edit-popover.jpg" width="100%" alt="Inline translation editing" />
      <br/><sub><b>Inline proofreading</b> — edit popover with undo, history, re-translate, split &amp; merge, auto-save</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/history-modal.jpg" width="100%" alt="Version history and restore" />
      <br/><sub><b>Version history</b> — every edit, undo, and machine restore recorded with one-click rollback</sub>
    </td>
  </tr>
</table>

---

## How It Works

Translex does **not** translate a PDF by dumping plain text and reflowing paragraphs from scratch. It binds translation to **geometry and IDs**.

<p align="center">
  <img src="docs/readme-assets/pipeline.svg" alt="Translex translation pipeline" width="100%" />
</p>

| Stage | What happens | Why correspondence holds |
|---|---|---|
| **1. Layout parsing** | Two-pass PyMuPDF extraction estimates body font size, detects running headers/footers and column gutters, orders two columns left-then-right, merges hyphenated words and cross-page sentences (`sentence_page_refs`). Blocks are classified into `paragraph`, `formula`, `reference`, `caption`, `list_item`, etc. | Each sentence gets a permanent `sentence_id` and exact line bboxes, and a default **1:1 `alignment_groups`** row — never matched by string similarity after the fact. |
| **2. Protection before LLM** | Whole units marked `preserved` bypass the LLM. Inside translatable sentences, `protect_text` claims spans by priority (code → URL → DOI → email → LaTeX → numeric refs → author-year refs) into non-nesting `__AC0__`, `__AC1__` tokens. Plain numbers stay in context and are checked numerically after translation so prose grammar is not distorted. | Citations, DOIs, URLs, and equations are structurally impossible for the model to rewrite or drop. |
| **3. Dual-track models** | **Body:** Hy-MT3 receives a user-only message (official model card style, no system prompt) with a cached ~400-token rule prefix (llama.cpp LCP prefix cache), your confirmed `glossary`, background context, and sampling `temperature=0.7, top_p=0.6, top_k=20` with JSON output constraint. **Figures:** RapidOCR `text_det` finds text quads on CPU (skipping >5% overlap with vector text to avoid double-draw), crops & upscales each quad, and GLM-OCR (`temperature=0.0`, fixed prompt) reads each box in an isolated `llama-server` process. | Text and OCR never mix up each other's roles, and two local `llama-server` processes don't fight over the same KV cache. |
| **4. Four-factor validation** | Every batch checks: ① each `__ACn__` appears **exactly once** and no `__AC` debris remains; ② source numbers survive (Decimal normalization, Chinese magnitude equivalence like `125万` ↔ `1,250,000`); ③ chemical formulas / model codes survive; ④ output is genuinely Chinese (not English pass-through). Failed sentences alone enter tiered retry (smaller batches → plain-text single-sentence direct translation). Bad output never overwrites a good previous translation. | Garbage or truncated model outputs are caught **before** entering the rendered page. |
| **5. In-place reflow & CAS lock** | PDF content stream redaction removes **only translatable text instructions** (`images=NONE, graphics=NONE`, `fill=False`) so images, vector arrows, and formula islands remain pixel-identical. Chinese is fitted onto tight consecutive original line slots (`translated_boxes` computed from non-whitespace drawn-character offsets). Writes run inside one SQLite transaction checking `is_manually_edited` and `revision`. | Hover boxes match real drawn pixels, layout never collides with formulas, and your manual proofreading always wins. |

**Tiny example (`protection.py` in action):**

```text
Source : ... shown in Figure 1, respectively (Vaswani et al., 2017) [1].
To LLM : ... shown in Figure 1, respectively __AC0__ __AC1__.
Mapping: __AC0__ = (Vaswani et al., 2017)   __AC1__ = [1]
Check  : restore_text(restored) == source tokens -> verbatim match, 0 missing placeholders
```

---

## Quick Start (macOS)

### Requirements

- **macOS** on Apple Silicon (arm64) — first-class target; `llama.cpp` runs with Metal acceleration.
- **Python 3** (3.12+ recommended; `start.sh` creates `.venv` automatically with `python3 -m venv` and installs `backend/requirements.txt`).
- **Node.js ≥ 20** and npm (used by `start.sh` to install/build the frontend automatically on first run).

### One-command start

```bash
# Foreground start (auto-prepares .venv, frontend build, environment doctor check)
./start.sh

# Background daemon mode (no browser auto-open)
./start.sh --daemon --no-browser

# Stop gracefully (saves tasks, stops local model server)
./stop.sh
```

On macOS Finder you can also double-click **`start.command`** to start and **`stop.command`** to stop.

Once started, open **`http://127.0.0.1:8787`** (if the port is busy, `start.sh` resolves a free port and prints it in the terminal/log).

### First-run onboarding & local models

On first launch the onboarding guide auto-discovers existing local model weights and `llama.cpp` binaries (including bundled `.data/` caches), or downloads official weights from Hugging Face with **SHA-256 verification**, then launches the local model and runs a **real translation self-test** before you upload a paper.

| Role | Model | Source & license | Notes |
|---|---|---|---|
| Body translation (local) | **Hy-MT3-1.8B-GGUF** (`Q8_0` ~1.91 GB or `Q4_K_M` ~1.35 GB) | [tencent/Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) · Apache-2.0 | 102-language dedicated translation model; switchable in Settings |
| Figure bitmap text OCR | **GLM-OCR-Q8_0** + `mmproj` (~0.95 GB + 0.48 GB) | [ggml-org/GLM-OCR-GGUF](https://huggingface.co/ggml-org/GLM-OCR-GGUF) · base `zai-org/GLM-OCR` MIT | Loaded on demand for figure text; auto-unloads after idle (~180 s) |
| Text box detection | **RapidOCR** (`rapidocr-onnxruntime`) | Included in `backend/requirements.txt` | CPU-only quad localization, independent of GLM-OCR |
| Local inference runtime | **llama.cpp** (`llama-server`) | Auto-provisioned `runtime/llama.cpp` | Bound to `127.0.0.1` with random port + random 32-byte API key |

### Development mode (hot reload)

```bash
# Full-stack dev (backend + Vite dev server)
npm run dev

# Frontend-only dev server against an already-running 8787 backend
npm --prefix frontend run dev -- --host localhost --port 7100
```

---

## Third-Party Model API

You can offload heavy translation to a larger model (e.g. **Hy-MT3-7B**) running on a workstation or LAN server while keeping OCR and PDF rendering local.

<p align="center">
  <img src="docs/readme-assets/third-party-api.jpg" alt="Third-party API settings" width="92%" />
</p>

1. Open **Settings → 本地模型 (Local Model)** in the left function rail.
2. Under **第三方 API 翻译 (Third-Party API Translation)**, set **翻译提供方 (Translation Provider)** to `第三方 API（自动停本地模型）` (Third-Party API — auto-stops local model).
3. Fill in:
   - **Base URL**: an OpenAI-compatible `/v1` root, e.g. `http://<your-host>:8888/v1`
   - **Model id**: e.g. `Hy-MT3-7B-Q4_K_M`
   - **API Key**: Bearer token (stored only in your local SQLite database, never echoed in plaintext in the UI)
4. Click **保存并启用 (Save & Enable)**, then **检测连接并获取模型 (Probe & Fetch Models)** and **真实翻译自检 (Run Real Translation Self-Test)**.

Quick endpoint connectivity check from terminal:

```bash
curl -X GET "http://<your-host>:8888/v1/models" \
  -H "Authorization: Bearer <YOUR_API_KEY>" \
  -H "Content-Type: application/json"
```

**Safety invariants:**

- Enabling third-party API immediately stops any running local llama translation process and prevents background workers from auto-restarting it.
- Switching back to local `llama.cpp` is one click (`切回本地 llama 模型` — Switch back to local llama).
- Third-party and local providers share **the exact same** `TranslationEngine` (glossary, protection tokens, JSON schema, and 4-factor validation).

---

## Shortcuts & Interaction

| Action | How to do it |
|---|---|
| Preview translation of a sentence | Hover over it (no click required); move pointer away to dismiss |
| Edit / copy behavior by mode | **Edit mode** (default): click sentence to edit; **Reading mode** (`退出编辑模式`): drag-select text to copy, click hyperlinks, click right-page sentence to copy translation |
| Zoom at cursor position | Trackpad pinch, `⌘` / `Ctrl` / `Alt` + mouse wheel, or toolbar `+` / `−` (anchors at the exact page & side under your cursor — both left PDF and right translated page) |
| Fit width / 100% | Toolbar **适应宽度** or `⌘/Ctrl + 0` |
| Focus global search (library) | `/` |
| Search inside reader | `⌘/Ctrl + F` |
| Discard unsaved popover edits | `Esc` |
| Open document details | Double-click a library row (or row action menu → 文献详情与阅读记录) |
| See translated page counts & retry failed pages | Row action menu `⋯` → 已翻译 X/Y 页 / 重试失败页 |

**Calm status rules (by design):**
- Sentence coverage `≥ 90%` (or user-confirmed `< 90%`) displays a quiet grey **已完成**.
- Coverage `< 90%` unconfirmed displays a quiet grey **待确认** badge you can click to accept. Failure reasons and logs live in **Settings → 高级 (Advanced)** — never loud red row banners.
- Page progress bars appear **only while translating**; exact page counts live in the row's `⋯` menu.

## Project Structure

```text
.
├── backend/                     # FastAPI backend (Python)
│   ├── app/
│   │   ├── api/                 # HTTP routes: core library, reader, system/model/data
│   │   ├── services/            # Core engine: parser, protection, translator, layout, OCR, export, data
│   │   ├── schema.sql, db.py    # SQLite schema & transactional access
│   │   ├── config.py, events.py # Data-dir pointer config & SSE broker
│   │   └── main.py, asgi.py     # App assembly & ASGI entrypoint
│   └── requirements.txt         # Backend runtime dependencies
├── frontend/                    # React 18 + TypeScript + Vite + Tailwind
│   ├── src/
│   │   ├── pages/               # LibraryPage, ReaderPage, SettingsPage
│   │   ├── components/          # Shell, reader/*, ui/*, dialogs & drawers
│   │   └── context/ hooks/ lib/ # Global state, sentence editor, API & alignment helpers
│   └── dist/                    # Production build served by backend (generated on build)
├── scripts/                     # start.sh, stop.sh, doctor.py, instance_query.py, dev.mjs
├── docs/                        # User guide, install, architecture, licenses & README assets
│   └── readme-assets/           # Local SVG diagrams & screenshots used by README
├── start.sh / stop.sh           # Thin wrappers to scripts/
├── start.command / stop.command # Double-click macOS Finder launchers
└── package.json                 # Root command shortcuts
```

---

## Privacy & Data

| Item | Location & behavior |
|---|---|
| Data location pointer | `~/.academic-translator/data-location.json` (or `ACADEMIC_TRANSLATOR_POINTER_FILE` override). Default data dir: `~/Library/Application Support/AcademicTranslator` unless migrated. |
| Your documents & database | Inside your active data directory: `academic_translator.db`, `pdfs/`, `backups/`, `exports/`, `cache/`, `logs/` — all on local disk. |
| Safe data migration | **Settings → 数据管理 (Data Management)** performs copy → SHA-256 & SQLite verification → atomic pointer switch. The old directory is kept intact by default (optional cleanup moves it to the macOS Trash, never hard-deletes). |
| Pure local mode network behavior | `llama-server` binds strictly to `127.0.0.1` with random API key. Network is used only to download models on demand (with SHA-256 verification). |
| Third-party API mode network behavior | Sentence text (with protection tokens and your glossary) is sent **to the third-party endpoint you configure** for translation. Use pure local mode when working on strictly confidential manuscripts. |

---

## Documentation & Licenses

- [User Guide](docs/USER_GUIDE.md) · [Architecture](docs/ARCHITECTURE.md) · [Installation](docs/INSTALL.md) · [Third-Party Licenses](docs/THIRD_PARTY_LICENSES.md)
- Model weights: **Hy-MT3** (`tencent/Hy-MT3-1.8B`) is Apache-2.0; **GLM-OCR** base (`zai-org/GLM-OCR`) is MIT — see `docs/THIRD_PARTY_LICENSES.md` and respective Hugging Face model cards for full terms.
