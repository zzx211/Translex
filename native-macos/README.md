# Translex for macOS — 纯原生客户端

纯原生 macOS 应用（SwiftUI + AppKit + PDFKit + Python Sidecar），完全摆脱浏览器渲染层：
左右两页都是 **PDFKit 矢量 PDF** 直绘，文字任意倍率锐利清晰、光标锚点缩放、句级双向悬停联动高亮，支持多文档标签并排快速切换。

![原生多标签阅读器](docs/screenshots/native-reader-multitab.jpg)

## 实测指标（本机 macOS Apple Silicon 实测）

| 场景 | 实测结果 |
|---|---|
| 左侧原 PDF 用 PDFKit 打开 | **< 1 ms 文档打开，首屏即刻显示** |
| 右侧译文矢量 PDF 首次就绪（15 页真实论文 preview 模式） | **约 2.7 秒**（先出前 2 页中文、页数完整，后台补齐全量无缝替换；热缓存仅 **11–16 ms**） |
| PDFKit 打开译文 PDF 文档 | **约 0.4–0.5 ms** |
| 滚轮滚动事件主线程处理耗时（页面文字上） | **平均约 0.13 ms / 次**（纯 `NSView` 矢量图层 GPU 合成，无嵌套 `PDFView` 抢滚轮、无逐帧 SwiftUI 重算） |
| 光标锚点缩放精度 | 连续 30 次捏合缩放正常递增、工具栏按钮精确缩放；**实测锚点漂移 `0.000 pt`**（非触边界情况 < 1pt） |
| 阅读器页面挂载 | 窗口化挂载可见页 ±3 页，15 页论文首屏仅挂载约 4 个轻量 `NSView` |

## 界面预览

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/native-library.jpg" alt="文献库"/></td>
    <td width="50%"><img src="docs/screenshots/native-sentence-hover.jpg" alt="句级悬停联动"/></td>
  </tr>
  <tr>
    <td align="center"><sub>原生文献库（文件夹归类、胶囊计数、蓝色主按钮、状态点提示）</sub></td>
    <td align="center"><sub>句级双向悬停联动（两侧行框高亮 + 对应原文/译文浮窗）</sub></td>
  </tr>
</table>

## 架构

```text
Translex.app（Swift / SwiftUI + AppKit + PDFKit，纯原生无浏览器内核）
 ├── 多标签栏：固定「首页」+ 多文献并排标签 + 固定(图钉) / 关闭 × / 溢出 ⌄ 菜单
 ├── 文献库：文件夹分组、自动论文题名、搜索/筛选/排序、拖拽上传、回收站恢复与行内「彻底删除」（二次确认后清理本地 PDF 与译文记录）
 ├── PDFKit 双页矢量阅读器：
 │     ├── 左页直接渲染原始 PDF 文件（懒加载、矢量字形）
 │     ├── 右页渲染后端按需生成的“矢量译文 PDF”（非 JPEG 位图！）
 │     ├── 单个 NSScrollView 连续纵向滚动 + ±3 页窗口化虚拟挂载
 │     ├── 光标锚点缩放（触控板捏合、⌘/Ctrl/Alt + 滚轮、按钮/快捷键）
 │     ├── NSTrackingArea 悬停：左悬停显示译文、右悬停显示原文，双侧行框联动高亮
 │     ├── 编辑模式：点击句子/图内标签弹出原生 NSPopover 编辑框（自动保存 + CAS 锁）
 │     └── 阅读模式（退出编辑模式）：PDFKit 原生框选复制原文、点击超链接
 └── SidecarManager：管理本地 Python 引擎生命周期
        ├── 优先通过数据目录 instance-info.json 发现并复用已运行的本应用服务
        ├── 若旧服务缺少原生矢量接口：自动优雅重启升级（进度落库不丢）
        ├── 拉起独立 uvicorn 子进程（随机空闲端口，仅监听 127.0.0.1）
        ├── 订阅 /api/events (SSE) 实时刷新状态与译文
        └── 退出时发 SIGTERM 优雅停机（落库、停本地模型与 OCR、清锁）

Python Sidecar（复用现有 backend/app 引擎）
 ├── layout_service.build_translated_vector_pdf：生成单页等尺寸矢量译文 PDF
 │     （内容寻址磁盘缓存 + 单进程锁 + 临时文件原子替换；修改译文后自动失效）
 ├── 数据库 / CAS 人工锁 / 历史版本：100% 复用现有事务逻辑（仅 Python 写 SQLite）
 └── 本地翻译（默认 OPUS-MT 机翻 / 可选 PLaMo 3、Hy-MT3 llama.cpp 大模型 / 第三方 API）与按需 OCR 管线复用
```

