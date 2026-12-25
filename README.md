<p align="right">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/readme-assets/logo.svg" alt="Translex logo" width="96" />
</p>

<h1 align="center">Translex</h1>

<p align="center">
  <strong>Local-first academic bilingual reading — native PDFKit speed or browser convenience, every page and sentence aligned.</strong><br/>
  <sub>OPUS-MT fast local NMT · PLaMo 3 / Hy-MT3 academic LLMs · Third-party OpenAI API · Optional on-demand OCR · Layout &amp; citations preserved</sub>
</p>

<p align="center">
  <img alt="macOS · arm64 &amp; x86_64" src="docs/readme-assets/badge-platform.svg" height="22" />&nbsp;
  <img alt="React 18 · TypeScript" src="docs/readme-assets/badge-frontend.svg" height="22" />&nbsp;
  <img alt="Local-first" src="docs/readme-assets/badge-local.svg" height="22" />&nbsp;
  <img alt="OPUS-MT · PLaMo · Hy-MT3" src="docs/readme-assets/badge-models.svg" height="22" />
</p>

<p align="center">
  <a href="#why-translex">Why Translex</a> ·
  <a href="#two-ways-to-use">Clients</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#how-it-works">Pipeline</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#settings-identical-across-native--browser">Settings</a> ·
  <a href="#third-party-model-api">Third-Party API</a> ·
  <a href="#privacy--license">Privacy &amp; License</a>
</p>

<p align="center">
  <img src="docs/readme-assets/reader-bilingual.jpg" alt="Translex bilingual reader" width="96%" />
</p>

---

## Why Translex

Academic papers should not force you to choose between **translation quality**, **faithful layout**, and **privacy**.
Translex parses PDFs with geometry + fixed `sentence_id` bindings and paints Chinese **onto the original PDF page coordinates** — side by side with the untouched original page.

- **Fast by default, deep when you want it.** Out of the box, translation uses **OPUS-MT on CTranslate2 (int8)** — an ~80 MB pure-CPU model that runs locally with **zero `llama-server` process**. Switch to **PLaMo 3 Translate 0.8B** or **Hy-MT3 1.8B** on `llama.cpp`, or any **OpenAI-compatible third-party API**, whenever you want richer phrasing.
- **Page-to-page &amp; sentence-to-sentence.** Page `N` on the left always corresponds to page `N` on the right in continuous vertical scrolling. Every line has a permanent `sentence_id` and bounding box, so hovering (without clicking) highlights the exact source and translated lines.
- **Protects what must not be translated.** Formulas, equation numbers, numeric/author-year citations, DOIs, URLs, code identifiers and reference lists are protected before inference and preserved as vector PDF content — never covered with white boxes.
- **Proofreading that stays yours.** Edit with auto-save, undo, version history rollback, machine-translation restore, and split/merge. A compare-and-swap (`is_manually_edited` + `revision`) transaction guard guarantees background jobs never overwrite your edits.

---

## Two Ways to Use

| | **Native macOS App** (`native-macos/`) | **Browser Version** (`./start.sh`) |
|---|---|---|
| Stack | SwiftUI + AppKit + PDFKit + embedded Python sidecar | React 18 + TypeScript + Tailwind + FastAPI |
| Rendering | Both pages are **vector PDFs drawn by PDFKit** (razor-sharp at any zoom, ~0.45 ms document open) | Original PDF pages + vector-positioned text overlays |
| Multi-tasking | **Multi-tab documents** with pin / close / overflow menu, hover on 文献库 to quick-switch | Library navigation & quick switcher, SSE live progress and translations |
| Settings | **Identical 6-tab settings** (5 on Intel) | **Identical 6-tab settings** (5 on Intel) |
| Delivery | Build a lightweight `.app` / `.dmg` with embedded Python 3.12 — **no Python, backend or database install needed by end users** | `./start.sh` auto-creates `.venv`, installs deps (domestic PyPI mirrors first) and builds frontend |

