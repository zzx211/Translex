# 第三方组件、模型与运行时许可证说明

本项目源码以 **AGPL-3.0** 许可证开源（见仓库根目录 `LICENSE`；主要 PDF 解析库 PyMuPDF 采用 AGPL-3.0 / 商业双许可，因此公开分发与二次分发请遵循 AGPL-3.0）。

运行和构建过程中使用的第三方开源组件与模型权重如下，各自遵循其原许可证。所有模型权重与推理引擎均**不打包进 Git 仓库或轻量安装包**，在用户选择使用时按需下载（默认国内镜像优先，官方源兜底；下载后强制校验固定 SHA-256）。

## 1. 本地模型权重与翻译推理引擎（运行时按需下载）

| 模型 | 来源 | 许可证 | 用途说明 |
| --- | --- | --- | --- |
| **OPUS-MT en→zh（CTranslate2 int8）**：`Zoowr/opus-mt-en-zh-ct2-int8`（基座量化自 `Helsinki-NLP/opus-mt-en-zh`） | Hugging Face `https://huggingface.co/Zoowr/opus-mt-en-zh-ct2-int8`（默认经 hf-mirror 下载） | **Apache License 2.0**（官方仓库元数据标注 `license: apache-2.0`） | **默认本地机翻模型（约 80 MB）**：纯 CPU int8 推理，不依赖 llama-server；SHA-256 固定哈希逐文件校验 |
| **PLaMo 3 Translate 0.8B GGUF**：`pfnet/plamo-3-translate-0.8b-GGUF`（原模型 `pfnet/plamo-3-translate-0.8b`） | Hugging Face `https://huggingface.co/pfnet/plamo-3-translate-0.8b-GGUF`（默认 ModelScope → hf-mirror → HF 顺序） | **PLaMo Community License**（`license_name: plamo-community-license`，官方条款：https://plamo.preferredai.jp/info/plamo-community-license-en ） | llama.cpp「本地大模型」路线的**默认本地型号**（`Q4_K_M` 约 0.57 GB，53 语种）；使用前请阅读官方 PLaMo 社区许可条款 |
| `tencent/Hy-MT3-1.8B-GGUF`（`Hy-MT3-1.8B-Q8_0.gguf`、`Hy-MT3-1.8B-Q4_K_M.gguf`） | Hugging Face `https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF`（默认 ModelScope → hf-mirror → HF 顺序） | **Apache License 2.0**（官方仓库附 `LICENSE.txt`） | 可选本地大模型翻译权重（高精度 1.8B，102 语种），仅下载到用户本机推理，不打包进仓库 |

所有模型权重文件首次在设置中点击下载时才从国内优先镜像或官方仓库下载，不打包进项目 Git 仓库或轻量安装包；应用内嵌官方固定 SHA-256 哈希逐文件校验完整性，不修改模型权重本身；若数据目录已有通过校验的权重则原地复用。Hy-MT3 由腾讯混元团队于 2026-11-24 开源（Apache-2.0），PLaMo 3 Translate 由 Preferred Networks 发布（PLaMo Community License）。

### 推理引擎（CTranslate2 与 llama.cpp）

| 组件 | 来源 | 许可证 | 说明 |
| --- | --- | --- | --- |
| **CTranslate2**（Python wheel `ctranslate2`） | PyPI `https://pypi.org/project/ctranslate2/`（项目安装默认阿里云 → 清华 → PyPI 镜像顺序） | **MIT License** | 默认 OPUS-MT 机翻的 CPU int8 推理引擎 |
| `llama.cpp`（`llama-server`，`b13623`，按需下载） | GitHub 官方发布 `https://github.com/ggml-org/llama.cpp/releases`（默认 gh-proxy → ghproxy → GitHub 顺序） | **MIT License** | 可选本地大模型推理引擎；仅监听 127.0.0.1，随机端口与随机 API Key。Intel 精简版与轻量安装包均不内置此组件 |

## 2. 图内文字 OCR 模型（可选按需下载）

OCR **默认在三条翻译路线上全部关闭**，各路线在「高级设置」中拥有独立开关（互不影响）；原生矢量图标签始终直接翻译、不走 OCR。仅 Apple Silicon 非 Intel 版提供 OCR 下载与使用能力。

| 模型 | 来源 | 许可证 | 用途说明 |
| --- | --- | --- | --- |
| `GLM-OCR`（GGUF 转换版：`ggml-org/GLM-OCR-GGUF` 的 `GLM-OCR-Q8_0.gguf` 与 `mmproj-GLM-OCR-Q8_0.gguf`，原始模型 `zai-org/GLM-OCR`） | Hugging Face `https://huggingface.co/ggml-org/GLM-OCR-GGUF`（默认 ModelScope → hf-mirror → HF 顺序） | **MIT License**（模型权重；官方仓库代码为 Apache-2.0） | 本地多模态 OCR 识别模型（约 1.43 GB），按需拉起独立 `llama-server` 进程识别插图位图文字框，闲置自动卸载 |