## 两种使用 / 构建方式

### 1. 在 Xcode 中开发与调试（开发者）

双击打开 `Translex.xcodeproj`，选择 `Translex` Scheme，按 `⌘R` 运行。
工程使用文件夹自动同步（`PBXFileSystemSynchronizedRootGroup`），在 `Translex/` 下新增 `.swift` 文件自动加入构建，无需手工维护文件引用。

也可以用命令行构建与测试：

```bash
# 方式 A：纯 swiftc 构建 .app（支持完整 Xcode 或仅 Command Line Tools）
./scripts/build_app.sh

# 方式 B：xcodebuild 构建
xcodebuild -project Translex.xcodeproj -scheme Translex -configuration Debug build
```

默认构建的 `.app` 在 `build/Translex.app`。若本机已运行过 `backend` 开发环境，它会自动找到项目 `.venv` 与 `backend/`；也可通过环境变量覆盖：

- `TRANSLEX_PYTHON`：指定 Python 可执行文件
- `TRANSLEX_BACKEND_DIR`：指定后端代码目录（包含 `app/` 的目录）
- `TRANSLEX_DATA_DIR`：指定独立测试数据目录（隔离测试时不会触碰真实文献库）

### 2. 打包分发（面向最终用户）

当前默认离线包采用 **`--bundle-runtime` 纯阅读轻量模式**（本项目 `dist/Translex.app` 实测约 **176 MB**）：

- **内嵌**：独立 Python 3.12、后端核心依赖（FastAPI / PyMuPDF / httpx / python-docx 等）、后端代码。
- **不打包**：`llama.cpp` 本地推理引擎、GGUF 模型权重、以及仅用于图内位图检测的 `onnxruntime` / `opencv` 重库（合计省掉数百 MB 到数 GB）。
- **打开即阅读**：启动默认 `ACADEMIC_TRANSLATOR_WARMUP_MODEL=0`（绝不预热本地模型）且不弹模型安装横幅，双击直接进文献库。在没有模型和引擎的新环境里也能上传 PDF、本地解析、阅读原页与已有译文、悬停对照、编辑/回退/导出。
- **需要翻译新文献时**（任选其一，无需重装 App）：
  - 配**第三方 API**（设置 → 第三方 API，支持任何 OpenAI 兼容 `/v1` 服务）直接翻译；
  - 在「设置 → 本地模型」点模型版本的「下载并启用」（若系统能找到 `llama-server` 或数据目录 `runtime/llama.cpp` 已有引擎）；可选打包含本地引擎与 OCR 依赖的版本：
    ```bash
    ./scripts/build_app.sh --bundle-runtime --with-llama --with-ocr-deps --out dist-translate
    ```
- **模型查找优先级**：数据目录 `models/` 已有的模型仍然直接使用；只有缺对应型号才找包内或项目 `.data` 兜底。图内矢量标签直接读 PDF，不依赖 RapidOCR；纯阅读包缺少位图 OCR 依赖时会优雅跳过位图标签检测（`schedule_ocr_for_page` 自动返回 False）。

```bash
# 纯阅读轻量离线包（默认 176 MB，内嵌 Python+核心依赖+后端）
./scripts/build_app.sh --bundle-runtime --out dist

# 全量离线翻译包（内嵌 Python + llama.cpp + OCR 依赖 + 所有模型 GGUF，断网新电脑直接翻译）
./scripts/build_app.sh --bundle-models --out dist-full

# Intel (x86_64) 精简版：不含 llama.cpp / GLM-OCR，默认 CTranslate2 + OPUS-MT 机翻 + 第三方 API（可在 M 系列 Mac 上交叉打包）
./scripts/build_app.sh --arch x86_64 --bundle-runtime --out dist-intel
hdiutil create -volname "Translex" -srcfolder dist-intel/Translex.app -ov -format UDZO dist-intel/Translex-Intel-x86_64.dmg
```