Both share the **exact same** Python translation engine, SQLite database format, protection rules, data-directory pointer and backup/migration pipeline. They also resolve the **same data directory** via `~/.academic-translator/data-location.json` and can **share one running backend sidecar** on that data directory (discovered via `instance-info.json`): if a healthy backend is already running, the native app attaches to it rather than starting a duplicate backend.

---

## Key Features

| Capability | What you get |
|---|---|
| **1. Fully local by default** | Default **CTranslate2 + OPUS-MT** local NMT runs entirely on CPU (int8). Optional local LLMs run via `llama.cpp` bound strictly to `127.0.0.1` with random port and per-launch API key. Weights &amp; runtimes download on demand (**ModelScope / hf-mirror / gh-proxy / Aliyun PyPI mirrors first, official sources fallback**, with pinned SHA-256 verification) and are **never bundled into the Git repo**. |
| **2. Page-to-page correspondence** | Left original page `N`, right translated page `N` — equal width, side by side, continuous vertical scrolling (no page flipping). Cursor-anchored zoom from your pointer position (trackpad pinch, `⌘/Ctrl/Alt + wheel`, toolbar `+/−`). |
| **3. Sentence-to-sentence alignment** | Fixed `sentence_id` + line bboxes + 1:1 `alignment_groups` created at parse time. Hover without clicking to highlight both sides and show translation tooltip; click to edit (or enable Reading mode to copy text and click hyperlinks). Cross-page sentences keep per-page segment refs. |
| **4. Edit, undo &amp; history** | Edit with auto-save / save-and-close, undo, full version history restore, **restore machine translation**, split/merge alignments, and non-blocking background re-translation that never overwrites manual edits. |
| **5. Formulas &amp; citations preserved** | Whole-unit `preserved` (display formulas, reference entries) + inline literal protection (`__AC0__` tokens for LLM routes, segment-level literal spans for OPUS-MT) + PDF **redaction islands** that remove only translatable text instructions (`images=NONE, graphics=NONE`, `fill=False`). |
| **6. Text inside figures** | Native **vector labels** are read straight from PDF text runs and translated in place on **all routes without OCR**. Optional **GLM-OCR** bitmap recognition is **off by default**, downloaded on demand, and controlled **independently per route** (`本地机翻` / `本地大模型` / `第三方 API` → collapsed **高级设置**). Never available on Intel builds. |
| **7. Smart library &amp; folders** | Virtual folders, uncategorized root view, extracted paper titles instead of raw filenames (e.g. `Attention Is All You Need` instead of `1706.03762v7.pdf`), search/status/sort filters, batch move, trash with undo, hover-on-`文献库` quick switcher, and visible **恢复 / 彻底删除** buttons on native Trash rows (irreversible-delete confirmation before removing local PDF, translations and edit history). |
| **8. Third-party model API** | Any OpenAI-compatible `/v1` endpoint (LAN or remote). Dedicated **第三方 API** settings tab with **保存并启用**, non-destructive **检测连接并获取模型** (never switches provider implicitly), and **真实翻译自检**. Enabling external API releases local `llama.cpp` to free RAM. |
| **9. Transparent workflow &amp; calm status** | Sentence coverage `≥90%` (or user-confirmed `<90%`) shows quiet grey **已完成**; `<90%` unconfirmed shows grey **待确认**. Reasons and logs live in **Settings → 高级** — no loud red banners. Exact page counts live in each row's `⋯` secondary menu, with failed-page retry there too. |
| **10. Multi-format export** | Bilingual PDF, Chinese-only PDF, English-only PDF, **layout-preserved dual-page vector PDF**, Word (`.docx`), and Markdown (`.md`) — page ranges supported, manual edits included, generated locally. |

---

