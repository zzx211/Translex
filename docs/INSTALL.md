# 安装与部署说明（macOS）

## 从旧版本升级注意

如果你之前用过早期版本，以下是有意的破坏性调整：

- **默认翻译路线改为 OPUS-MT 机翻（`ct2_nmt`）**：约 80 MB CTranslate2 int8 纯 CPU 推理，无需启动 `llama-server`。本地大模型（`llama`）路线的默认型号改为 **PLaMo 3 0.8B**（仍可选 `Hy-MT3 1.8B Q8_0`）。
- **词库（术语表）功能已彻底移除**：首次启动时若检测到旧的 `glossary_terms` 表，会先自动把全部旧词条导出到 `<数据目录>/backups/glossary_terms_removed_backup_*.csv` 再删除数据表。你的译文和人工修改记录**绝不受影响**。
- **设置统一为 6 个栏目**（Intel 版为 5 栏）：旧的「本地模型」页拆分为「本地机翻」「本地大模型」「第三方 API」；旧的「数据管理」改名为「数据与存储」。浏览器版的「主题」与「悬停联动高亮」开关从设置里移到了阅读器顶部工具栏的 **「显示」菜单**。已删掉文体选择与字号/行距等无效滑块。
- **OCR 改为默认全关、按路线独立开启**：早期版本自动跑图内 OCR 的行为已关闭。若需要位图文字识别，请到对应路线页面底部折叠的 **高级设置** 里单独开启并下载组件；原生矢量图标签永远直接翻译、不需要 OCR。

## 1. 支持范围与客户端选择

- **操作系统**：macOS 14.0 及以上。
- **两种客户端**：
  - **原生 App**（`native-macos/`，SwiftUI + PDFKit，下载即用轻量包内嵌 Python 3.12 运行时，用户无需安装后端）：支持 Apple Silicon（`arm64`）完整版与 Intel（`x86_64`）精简版。
  - **浏览器版**（`./start.sh`）：本机起 FastAPI 后用浏览器访问。
- **处理器差异**：
  - **Apple Silicon（M1/M2/M3/M4 及后续）**：支持全部三条翻译路线（默认 OPUS-MT 本地机翻、可选本地大模型、第三方 API）以及可选按需下载的 GLM-OCR 图内位图识别。
  - **Intel（x86_64）精简版**：**仅**本地 OPUS-MT 机翻与第三方 API；安装包不含、也不会下载本地 llama.cpp 与 OCR，设置界面只有 5 个栏目且**不出现「本地大模型」与任何 llama/OCR 字样**。
- **内存与硬盘建议**：
  - **6 GB Mac 即可流畅使用**：默认 OPUS-MT 机翻模型仅约 80 MB，纯 CPU 运行、内存占用极小，无需本地大模型。
  - 可选本地大模型（仅非 Intel）：PLaMo 3 0.8B（权重约 0.57 GB，运行内存约 0.8 GB）很轻；Hy-MT3 1.8B Q8_0 权重约 1.91 GB、常驻内存约 2.1 GB（Q4_K_M 约 1.35 GB）。
  - 可选 GLM-OCR（仅非 Intel，默认全关）：权重约 1.43 GB + OCR 运行库约 205 MB，按需下载到数据目录，使用完闲置约 180 秒自动卸载。建议预留 **6 GB 以上**可用磁盘空间以容纳文献、模型与备份。
## 2. 准备基础环境

应用本身运行时只需要 Python 环境（前端已构建好的情况下）：

- **Python 3.11+**：
  - 在“终端”输入 `python3 --version` 检查。
  - 若未安装或版本低于 3.11，推荐用 Homebrew：`brew install python@3.12`（或 python.org 官方安装包）。
- **Node.js 20+（仅首次需要自行构建前端时用到）**：
  - Git 仓库默认**不包含** `frontend/dist/`（已被 `.gitignore` 忽略）；直接运行 `./start.sh` 会在首次运行时自动安装 npm 依赖并执行构建，生成 `frontend/dist/` 后由 FastAPI 托管。
  - 若你修改了前端源码，运行 `npm run build` 重新构建（需要 `brew install node` 或官方 Node LTS）。