**Intel 精简版说明**：
- Swift 二进制与内嵌 Python 3.12 均为 `x86_64`，原生依赖（`ctranslate2`、Pin 到 `0.2.0` 的 `sentencepiece`、PyMuPDF、numpy）按 `x86_64-apple-darwin` 平台标签安装，全部为纯 `x86_64` Mach-O。
- 后端与原生界面通过 `supports_llama`（后端 `config.supports_local_llama()`）与编译期 `BuildCapabilities.supportsLocalLlama` 识别 Intel 精简版：设置只显示「本地机翻 / 第三方 API / 数据与存储」三栏；调用 llama 安装/切换或 GLM-OCR 接口会返回干净的 HTTP 400 `LLAMA_NOT_SUPPORTED`；自动位图 OCR 在 Intel 精简版中关闭。PDF 原生矢量图内标签仍走 NMT 切分保护通道翻译。
- 模型权重统一存放于数据目录 `models/ct2/`（首次翻译自动下载约 80MB 或设置页手动下载，带 SHA-256 校验与自检）。

首次在新电脑运行时（无需用户手动安装 Python、后端或数据库）：
- 默认翻译路线是 **OPUS-MT 本地机翻（CTranslate2 int8）**：在「设置 → 本地机翻」点击「下载并设为默认机翻」（约 80 MB），或在首次翻译时自动下载（可在「本地机翻」页关闭自动下载）。
- 需要大模型润色时（仅 Apple Silicon 非 Intel 版）：在「设置 → 本地大模型」选择 **PLaMo 3 Translate 0.8B**（llama 默认，约 0.57 GB）或 **Hy-MT3 1.8B**（Q8_0 / Q4_K_M），点击「下载并启用」自动下载并自检。
- 第三方 OpenAI 兼容接口：在「设置 → 第三方 API」填写地址/模型/密钥，点击「保存并启用」。
- 图内文字识别（OCR）：**默认全部路线关闭**，位于各路线页面底部折叠的「高级设置 → 启用本路线的图内文字识别」（仅非 Intel 版显示），按需下载运行库与 GLM-OCR 权重到数据目录并自检；原生矢量标签始终直接翻译不走 OCR。

### 模型权重统一管理规则

所有模型权重统一存放在**当前活跃数据目录**的 `models/` 子目录下（例如默认的 `~/Library/Application Support/AcademicTranslator/models/`，或迁移后的目标目录）：

```text
<数据目录>/models/
 ├── ct2/opus-mt-en-zh-ct2-int8/     # 默认 OPUS-MT 机翻模型（约 80 MB）
 ├── plamo-3-translate-0.8b-Q4_K_M.gguf  # 可选：llama 默认大模型
 ├── Hy-MT3-1.8B-Q8_0.gguf           # 可选：Hy-MT3 高精度
 ├── Hy-MT3-1.8B-Q4_K_M.gguf         # 可选：Hy-MT3 低内存
 └── ocr/                            # 可选：按需下载的 GLM-OCR（默认关闭 OCR 时不存在）
     ├── GLM-OCR-Q8_0.gguf
     └── mmproj-GLM-OCR-Q8_0.gguf
```

后端查找优先级（同一时刻只加载选中的一个模型文件）：
1. 用户在配置中显式指定的 `custom_model_path`（若设置且存在）。
2. **当前数据目录 `models/` 下对应型号文件**（由 `~/.academic-translator/data-location.json` 指针决定）——命中即使用。
3. 兜底内置 `.data/models/`（源码运行时指项目 `.data/models/`；打包后指 `.app/Contents/Resources/.data/models/`）——仅当数据目录缺少该型号时才使用。

### 轻量包作为发布版：新电脑默认数据目录说明