## Screenshots

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/sentence-hover.jpg" width="100%" alt="Sentence hover correspondence" />
      <br/><sub><b>Sentence-to-sentence hover</b> — real line-level highlights on both pages + instant translation tooltip</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/formula-preservation.jpg" width="100%" alt="Formula preservation" />
      <br/><sub><b>Formula preservation</b> — equations (6)(7)(8) stay pixel-identical in place next to Chinese prose</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/citation-preservation.jpg" width="100%" alt="Citation preservation" />
      <br/><sub><b>Citation preservation</b> — author-year and numbered citations kept verbatim</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/figure-translation.jpg" width="100%" alt="In-figure text translation" />
      <br/><sub><b>In-figure labels translated in place</b> — painted back into original boxes, arrows and lines untouched</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/library.jpg" width="100%" alt="Library folders and auto titles" />
      <br/><sub><b>Smart library</b> — folders above uncategorized papers, extracted titles + calm grey status</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/edit-popover.jpg" width="100%" alt="Inline translation editing" />
      <br/><sub><b>Inline proofreading</b> — edit popover with undo, history, re-translate, split &amp; merge</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="native-macos/docs/screenshots/native-reader-multitab.jpg" width="100%" alt="Native multi-tab PDFKit reader" />
      <br/><sub><b>Native PDFKit multi-tab reader</b> — vector pages, cursor-anchored zoom, multi-document tabs</sub>
    </td>
    <td width="50%" align="center">
      <img src="native-macos/docs/screenshots/native-library.jpg" width="100%" alt="Native library" />
      <br/><sub><b>Native library</b> — folder classification, auto paper titles, capsule counts</sub>
    </td>
  </tr>
</table>

---

## How It Works

Translex does **not** dump plain text and reflow paragraphs from scratch. It binds translation to **geometry and IDs**.

<p align="center">
  <img src="docs/readme-assets/pipeline.svg" alt="Translex translation pipeline" width="100%" />
</p>

| Stage | What happens | Why correspondence holds |
|---|---|---|
| **1. Layout parsing** | Two-pass PyMuPDF extraction estimates body font size, detects running headers/footers and column gutters, orders two columns left-then-right, merges hyphenated words and cross-page sentences (`sentence_page_refs`). Blocks are classified into `paragraph`, `formula`, `reference`, `caption`, `list_item`, etc. | Each sentence gets a permanent `sentence_id` and exact line bboxes plus a **1:1 `alignment_groups`** row — never matched by string similarity after the fact. |
| **2. Protection before inference** | Whole units marked `preserved` (formulas, references, header/footer) bypass translation when `preserve_references` applies. Protected spans cover code, URLs, DOIs, emails, LaTeX and citation tags. Plain numbers stay in context and are checked numerically after translation so grammar stays natural. | Citations, DOIs, URLs, formulas and reference lists are never rewritten into broken model prose. |
| **3. Three translation routes, one pipeline** | **OPUS-MT (default):** `segment_text_for_nmt` hard-splits protected literal spans out and translates only prose pieces with CTranslate2 int8 on CPU (`beam_size` 1/2/4), then rejoins literals verbatim. **Local LLM (`llama_cpp`):** PLaMo uses official PFML3 prompt formatting via direct completions (`temperature=0`, tight `max_tokens`, literal pre-cleaning &amp; validation, tuned concurrency) or Hy-MT3 with rule-prefix + JSON batch output (`temperature`/`top_p` tuned, 4-slot concurrency for PLaMo, 2-slot option for Hy-MT3). **Third-party API:** OpenAI-compatible chat completions via `httpx`. | Routes never interfere with each other's OCR flags or resident processes; switching between them is atomic and explicit. |
| **4. Validation &amp; tiered retry** | Every batch checks: protected literals/placeholders appear exactly once with no debris; source numbers survive (Decimal normalization, Chinese magnitude equivalence like `125万` ↔ `1,250,000`); chemical formulas / model codes survive; output is genuinely Chinese (no English pass-through). Only failed sentences enter tiered retry (smaller batches → plain-text single-sentence fallback). Bad output never overwrites a good previous translation. | Truncated, hallucinated, missing-number or English-echo outputs are caught **before** reaching the rendered page. |
| **5. In-place reflow &amp; CAS lock** | PDF content-stream redaction removes **only translatable text instructions** so images, vector arrows and formula islands stay pixel-identical. Chinese is fitted onto tight original line slots with zero overlap checks; `translated_boxes` come from real drawn non-whitespace glyph offsets. Writes run inside one SQLite transaction checking `is_manually_edited` and `revision`. | Hover boxes match real drawn pixels, layout never collides with formulas, and your manual proofreading always wins. |