> 不需要 Ollama、Docker、Redis、Celery、PostgreSQL，也不需要注册任何账号或填写任何 API Key（内置模型服务密钥由程序自动生成并保管在内存中）。

## 3. 一键启动

### 图形界面双击方式

1. 在 Finder 中打开项目文件夹。
2. 双击 **`start.command`**。
   - 若 macOS Gatekeeper 首次提示“无法打开”，可右键文件选择 **打开**，或在终端执行一次 `chmod +x start.command stop.command scripts/*.sh` 后直接运行 `./start.command`。
3. 终端窗口会显示环境自检结果和访问地址（默认 `http://127.0.0.1:8787`），随后自动打开默认浏览器。
4. 保持终端窗口运行即可持续翻译；在终端按 **Ctrl+C** 可安全退出应用（自动停止本地模型子进程并保存翻译任务断点）。

### 终端方式

```bash
cd /你的路径/translation

# 前台运行并自动打开浏览器（推荐，日志直接可见，Ctrl+C 安全关闭）
./start.sh

# 后台服务方式运行（日志写到 ~/.academic-translator/server.out.log）
./start.sh --daemon

# 停止后台服务
./stop.sh
```

启动脚本会自动完成：

1. 检查是否在 macOS 上运行。
2. 首次自动创建项目内 `.venv` 并安装后端依赖（PyPI 源默认按 **阿里云镜像 → 清华镜像 → PyPI 官方** 顺序自动尝试，失败自动切换下一源；已安装则跳过）。
3. 若前端未构建或源码有更新且本机有 npm，自动构建前端。
4. 选择可用端口（默认 8787，被占用则顺延寻找空闲端口；若检测到**同一文献库**已有健康后端实例——无论是 `./start.sh` 还是 `npm run dev` 拉起的——都会直接复用并打开该实例地址，绝不启动第二个后端和第二个模型进程去抢同一数据库）。后端进程启动时还会对 `{data_dir}/.at-backend.lock` 加 `fcntl.flock` 独占文件锁：任何绕过启动脚本手动执行第二条 `uvicorn` 的行为也会被立即拒绝退出，不会触碰数据库。
5. 运行 `scripts/doctor.py` 检查系统、内存、磁盘、数据目录可写性以及 SQLite `integrity_check` 与 `foreign_key_check`。
6. 启动 FastAPI 服务（生产模式下直接托管前端静态文件与 SPA 路由）。

### 原生 macOS App 的运行方式与「为什么进程里看到 `.venv`」

- **两种原生包形态**：
  1. **内嵌运行时轻量包**（`./scripts/build_app.sh --bundle-runtime --out dist` 产出的 `dist/Translex.app`）：包内自带 Python 3.12 运行时与 `backend` 代码，拖到 `/Applications` 后双击即用，**新电脑不需要预装 Python、后端或数据库**。首次运行只需在「设置 → 本地机翻」下载约 80 MB 的 OPUS-MT 机翻模型（或等首次翻译自动下载）即可开始翻译；下载第三方 API 也可直接使用。
  2. **非内嵌开发包**（直接运行 `./scripts/build_app.sh` 不带 `--bundle-runtime` 产出的 `build/Translex.app`）：包内只有 Swift 可执行文件，运行时向上查找源码仓库的 `backend/` 与 `.venv/bin/python`——因此**只用于源码开发机，拷到别的干净电脑无法独立启动侧车**。
- **侧车复用规则**：同一数据目录（由 `~/.academic-translator/data-location.json` 指针或环境变量决定）同一时间只允许一个后端侧车持有 `.at-backend.lock`。若你先在终端跑了 `./start.sh`（占用 `translation_Data` 的 `.venv` 侧车），再打开原生 App，原生 App 会**直接复用**这个已在运行的侧车，而不是另起一个内嵌侧车；此时你看到的 uvicorn 进程路径就是 `.venv/bin/python`，这是正常复用而非打包没生效。想验证/使用内嵌 Python 运行时，先退出原生 App 并停止外部后端（`./stop.sh` 或终端 Ctrl+C），再单独打开原生 App 即可。