- **纯阅读轻量包就是本项目的发布版**（`scripts/build_app.sh --bundle-runtime --out dist` 产出的 `dist/Translex.app`，约 177 MB）。它内嵌了独立 Python 运行时、后端代码与核心依赖，**用户下载解压后不需要手动安装任何后端、Python 或数据库**（SQLite 数据库文件首次启动自动创建），双击即可打开文献库、上传 PDF、阅读原页与译文、悬停对照、修改回退和导出。
- **数据目录默认在哪里（为什么不同机器看到不同路径）**：
  1. 若环境变量指定了 `ACADEMIC_TRANSLATOR_DATA_DIR`（仅测试使用），优先用它。
  2. 否则读取用户目录下的**位置指针文件** `~/.academic-translator/data-location.json` 中的 `data_dir`。在你这台机器上，因为之前手动迁移过数据，该指针指向你迁移后的目标目录（例如 `~/Documents/TranslexData`），所以轻量包自动沿用你已有的文献库和模型。
  3. **在没有任何指针文件的全新电脑上**，使用 macOS 标准应用数据目录 **`~/Library/Application Support/AcademicTranslator`**（macOS 官方规范位置，首次启动自动创建；也可以在系统或数据设置中迁移到其他位置）。目录名保留 `AcademicTranslator` 是为了与后端历史数据目录和迁移逻辑保持完全兼容。
- **模型权重统一放在活跃数据目录的 `models/` 下**。在全新电脑首次需要本地翻译时，可在「设置 → 本地机翻」下载 OPUS-MT 机翻模型，或在「设置 → 本地大模型」（仅非 Intel 版）点击「下载并启用」，后端会自动从国内优先镜像下载（llama.cpp 运行时及）所选模型并完成 SHA-256 校验与自检；不配本地模型时也可直接配第三方 API 翻译。

## 代码签名、公证与 DMG 分发（“下载即用”对外发布必读）

- **本机直接运行**：脚本默认使用 `codesign --sign -`（ad-hoc 签名）并清除隔离属性，可直接双击 `Translex.app` 运行。
- **分发给其他人（推荐 Developer ID + 公证，避免 Gatekeeper 拦截）**：
  需要 **Apple Developer Program（$99/年）** 的 `Developer ID Application` 证书，并预先在钥匙串保存 `notarytool` 凭证：

  ```bash
  # 保存一次公证凭证（会提示输入 App 专用密码）
  xcrun notarytool store-credentials "TranslexNotary" \
    --apple-id "you@example.com" --team-id "YOURTEAMID" --password "app-specific-password"

  # 打包 + 公证 + 装订票据 + 生成签名 DMG
  ./scripts/build_app.sh \
    --bundle-models \
    --sign "Developer ID Application: Your Name (YOURTEAMID)" \
    --notarize \
    --out release
  ```

  脚本自动完成：内部 `.dylib`/`.so`/可执行文件由内而外签名 → 主 App 带 Hardened Runtime 与 `Translex.entitlements` 签名 → `codesign --verify --deep --strict` 校验 → `notarytool submit --wait` → `stapler staple` → `hdiutil` 生成 `release/Translex.dmg` 并对 DMG 签名。

  > 建议通过 Developer ID + DMG 分发，不走 Mac App Store：App Store 强制 App Sandbox，对 Python 子进程拉起 `llama-server`、Metal 内存执行权限和跨目录数据迁移限制很多；Developer ID 公证版双击无“未知开发者”警告且运行自由。

## 本地模型切换（Q8_0 / Q4_K_M 与第三方 API）

在「设置 → 本地模型」中：
- **模型版本列表**展示 `Hy-MT3 1.8B 高精度版（Q8_0）` 与 `Hy-MT3 1.8B 低内存版（Q4_K_M）`（大小、建议内存、是否已下载、蓝色「当前使用」标签）。点击「切换到此模型 / 下载并启用」弹出原生确认对话框，确认后自动卸载旧模型、加载新模型并运行**真实翻译自检**，期间显示实时进度条。
- **翻译提供方下拉框**（本地 llama.cpp / 本地 Ollama / 第三方 API）选择后**立即调用后端生效**；切到第三方 API 自动停止本地 llama。

## 多标签与快捷键