**Literal protection example (`protection.py` / NMT literal segmentation):**

```text
Source : ... shown in Figure 1, respectively (Vaswani et al., 2017) [1] via https://arxiv.org/abs/1706.03762.
LLM   : ... shown in Figure 1, respectively __AC0__ __AC1__ via __AC2__.   (OPUS-MT: literals split out directly, only prose sent)
Check : placeholders / literal spans restored verbatim -> 0 missing, numbers & DOI intact
```

---

## Quick Start

### Upgrading from an older build

If you used an earlier build of this project, note these intentional breaking changes:

- **Default translation route is now OPUS-MT (`ct2_nmt`)**: ~80 MB CTranslate2 int8 CPU inference, no `llama-server` needed. In the **本地大模型** route, **PLaMo 3 0.8B** is the default local model (`Hy-MT3 1.8B Q8_0` remains selectable).
- **Glossary / terminology-table feature was removed**: on first launch, any legacy `glossary_terms` table rows are exported to a CSV under `<data_dir>/backups/glossary_terms_removed_backup_*.csv` before dropping the table. Your translations and manual edits are never touched.
- **Settings were unified to 6 tabs** (5 on Intel): old **本地模型** is now split into **本地机翻**, **本地大模型** and **第三方 API**; old **数据管理** is now **数据与存储**. In the browser client, theme and hover-highlight controls moved from settings into the reader toolbar **显示** menu. Style (`academic`/`natural`) and font-size/line-height sliders were removed.
- **OCR is now opt-in and default off on all three routes**: earlier auto-OCR behavior is disabled by default. Enable OCR independently inside each route's collapsed **高级设置** if you want bitmap label recognition; native vector labels never need OCR.

### Option A — Native macOS App (SwiftUI + PDFKit)

- **Apple Silicon (`arm64`)** full package and **Intel (`x86_64`)** package are supported.
  - **Apple Silicon**: OPUS-MT NMT + local `llama.cpp` LLMs + third-party API + optional GLM-OCR.
  - **Intel**: OPUS-MT NMT + third-party API only. Local `llama.cpp` and OCR are **neither bundled nor shown anywhere in the UI**.
- **Build a self-contained lightweight `.app` (download &amp; double-click ready, embeds standalone Python 3.12 + backend, no model weights bundled):**

  ```bash
  # Apple Silicon lightweight release bundle (output: native-macos/dist/Translex.app)
  ./native-macos/scripts/build_app.sh --bundle-runtime --out dist

  # Intel x86_64 lightweight release bundle (output: native-macos/dist-intel/Translex.app)
  ./native-macos/scripts/build_app.sh --bundle-runtime --arch x86_64 --out dist-intel
  ```

  `build_app.sh` compiles Swift with `swiftc` (Xcode or Command Line Tools, macOS 14+ deployment target), embeds a relocatable Python 3.12 runtime and installs backend wheels (Aliyun → Tsinghua → PyPI mirror order), ad-hoc signs the bundle, and strips `__pycache__`.
- **Create DMGs** from the built bundles:

  ```bash
  hdiutil create -volname "Translex" -srcfolder native-macos/dist/Translex.app -ov -format UDZO native-macos/dist/Translex-arm64.dmg
  hdiutil create -volname "Translex" -srcfolder native-macos/dist-intel/Translex.app -ov -format UDZO native-macos/dist-intel/Translex-Intel-x86_64.dmg
  ```