## 4. 模型就绪、首次引导与三条路线

默认开箱即用：全新数据目录下 `model.provider` 默认是 **`ct2_nmt`（OPUS-MT 本地机翻）**，并默认开启 `nmt_auto_download`（首次翻译时若未安装自动下载约 80 MB 机翻模型并自检）。

首次打开时引导弹窗标题为 **「欢迎使用 Translex」**：默认路线弹窗说明当前使用 `CTranslate2 + OPUS-MT` 本地机翻（约 80 MB、无需下载 GB 级大模型），可直接点 **「开始使用」** 立即进入文献库，也可先点 **「立即预装（80 MB）」** 提前下载并自检。完成引导后写入 `onboarding_completed=true`。

### 三条路线在哪里配置（原生与浏览器完全一致）

1. **本地机翻（默认）**：进入 **设置 → 本地机翻**。
   - 可查看推理引擎就绪状态、点击「下载并设为默认机翻」或「重新下载」、开关「首次翻译时若未安装则自动下载（默认开启）」、选速度档位（贪心 / 均衡 / 高质量）和点「运行翻译自检」。
   - 模型文件固定存于当前数据目录 `models/ct2/opus-mt-en-zh-ct2-int8/`（SHA-256 逐文件固定校验）。
2. **本地大模型**（仅 Apple Silicon 非 Intel）：进入 **设置 → 本地大模型**。
   - 默认本地型号为 **PLaMo 3 Translate 0.8B Q4_K_M**（llama 默认），也可选 **Hy-MT3 1.8B Q8_0 / Q4_K_M**。点「下载并启用」/「切换到此模型」会确认后下载并自检（同时按需配置 `llama.cpp` 运行时，支持断点续传与 SHA-256 校验）。
   - `llama-server` 只监听 `127.0.0.1` 随机端口并使用随机密钥鉴权；切换模型先卸载旧模型再加载新模型。
   - 下载镜像默认顺序：GGUF 走 **ModelScope → hf-mirror → Hugging Face**，`llama.cpp` 走 **gh-proxy.com → ghproxy.net → GitHub**。已有同哈希文件原地复用绝不重下。
3. **第三方 API**：进入 **设置 → 第三方 API**，填 Base URL、模型名称与 API Key，点 **保存并启用**（详见 README 与使用手册）。第三方启用时本地 llama 自动停止；点「检测连接并获取模型」只测试与保存连接信息，不改变当前提供方。
4. **切换释放弹窗**：切换提供方时若有旧进程在新路线不再被使用，会弹「切换翻译路线：释放不再使用的模型进程？」，可选 **取消 / 保留运行并切换 / 释放并切换**。选择保留运行时，后续机翻下载与自检也不会误杀你保留的进程。

> 暂时不配任何模型也可正常上传文献、解析 PDF、阅读原文、整理文件夹；已翻译与原文内容始终在本地可读，后台翻译任务在模型/接口就绪后继续。

### 可选图内文字识别（GLM-OCR）——默认关闭、按路线独立

- **矢量图内标签无需 OCR**：PDF 自带文字层的图内标签在三条路线上都直接读取原文并翻译回填原位置，不受 OCR 开关影响。
- **位图文字 OCR 默认关闭**：三条路线各自的 `ocr_enabled_*` 默认均为 `False`。需要你到 **对应路线页面的折叠「高级设置」**（例如 `设置 → 第三方 API → 高级设置`）单独打开「启用本路线的图内文字识别」并点击「预下载所需组件 / 下载所需组件」手动下载后才会启用；**未开启、未点击下载时绝不会自动下载 OCR 组件**。Intel 版没有此面板与能力。
- 下载内容：OCR 运行库组件（约 205 MB，存数据目录，App 内不含 onnxruntime）与 GLM-OCR 权重（`GLM-OCR-Q8_0.gguf` 950,433,408 B 与 `mmproj-GLM-OCR-Q8_0.gguf` 484,403,648 B，合计约 1.43 GB，存于数据目录 `models/ocr/`），均做官方固定 SHA-256 校验。
- GLM-OCR 子进程固定使用 `-c 8192 -np 1 -b 512 -ub 256 --flash-attn off -fit off -ngl 99` 与随机 `--api-key` 启动，按需拉起，闲置约 **180 秒**自动停止释放内存。