| 操作 | 方式 |
|---|---|
| 打开新文献标签 | 文献库中**双击文献行**，或行 `⋯` 菜单 →「在新标签页打开」 |
| 切换标签 | 点击标签，或 `⌘1`（首页）/ `⌘2`–`⌘0`（前 9 篇文献） |
| 固定标签 | 点击标签上的图钉（固定后排到最左文献位，批量关闭时不被关闭） |
| 关闭标签 | 标签上的 `×`，或 `⌘W`；右键菜单支持「关闭其他未固定」「关闭右侧」「全部关闭」 |
| 查看全部已打开标签 | 标签栏最右侧 `⌄` 下拉菜单 |
| 文献内搜索 | `⌘F`（仅当前激活文献标签响应） |
| 导入 PDF | 标签栏 `+` / `⌘O`，或文献库右上角「上传 PDF」，或直接拖文件进窗口 |
| 光标处缩放 | 触控板捏合、`⌘`/`Ctrl`/`Alt` + 滚轮，或右下角 `− / 100% / + / 适应宽度` |
| 缩放快捷键 | `⌘=` 放大、`⌘-` 缩小、`⌘0` 适应宽度（可在系统菜单触发） |
| 悬停看对应文本 | 鼠标移到句子上免点击：左页悬停显示译文，右页悬停显示原文，两侧行框同时高亮 |
| 暂停原因可见 | 若任务因第三方接口不可达或内存保护而暂停，状态列显示灰色「已暂停 · 点击继续」，悬停即见具体暂停原因，点击一键恢复 |
| 编辑与阅读模式 | 默认**编辑模式**：点击句子/图内文字在底部弹出**主窗口内嵌编辑卡片**（不依赖 `NSPopover`，中文输入法候选窗不会打断；支持 `⌘S` 保存、`Esc` 放弃未保存输入、点「关闭」自动保存、撤销、历史恢复、恢复机翻、重译、合并、拆分；两侧原句保持锁定高亮）；点击 **退出编辑模式** 后可用原生框选复制原文（`⌘C` 或「复制选中文字」）、点击超链接 |

## 自动化测试与离线包验收

```bash
# 1. 逻辑单测 + 后端矢量 PDF 单测 + 隔离真实 Sidecar E2E（自动清理测试子进程）
./scripts/run_tests.sh

# 2. 离线“下载即用”包四项硬核验收（内嵌 Python 导入、空数据目录模型解析、llama 独立运行、GUI 启动与优雅停机零残留）
../.venv/bin/python Tests/verify_offline_bundle.py dist/Translex.app
```

> 所有测试都使用隔离临时数据目录和脚本化模型（ScriptedProvider），绝不会触碰你的真实文献库，也不会拉起本地 `llama-server`。

## 内嵌编辑器与精简设置页实拍

![内嵌底部编辑卡片](docs/screenshots/native-inline-editor.jpg)

| 本地模型（含双批并发与每批句数控制） | 第三方 API（纯第三方字段，无重复下拉与本地按钮） |
|---|---|
| ![本地模型设置](docs/screenshots/native-settings-local-clean.jpg) | ![第三方 API 设置](docs/screenshots/native-settings-external-clean.jpg) |

## 许可证提醒

后端解析与版式回填使用 **PyMuPDF（AGPL-3.0 / Artifex 商业双许可）**。个人自用或遵循 AGPL 开源分发无问题；若要闭源商业分发，请购买 Artifex 商业授权或替换为非 AGPL 解析组件。模型 Hy-MT3（Apache-2.0）、GLM-OCR（MIT）与 llama.cpp（MIT）均可自由商用。


## 设置项与浏览器版完全一致

原生客户端与浏览器版（`./start.sh`）共用同一套后端接口与完全一致的设置规格：
- 左侧栏目顺序与标题：**本地机翻、本地大模型（仅非 Intel）、第三方 API、翻译偏好、数据与存储、高级**；左侧带「返回」和搜索框。
- 切换翻译路线遵循同一套「释放不再使用的模型进程？」规则（三路 OCR 开关互不污染，弹窗按钮：取消 / 保留运行并切换 / 释放并切换）。
- 数据与存储支持存储健康查看、备份创建/校验/恢复（含从电脑选择 `.zip`）、迁移数据目录（可选移入废纸篓）；高级页集中查看未成功句原因与后端异常日志。
- Intel x86_64 构建不包含 llama.cpp、OCR 运行库，也不显示「本地大模型」栏目，界面任何位置不出现本地 llama 与 OCR 入口。