## 3. Python 依赖（详见 `backend/requirements.txt`）

- **FastAPI**、**Starlette**、**Uvicorn**：MIT License / BSD-3-Clause（FastAPI 为 MIT，Uvicorn 为 BSD-3-Clause）。
- **PyMuPDF (`pymupdf`)**：AGPL-3.0 或商业双许可（Artifex）。用于本地 PDF 文本解析、文档生成与字体嵌入（含 MuPDF 内置 `Droid Sans Fallback` 字体，Droid 字体采用 Apache License 2.0）。**注意**：若将本应用闭源再分发，请留意 PyMuPDF 的 AGPL 条款或向 Artifex 获取商业许可；个人本地使用与源码公开分发遵循 AGPL 即可。
- **Pydantic**：MIT License。
- **HTTPX / httpcore**：BSD-3-Clause。
- **python-multipart**：Apache-2.0。
- **python-docx / lxml**：python-docx 为 MIT License；lxml 为 BSD-3-Clause。
- **psutil**：BSD-3-Clause。
- **ctranslate2**：MIT License（默认 OPUS-MT 机翻推理后端，随后端依赖安装）。
- **sentencepiece**：MIT License（OPUS-MT 分词器）。
- **rapidocr-onnxruntime**：Apache-2.0（基于 PaddleOCR 模型的轻量文字检测封装；浏览器全量依赖在 Apple Silicon 下默认安装，原生轻量 App 不内置，仅在你主动开启并下载图内 OCR 运行库时按需安装）。
- **onnxruntime**：MIT License（RapidOCR 检测模型的推理后端，纯本地 CPU 推理）。
- 测试工具：**pytest**（MIT）、**pytest-asyncio**（Apache-2.0）、**pytest-cov**（MIT）、**Playwright**（Apache-2.0）。
- **中文字体（重要：含内嵌子集字体说明）**：
  - 仓库内 `backend/app/assets/cjk_fast_base.ttf`（约 6.37 MB）是一个**预子集化快路径字体**，随本仓库源码及原生 App 安装包一并分发（打包进 `.app` 的 `backend/app/assets/`）。它由 `scripts/build_cjk_fast_font.py` 从 macOS 系统字体 `/System/Library/Fonts/STHeiti Medium.ttc` 预子集化生成（仅保留 GB2312 约 7,445 汉字与符号 + ASCII/拉丁/希腊/数学符号，共约 8,000 字形，字形轮廓与字宽不变，目的是避免 MuPDF 每次排版扫描 5 万余字形宽度）。
  - 版式译文渲染时，字符集内的中英文用内嵌 `cjk_fast_base.ttf`（PDF 内资源名 `FFast`）并配合进程级字宽缓存绘制；超出字符集的罕见字符会在**用户本机**回退读取 macOS 系统黑体 `STHeiti Medium.ttc`（或 `Songti.ttc`）绘制。导出 PDF 时统一经 `subset_fonts()` 按需子集嵌入实际用到的字形（实测增量约 150 KB）。
  - **字体许可提示**：`cjk_fast_base.ttf` 源自 Apple macOS 系统字体子集，字体文件本身的版权与许可归 Apple 所有。个人本地使用一般无碍；若将本软件或内嵌该字体的安装包用于**商业再分发**，请自行评估 Apple 系统字体许可或替换为开源字体（修改后运行字体生成脚本重新生成并替换该 `.ttf` 即可，导出时 MuPDF 会按新字体嵌入子集）。除此之外，项目不分发其他 macOS 完整字体文件。

## 4. 前端依赖（详见 `frontend/package.json`）

- **React / React DOM**：MIT License。
- **React Router**：MIT License。
- **Vite / esbuild / Rollup / TypeScript**：Vite 为 MIT，TypeScript 为 Apache-2.0，esbuild 为 MIT，Rollup 为 MIT。
- **Tailwind CSS / PostCSS / Autoprefixer**：MIT License。
- **Radix UI Primitives**（`@radix-ui/react-*`）：MIT License。
- **class-variance-authority / clsx / tailwind-merge**：MIT / Apache-2.0（clsx 为 MIT）/ MIT。
- **lucide-react**（Lucide 图标）：ISC License（部分图标源自 Feather，MIT）。
- 测试工具：**Vitest**（MIT）、**Testing Library**（MIT）、**jsdom**（MIT）。

以上第三方组件均通过官方包管理器（npm、PyPI）或官方 GitHub/Hugging Face 发布页获取。生产构建的前端 bundle 会内联相应 MIT/ISC 许可的前端库代码，如需对外再分发 `frontend/dist`，可随附 `npm` 包中的 LICENSE 文本（均保留在 `frontend/node_modules` 各包目录中）。