### 模型规格、许可证与存储目录

| 角色 | 模型 | 来源与许可证 | 说明 |
|---|---|---|---|
| **默认正文机翻** | **OPUS-MT en→zh CT2 int8**（`Zoowr/opus-mt-en-zh-ct2-int8`，基座 `Helsinki-NLP/opus-mt-en-zh`） | [Hugging Face](https://huggingface.co/Zoowr/opus-mt-en-zh-ct2-int8) · **Apache-2.0** | 约 80 MB、纯 CPU；默认 **hf-mirror → Hugging Face**，逐文件固定 SHA-256 |
| **llama 默认大模型** | **PLaMo 3 Translate 0.8B `Q4_K_M`**（`pfnet/plamo-3-translate-0.8b-GGUF`） | [Hugging Face](https://huggingface.co/pfnet/plamo-3-translate-0.8b-GGUF) · **PLaMo Community License** | 0.57 GB、约占内存 0.8 GB、速度快；已调优 PFML3 学术提示与字面量校验；默认 **ModelScope → hf-mirror → HF** |
| **可选高精度大模型** | **Hy-MT3 1.8B `Q8_0` / `Q4_K_M`**（`tencent/Hy-MT3-1.8B-GGUF`） | [Hugging Face](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) · **Apache-2.0** | 1.91 GB / 1.35 GB；默认 **ModelScope → hf-mirror → HF** |
| **可选大模型推理引擎** | `llama.cpp`（`llama-server`，`b13623`） | GitHub Release · **MIT** | 默认 **gh-proxy.com → ghproxy.net → GitHub**；只监听 `127.0.0.1` 带随机密钥；轻量 App 不打包它 |
| **可选图内 OCR**（默认全关） | **GLM-OCR Q8_0** + `mmproj`（`ggml-org/GLM-OCR-GGUF`） | [Hugging Face](https://huggingface.co/ggml-org/GLM-OCR-GGUF) · **MIT** | 按需下载到 `<数据目录>/models/ocr/`（约 1.43 GB），闲置自动卸载；仅非 Intel 版可用 |

模型权重全部**按需下载**，绝不提交到 Git，也绝不塞进轻量安装包。当前活跃 `<数据目录>` 由指针文件 `~/.academic-translator/data-location.json` 决定（或环境变量 `ACADEMIC_TRANSLATOR_DATA_DIR` 指定）。手动把匹配文件放进下面对应目录，只要字节大小与 SHA-256 匹配就会**原地复用、绝不重复下载**：

```text
<数据目录>/
├── models/
│   ├── ct2/opus-mt-en-zh-ct2-int8/   # OPUS-MT 默认机翻模型（config.json、model.bin、词表等，约 80 MB）
│   ├── plamo-3-translate-0.8b-Q4_K_M.gguf  # PLaMo GGUF（放在 models/ 根目录下）
│   ├── Hy-MT3-1.8B-Q8_0.gguf         # 可选 Hy-MT3 GGUF（也放在 models/ 根目录下）
│   └── ocr/                         # 可选 GLM-OCR 权重（GLM-OCR-Q8_0.gguf + mmproj）
└── runtime/
    ├── llama.cpp/llama-server       # 按需下载的本地大模型推理引擎（仅非 Intel 版）
    └── ocr-python/                  # 按需下载的 OCR Python 运行库（约 205 MB，仅非 Intel 版）
```

### 原生安装包构建、DMG 打包与跨机运行

构建内嵌 Python 3.12 运行时的轻量安装包（新电脑双击即用，无需预装 Python/后端/数据库）：

```bash
# Apple Silicon 轻量包（输出：native-macos/dist/Translex.app）
./native-macos/scripts/build_app.sh --bundle-runtime --out dist

# Intel x86_64 轻量包（输出：native-macos/dist-intel/Translex.app）
./native-macos/scripts/build_app.sh --bundle-runtime --arch x86_64 --out dist-intel

# 生成 DMG 安装镜像
hdiutil create -volname "Translex" -srcfolder native-macos/dist/Translex.app -ov -format UDZO native-macos/dist/Translex-arm64.dmg
hdiutil create -volname "Translex" -srcfolder native-macos/dist-intel/Translex.app -ov -format UDZO native-macos/dist-intel/Translex-Intel-x86_64.dmg
```

`build_app.sh` 直接用 `swiftc` 编译 Swift（Xcode 或 Command Line Tools 均可，最低部署目标 macOS 14.0），嵌入可搬迁 Python 3.12 并按「阿里云 → 清华 → PyPI」镜像顺序安装后端依赖，清理 `__pycache__` 并做本机 ad-hoc 签名。也可用 Xcode 打开 `native-macos/Translex.xcodeproj` 运行（非内嵌构建会自动向上定位仓库 `backend/` 与 `.venv`）。

**跨机分发签名说明**：本机 ad-hoc 签名没有 Apple Developer ID 证书，公开分发推荐 Developer ID + 公证：

```bash
./native-macos/scripts/build_app.sh --bundle-runtime --sign "Developer ID Application: ..." --notarize
```

如果把本机 ad-hoc 包拷到另一台 Mac，在拖入 `/Applications` 后执行一次去隔离属性即可正常双击：

```bash
xattr -dr com.apple.quarantine /Applications/Translex.app
```

## 5. 数据存放位置与代码分离

- 代码目录：项目所在文件夹（放源码、`.venv`、前端构建与说明文档；其中 `.data/` 仅存放随附的 `models/` 与 `runtime/` 共享模型/运行时缓存，不放数据库或个人文献）。
- 默认用户数据目录：`~/Library/Application Support/AcademicTranslator`
  - `academic_translator.db`：全部元数据、译文、修改历史与设置。
  - `pdfs/`：上传的原始 PDF（以文献 UUID 命名，内容永不覆盖）。
  - `models/`：模型文件（`models/ct2/` 默认 OPUS-MT 机翻权重，根下可选本地大模型 `.gguf`，`models/ocr/` 可选按需下载的 GLM-OCR 权重）。
  - `cache/`：页面渲染缓存（`pages/` 原页 JPEG、`translated_pages/` 版式译文页 JPEG，均可在「设置 → 数据与存储」中清理）。
  - `runtime/`：按需下载的本地 `llama.cpp` 二进制与 OCR 运行库组件（未使用时可为空）。
  - `backups/`：应用内创建的备份压缩包。
  - `logs/`：后端与 llama-server 运行日志（自动大小轮转）。
- 位置指针文件：`~/.academic-translator/data-location.json`。在「设置 → 数据与存储 → 迁移数据目录」中验证通过后原子更新；此后数据库、PDF、模型、运行时、缓存与日志全部读写新数据目录，重启自动指向新位置。
- 迁移成功后旧目录默认保留为安全备份副本（程序不再读写它）；迁移时若勾选“把原位置副本移入 macOS 废纸篓”，则会在切换确认通过后把旧目录移入 `~/.Trash`（可恢复，清倒废纸篓后释放空间），原路径不再残留。
- 环境变量 `ACADEMIC_TRANSLATOR_DATA_DIR` 可在特殊部署时显式指定数据目录（设置后该目录被锁定，需先移除该变量才可在界面迁移位置）。

## 6. 卸载与清理

1. 先退出应用：`./stop.sh` 或在终端按 `Ctrl+C`。
2. 备份需要保留的资料：可在退出前于「设置 → 数据与存储」创建备份（浏览器版可下载 `.zip` 到安全位置），或直接备份整个数据目录。
3. 删除代码目录即可移除程序与 `.venv`（代码与用户数据完全分离，不会误删数据）。
4. 如需彻底清理个人数据，确认不再需要后手动删除：
   - `~/Library/Application Support/AcademicTranslator`（或你迁移后的自定义数据目录）
   - `~/.academic-translator`（位置指针与后台运行 PID 记录）
