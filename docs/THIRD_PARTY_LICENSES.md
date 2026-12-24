# 第三方组件、模型与运行时许可证说明

本项目代码为本地化学术翻译应用源码。运行和构建过程中使用的第三方开源组件与模型如下（各自遵循其原许可证）：

## 1. 本地模型权重（运行时按需下载）

| 模型 | 来源 | 许可证 | 用途说明 |
| --- | --- | --- | --- |
| `tencent/Hy-MT3-1.8B-GGUF`（`Hy-MT3-1.8B-Q8_0.gguf`、`Hy-MT3-1.8B-Q4_K_M.gguf`） | Hugging Face 官方仓库 `https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF` | **Apache License 2.0**（官方仓库附 `LICENSE.txt`） | 默认及备选本地英中翻译模型权重，仅下载到用户本机推理，不分发到云端 |

- Hy-MT3 由腾讯混元团队于 2026-11-24 开源（1.8B、7B、30B-A3B 系列均回归 Apache-2.0）。模型权重文件首次在用户点击安装时直接从官方仓库下载，不打包进项目 Git 仓库；若用户本机数据目录或本地 `.data/models` 缓存目录已存在通过官方 SHA-256 校验的权重，应用原地复用而不重新下载。
- 应用内嵌该模型的固定官方 SHA-256 哈希用于完整性校验，但不修改模型权重本身。

### 图内文字 OCR 模型

| 模型 | 来源 | 许可证 | 用途说明 |
| --- | --- | --- | --- |
| `GLM-OCR`（GGUF 转换版：`ggml-org/GLM-OCR-GGUF` 的 `GLM-OCR-Q8_0.gguf` 与 `mmproj-GLM-OCR-Q8_0.gguf`，原始模型 `zai-org/GLM-OCR`） | Hugging Face `https://huggingface.co/ggml-org/GLM-OCR-GGUF`（原模型 `https://huggingface.co/zai-org/GLM-OCR`） | **MIT License**（模型权重；官方仓库代码为 Apache-2.0） | 本地多模态 OCR 识别模型（0.9B 参数），只负责识别插图内文字框中的英文内容，全程离线运行 |

## 2. 本地推理引擎（运行时按需下载）

| 组件 | 来源 | 许可证 | 说明 |
| --- | --- | --- | --- |
| `llama.cpp`（版本 `b13623`，`llama-b13623-bin-macos-arm64.tar.gz`） | GitHub 官方发布 `https://github.com/ggml-org/llama.cpp/releases/tag/b13623` | **MIT License**（压缩包内自带 `LICENSE`） | 本地 GGUF 推理引擎 `llama-server`，含 Metal 加速支持；压缩包内 LICENSE 随运行包一同保留在 `runtime/llama.cpp/` |

## 3. Python 依赖（详见 `backend/requirements.txt`）

- **FastAPI**、**Starlette**、**Uvicorn**：MIT License / BSD-3-Clause（FastAPI 为 MIT，Uvicorn 为 BSD-3-Clause）。
- **PyMuPDF (`pymupdf`)**：AGPL-3.0 或商业双许可（Artifex）。用于本地 PDF 文本解析、文档生成与字体嵌入（含 MuPDF 内置 `Droid Sans Fallback` 字体，Droid 字体采用 Apache License 2.0）。**注意**：若将本应用闭源再分发，请留意 PyMuPDF 的 AGPL 条款或向 Artifex 获取商业许可；个人本地使用与源码公开分发遵循 AGPL 即可。
- **Pydantic**：MIT License。
- **HTTPX / httpcore**：BSD-3-Clause。
- **python-multipart**：Apache-2.0。
- **python-docx / lxml**：python-docx 为 MIT License；lxml 为 BSD-3-Clause。
- **psutil**：BSD-3-Clause。
- **rapidocr-onnxruntime**：Apache-2.0（基于 PaddleOCR 模型的轻量文字检测/识别封装，本项目仅用其 `text_det` 文字位置检测能力配合 GLM-OCR 识别）。
- **onnxruntime**：MIT License（RapidOCR 检测模型的推理后端，纯本地 CPU 推理）。
- 测试工具：**pytest**（MIT）、**pytest-asyncio**（Apache-2.0）、**pytest-cov**（MIT）、**Playwright**（Apache-2.0）。
- **中文字体**：版式保持译文页渲染调用 macOS 系统自带黑体字体文件（`/System/Library/Fonts/STHeiti Medium.ttc`，缺失时回退 `Songti.ttc` 或内置字体）绘制正文与标题译文，并在本机导出 PDF 时子集嵌入（实测子集仅增加约 150KB），项目不打包、不随仓库分发任何 macOS 字体文件。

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