- **Xcode project**: open `native-macos/Translex.xcodeproj` and press Run. When launched from a non-embedded build, `SidecarManager` automatically locates the repo's `backend/` and `.venv/bin/python`.
- **Running unsigned / ad-hoc builds on another Mac**: builds signed ad-hoc (`codesign --sign -`) have no Apple Developer ID signature. For public distribution use Developer ID + notarization (`./native-macos/scripts/build_app.sh --bundle-runtime --sign "Developer ID Application: ..." --notarize`). For a local ad-hoc build moved to another Mac, remove the download quarantine attribute once after copying to `/Applications`:
  ```bash
  xattr -dr com.apple.quarantine /Applications/Translex.app
  ```

### Option B — Browser Version (macOS)

**Requirements:** macOS; Python 3 (3.12+ recommended); Node.js ≥ 20 + npm.

```bash
# Foreground start (auto-prepares .venv via domestic-first PyPI mirrors, builds frontend, runs doctor check, opens browser)
./start.sh

# Background daemon mode (no browser auto-open)
./start.sh --daemon --no-browser

# Stop gracefully (saves tasks, stops model processes)
./stop.sh
```

On macOS Finder you can also double-click **`start.command`** / **`stop.command`**. Default URL: **`http://127.0.0.1:8787`** (auto-picks a free port if busy).

### Models &amp; Download Sources (domestic-first mirrors)

| Role | Model | Source &amp; License | Notes |
|---|---|---|---|
| **Default body NMT** | **OPUS-MT en→zh CT2 int8** (`Zoowr/opus-mt-en-zh-ct2-int8`, base `Helsinki-NLP/opus-mt-en-zh`) | [Hugging Face](https://huggingface.co/Zoowr/opus-mt-en-zh-ct2-int8) · **Apache-2.0** | ~80 MB, pure CPU. Downloads **hf-mirror → Hugging Face**, pinned per-file SHA-256 |
| **Default local LLM** (llama route) | **PLaMo 3 Translate 0.8B `Q4_K_M`** (`pfnet/plamo-3-translate-0.8b-GGUF`) | [Hugging Face](https://huggingface.co/pfnet/plamo-3-translate-0.8b-GGUF) · **PLaMo Community License** | 0.57 GB, ~0.8 GB RAM, very fast; tuned PFML3 academic prompt &amp; literal validation. Downloads **ModelScope → hf-mirror → HF** |
| **Optional high-accuracy LLM** | **Hy-MT3 1.8B `Q8_0` / `Q4_K_M`** (`tencent/Hy-MT3-1.8B-GGUF`) | [Hugging Face](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) · **Apache-2.0** | 1.91 GB / 1.35 GB. Downloads **ModelScope → hf-mirror → HF** |
| **Local LLM runtime** (optional) | `llama.cpp` (`llama-server`, `b13623`) | GitHub release · **MIT** | Downloads **gh-proxy.com → ghproxy.net → GitHub**; listens only on `127.0.0.1` with random API key. Not bundled in lightweight apps |
| **Optional figure OCR** (off by default) | **GLM-OCR Q8_0** + `mmproj` (`ggml-org/GLM-OCR-GGUF`) | [Hugging Face](https://huggingface.co/ggml-org/GLM-OCR-GGUF) · **MIT** | Downloads into `<data_dir>/models/ocr/` on demand (~1.43 GB), auto-unloads when idle; non-Intel only |

Model weights are **downloaded on demand**, never committed to Git and never bundled into the lightweight `.app`. Active `<data_dir>` is decided by `~/.academic-translator/data-location.json` (or `ACADEMIC_TRANSLATOR_DATA_DIR` override). Files placed manually in the matching folders below are reused in place when size/SHA-256 match — never downloaded twice:

```text
<data_dir>/
├── models/
│   ├── ct2/opus-mt-en-zh-ct2-int8/   # OPUS-MT default NMT (config.json, model.bin, vocabs; ~80 MB)
│   ├── plamo-3-translate-0.8b-Q4_K_M.gguf  # PLaMo GGUF in <data_dir>/models/ root
│   ├── Hy-MT3-1.8B-Q8_0.gguf         # Optional Hy-MT3 GGUFs in models/ root
│   └── ocr/                         # Optional GLM-OCR weights (GLM-OCR-Q8_0.gguf + mmproj)
└── runtime/
    ├── llama.cpp/llama-server       # On-demand local LLM engine (non-Intel only)
    └── ocr-python/                  # On-demand OCR Python runtime (~205 MB, non-Intel only)
```

### Development mode (hot reload)

```bash
npm run dev
# Frontend-only dev server against an already-running 8787 backend:
npm --prefix frontend run dev -- --host localhost --port 7100
```

---

## Settings (identical across native &amp; browser)

Native SwiftUI settings and Web settings share the **same left navigation order, titles, sections, fields, button labels and rules**:

| Tab | Contents |
|---|---|
| **本地机翻** (`nmt`) | Default route (`默认路线` pill). Engine readiness, OPUS-MT download/reinstall/`设为默认机翻`, auto-download toggle, beam speed-quality profile (`快速（贪心解码）` / `均衡（默认）` / `高质量（宽束搜索）`), real translation self-test. Collapsed **高级设置** holds the NMT-only OCR switch &amp; downloader (non-Intel only). |
| **本地大模型** (`llm`, non-Intel only) | Local inference status, `改用本地大模型`, model catalog (PLaMo 3 default / Hy-MT3 Q8 / Q4) download &amp; switch, concurrency (1/2) &amp; batch size (5/8/10), start/stop/self-test. Collapsed **高级设置** holds LLM-only OCR. |
| **第三方 API** (`external`) | Base URL, model id, discovered models dropdown, masked API key (clear button, never echoed). Buttons in order: **保存并启用**, **检测连接并获取模型** (saves connection info on success **without** changing provider), **真实翻译自检**. Collapsed **高级设置** holds API-only OCR. |
| **翻译偏好** (`translation`) | **参考文献列表默认保留原文** (`preserve_references`) — applies to **all three** translation routes. |
| **数据与存储** (`data`) | Data directory (`在访达中打开`), storage breakdown &amp; `数据库完整性检查通过`, cache cleanup, local backups (**立即创建备份 / 校验 / 恢复**, plus upload `.zip` &amp; web download), safe data-directory migration (optional Trash of old copy, never hard-delete), privacy note. |
| **高级** (`advanced`) | Non-intrusive translation issues &amp; log panel: coverage, incomplete sentence reasons, page errors, recent error logs (auto-refresh 10s), **重试失败页** and **确认视为已完成** — all grey-only styling. |

**Independent OCR flags &amp; switch release dialog:**
Each route has its own OCR flag (`ocr_enabled_nmt` / `ocr_enabled_llama` / `ocr_enabled_api`, all default off). Toggling OCR in one route never changes another route's flag.
When switching provider leaves old processes unused (leaving `llama_cpp` to a non-llama route → local llama translation service; source route has OCR on while target route does not → OCR model), Translex asks **「切换翻译路线：释放不再使用的模型进程？」** with **取消 / 保留运行并切换 / 释放并切换**:
- **释放并切换** stops exactly the listed processes, then switches (`auto_stop_llama=false` so backend doesn't double-stop).
- **保留运行并切换** keeps them running in RAM and passes `auto_stop_llama=false` (OPUS-MT download/self-test also respects this and never kills a kept llama process).
- Switching **to 第三方 API** always releases local llama by product rule, so the dialog never offers to keep llama for external API — it only asks about an unneeded OCR model if applicable.

---

## Third-Party Model API

<p align="center">
  <img src="docs/readme-assets/third-party-api.jpg" alt="Third-party API settings" width="88%" />
</p>

1. Open **Settings → 第三方 API** in the left rail.
2. Fill **第三方 API 地址（Base URL）** (e.g. `http://192.168.1.100:8888/v1`), **模型名称（model id）** (e.g. `Hy-MT3-7B-Q4_K_M`) and **API Key** (stored only in local SQLite, never echoed in plaintext; leave blank to keep existing key, click **清除** to delete).
3. Click **保存并启用** to start using it, or **检测连接并获取模型** first to verify connectivity and populate the model dropdown safely (does **not** switch provider). Then run **真实翻译自检** to see a real sample translation.

**Safety invariants:**
- Enabling third-party API stops any running local `llama.cpp` translation server and prevents background workers from auto-starting it while external API is active.
- To switch back, open **本地大模型 → 改用本地大模型** or **本地机翻 → 设为默认机翻** (subject to the release dialog above if OCR/llama processes are affected).
- All routes share the same **protection, validation, reference-preservation and CAS manual-edit** engine.

---

## Shortcuts &amp; Interaction (Browser)

| Action | How to do it |
|---|---|
| Preview translation of a sentence | Hover over it (no click required); move pointer away to dismiss |
| Edit vs. copy / hyperlinks | **编辑模式**: click to edit; **阅读模式** (`退出编辑模式`): drag-select original text to copy, click PDF hyperlinks, click right-page sentence to copy translation |
| Theme &amp; hover-highlight toggle | Reader toolbar **显示** menu (`阅读显示设置`): 浅色 / 深色 / 跟随系统 theme + 悬停联动高亮与译文浮窗 switch |
| Zoom at cursor position | Trackpad pinch, `⌘` / `Ctrl` / `Alt` + wheel, or toolbar `+` / `−` (anchored at cursor on both original and translated pages) |
| Fit width | Toolbar **适应宽度** or `⌘/Ctrl + 0` |
| Search | `/` global library search; `⌘/Ctrl + F` in-reader search |
| Translated page counts &amp; failed-page retry | Row `⋯` secondary menu (non-in-progress rows never show page counts inline) |

---

## Testing &amp; Quality

```bash
# Backend pytest (parser, layout, protection, PLaMo PFML3, OPUS-MT NMT, translation, editing, coverage, migration, providers...)
npm run test:backend

# Frontend unit & parity tests (Vitest + Testing Library: settings parity, OCR isolation, switch release dialog, reader editing...)
npm run test:frontend

# Type-check & production frontend build
npm run build

# Full backend + frontend test suites
npm test

# Native Swift suites (pure logic, isolated real-sidecar E2E, interaction/zoom, editor semantics, settings parity, live SSE)
npm run test:native
# equivalent to: ./native-macos/scripts/run_tests.sh
```

Test locations: `backend/tests/` (pytest), `frontend/src/test/` (Vitest) and `native-macos/Tests/` + `native-macos/scripts/run_tests.sh` (Swift suites & bundle verification). Legacy browser E2E scripts (`e2e/`) are **kept out of the open-source software distribution**. All included suites use **isolated temporary data directories** and scripted/mock providers (never touching your real library or downloading multi-GB user models). Native Swift tests and `./native-macos/scripts/run_tests.sh` require Xcode or Command Line Tools and the repo `.venv` Python.

---

## Project Structure

```text
.
├── backend/                     # FastAPI backend (Python)
│   ├── app/
│   │   ├── api/                 # HTTP routes: core library, reader, system/model/data/diagnostics
│   │   ├── services/            # Parser, protection, translator, NMT (CT2), model manager, layout, OCR, export, data
│   │   ├── schema.sql, db.py    # SQLite schema & transactional access
│   │   ├── assets/              # Bundled pre-subset fast CJK font (cjk_fast_base.ttf, ~6.4 MB)
│   │   ├── config.py, events.py # Data-dir pointer config & SSE broker
│   │   └── main.py, asgi.py     # App assembly & ASGI entrypoint
│   └── tests/                   # Pytest suites
├── frontend/                    # React 18 + TypeScript + Vite + Tailwind (browser client)
│   ├── src/
│   │   ├── pages/               # LibraryPage, ReaderPage, SettingsPage
│   │   ├── components/          # Shell, reader/*, settings/* (route panels, OCR panel, switch dialog), ui/*
│   │   ├── context/ lib/        # Global state, API client, providerSwitch pure rules
│   │   └── test/                # Vitest unit & cross-client parity tests
│   └── dist/                    # Production build served by backend (gitignored)
├── native-macos/                # Pure native macOS client (SwiftUI + AppKit + PDFKit)
│   ├── Translex/                # Swift sources (Views, State, Networking, Sidecar, Core, Models)
│   ├── packaging/               # Info.plist, entitlements, AppIcon
│   ├── scripts/                 # build_app.sh, run_tests.sh
│   ├── Tests/                   # Swift & Python test suites, bundle verification scripts
│   └── Translex.xcodeproj/      # Xcode project (or build via scripts/build_app.sh)
├── scripts/                     # start.sh, stop.sh, doctor.py, dev.mjs, instance_query.py, build_cjk_fast_font.py (dev font generator)
├── docs/                        # User guide, architecture, install, third-party licenses & README assets
├── start.sh / stop.sh           # Launchers wrapping scripts/
├── start.command / stop.command # Double-click macOS Finder launchers
└── package.json                 # Root npm shortcuts
```

---

## Privacy &amp; License

| Item | Location &amp; behavior |
|---|---|
| Data location pointer | `~/.academic-translator/data-location.json` (or `ACADEMIC_TRANSLATOR_POINTER_FILE` override). Default data dir: `~/Library/Application Support/AcademicTranslator` unless migrated. |
| Your documents &amp; database | Inside your active data directory: `academic_translator.db`, `pdfs/`, `backups/`, `exports/`, `cache/`, `logs/` — all on local disk. |
| Safe data migration | **设置 → 数据与存储 → 迁移数据目录** performs copy → SHA-256 &amp; SQLite verification → atomic pointer switch. Old directory kept intact by default (optional move to macOS Trash, never hard-deleted). |
| Pure local network boundary | OPUS-MT runs in-process on CPU. Local `llama-server` binds strictly to `127.0.0.1` with a random API key. Network is only used for on-demand model/engine/dependency downloads (SHA-256 verified). |
| Third-party API network boundary | Sentence text (with literal protections) is sent **to the third-party endpoint you configure** for translation. Use local routes for strictly confidential manuscripts. |
| API keys &amp; local secrets | Third-party API keys are stored **only in local SQLite** and never returned in plaintext to the UI or settings API (only a `*_key_set` flag is exposed). Local `llama-server` uses a random in-memory API key per launch. |

- **Source code license:** [AGPL-3.0](LICENSE) — Copyright (c) 2026 zzx211. Note that `PyMuPDF` is licensed under AGPL-3.0 (or commercial from Artifex); open-source distribution and derivative works must comply with AGPL-3.0.
- **Third-party components &amp; model weights:** see [docs/THIRD_PARTY_LICENSES.md](docs/THIRD_PARTY_LICENSES.md). OPUS-MT weights are Apache-2.0; GLM-OCR weights are MIT; Hy-MT3 weights are Apache-2.0; **PLaMo 3 Translate weights are under the [PLaMo Community License](https://plamo.preferredai.jp/info/plamo-community-license-en)** (please review its terms for your use case). Model weights are not redistributed in this repository.
- **Bundled font notice:** `backend/app/assets/cjk_fast_base.ttf` (bundled with source and app bundles) is a pre-subset font (~8,000 glyphs) generated from macOS `STHeiti Medium.ttc` for fast PDF rendering; rare characters fall back to your local system font. It is derived from an Apple system font — review font licensing before commercial redistribution of binaries (details in [Third-Party Licenses](docs/THIRD_PARTY_LICENSES.md)).
- **Further docs:** [User Guide](docs/USER_GUIDE.md) · [Architecture](docs/ARCHITECTURE.md) · [Installation](docs/INSTALL.md) · [Native README](native-macos/README.md)
