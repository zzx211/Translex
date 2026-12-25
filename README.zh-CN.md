<p align="right">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <img src="docs/readme-assets/logo.svg" alt="Translex logo" width="96" />
</p>

<h1 align="center">Translex</h1>

<p align="center">
  <strong>本地优先的学术双语阅读 —— 原生 PDFKit 极速体验或浏览器随开随用，每页、每句一一对应。</strong><br/>
  <sub>OPUS-MT 极速本地机翻 · PLaMo 3 / Hy-MT3 学术大模型 · 第三方 OpenAI 兼容接口 · 可选按需 OCR · 版式与公式引用完整保留</sub>
</p>

<p align="center">
  <img alt="macOS · arm64 &amp; x86_64" src="docs/readme-assets/badge-platform.svg" height="22" />&nbsp;
  <img alt="React 18 · TypeScript" src="docs/readme-assets/badge-frontend.svg" height="22" />&nbsp;
  <img alt="Local-first" src="docs/readme-assets/badge-local.svg" height="22" />&nbsp;
  <img alt="OPUS-MT · PLaMo · Hy-MT3" src="docs/readme-assets/badge-models.svg" height="22" />
</p>

<p align="center">
  <a href="#为什么选择-translex">为什么选择</a> ·
  <a href="#两种客户端">客户端</a> ·
  <a href="#界面与功能截图">截图</a> ·
  <a href="#翻译工作流原理">翻译原理</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#设置项原生与浏览器完全一致">设置</a> ·
  <a href="#第三方模型-api">第三方 API</a> ·
  <a href="#隐私与开源许可证">隐私与许可证</a>
</p>

<p align="center">
  <img src="docs/readme-assets/reader-bilingual.jpg" alt="Translex 双语阅读器" width="96%" />
</p>

---

## 为什么选择 Translex

读论文不该在**翻译质量、版式还原、隐私离线**之间三选一。
Translex 用几何坐标 + 固定 `sentence_id` 绑定解析 PDF，把中文**写回原 PDF 坐标**，紧挨不动分毫的原文页面并排显示。

- **默认够快，想要更好随时切。** 开箱默认走 **OPUS-MT（CTranslate2 int8）** 本地机翻——仅约 80 MB、纯 CPU 推理，**完全不需要启动 `llama-server`**。想更润色可一键切到 `llama.cpp` 上的 **PLaMo 3 Translate 0.8B** 或 **Hy-MT3 1.8B**，或任意 **OpenAI 兼容第三方 API**。
- **每页一一对应，每句一一对应。** 左页第 `N` 页永远对右页第 `N` 页，连续向下滚动不用翻页切换。每句在解析时就有永久 `sentence_id` 和行级坐标框，**鼠标移上去（不用点击）** 就在左右两页同时精确高亮对应行并浮出译文。
- **不该翻的一个字不动。** 公式、公式编号、数字/作者年引用、DOI、URL、代码标识符与参考文献列表在进模型前就被保护，在 PDF 中以矢量原样保留——绝不拿白块去盖公式和图。
- **你的修改永远是终稿。** 自动保存、撤销、历史版本回退、恢复机翻、合并/拆分句子、后台重译互不阻塞；`is_manually_edited + revision` 事务 CAS 锁保证后台任务**永远不会覆盖你的人工修改**。

---

## 两种客户端

| | **原生 macOS 应用**（`native-macos/`） | **浏览器版**（`./start.sh`） |
|---|---|---|
| 技术栈 | SwiftUI + AppKit + PDFKit + 内嵌 Python 侧车 | React 18 + TypeScript + Tailwind + FastAPI |
| 阅读渲染 | 左右两页都是 **PDFKit 矢量直绘 PDF**（任意放大倍率锐利，打开文档约 0.45 ms） | 原页 PDF 图像 + 原坐标矢量文字覆盖层 |
| 多文档切换 | **多文献标签栏**：固定 / 关闭 / 溢出菜单；鼠标悬停「文献库」快速切换最近文献 | 文献库导航与快速切换，SSE 实时进度与译文更新 |
| 设置页 | **完全一致的 6 栏目设置**（Intel 为 5 栏） | **完全一致的 6 栏目设置**（Intel 为 5 栏） |
| 交付形态 | 可打内嵌独立 Python 3.12 的轻量 `.app` / `.dmg`——**用户不需要安装任何 Python、后端或数据库** | `./start.sh` 自动创建 `.venv`、装依赖（国内 PyPI 镜像优先）并构建前端 |

两端共用**同一套**后端翻译引擎、SQLite 数据库结构、保护规则、数据位置指针以及备份/迁移管线。两端都通过 `~/.academic-translator/data-location.json` 找到**同一个数据目录**，并且可以**共用同一个已在运行的后端侧车**（通过 `instance-info.json` 自动发现并接管复用）：如果本机已有一个健康的后端服务在跑，原生 App 会直接接入它，不会重复起第二个后端进程。

---

## 核心功能一览

| 能力 | 具体表现 |
|---|---|
| **1. 默认完全本地、离线可用** | 默认 **CTranslate2 + OPUS-MT** 纯 CPU int8 机翻。可选本地大模型走 `llama.cpp`，严格只监听 `127.0.0.1` 并带随机端口和每次启动随机 API Key。权重与引擎按需下载（**ModelScope / hf-mirror / gh-proxy / 阿里云 PyPI 镜像优先，官方源兜底**，固定 SHA-256 强制校验），**绝不打包进 Git 仓库**。 |
| **2. 每页一一对应** | 左页第 `N` 页对右页第 `N` 页，等宽并排、连续上下滚动（无需翻页）。从鼠标所在位置放大缩小（触控板捏合、`⌘/Ctrl/Alt + 滚轮`、工具栏 `+/-`）。 |
| **3. 每句一一对应** | 解析时建立固定 `sentence_id` + 行框 + 1:1 `alignment_groups`。悬停即高亮两侧并显示译文浮窗，点击才进入编辑（或退出编辑进入阅读模式：左页框选复制原文、点超链接，右页点句复制译文）。跨页句保留各页片段绑定。 |
| **4. 可修改、可回退、可撤销** | 编辑自动保存 / 保存即关窗、撤销、完整历史版本回退、**恢复机翻**、合并/拆分对齐组、非阻塞后台重译（绝不覆盖人工终稿）。 |
| **5. 公式与引用原样保留** | 整单元 `preserved`（展示公式、参考文献条目）+ 行内字面量保护（LLM 用 `__AC0__` 占位符，OPUS-MT 按字面量区间分段直译只送正文片段）+ PDF **原位删改岛**（只删可译文字指令，`images=NONE, graphics=NONE` 且不画白块）。 |
| **6. 图内文字可翻译** | **原生矢量图标签**在所有路线都直接读取原文翻译回填，**不需要 OCR**。可选 **GLM-OCR** 位图识别**默认全关**，按需下载，并在「本地机翻 / 本地大模型 / 第三方 API」各自的折叠 **高级设置** 中**独立开关互不影响**。Intel 版完全不提供也不显示。 |
| **7. 文献库分文件夹归类、自动显示论文名** | 虚拟文件夹、外层仅列未分类文献、自动提取真实论文标题而非文件名（如显示 `Attention Is All You Need` 而不是 `1706.03762v7.pdf`）、搜索/状态/排序、批量移动、回收站可撤销（原生回收站行内直接显示「恢复」「彻底删除」按钮，永久删除前弹确认框，确认后删除本地 PDF、译文与修改记录且不可撤销）、阅读时悬停「文献库」快速切换。 |
| **8. 可接入第三方模型 API** | 任意 OpenAI 兼容 `/v1` 接口（局域网或公网）。独立的「第三方 API」设置页：**保存并启用**、不切换提供方的 **检测连接并获取模型**、**真实翻译自检**。启用第三方 API 会自动释放本地 llama 进程释放内存。 |
| **9. 克制的灰色状态提示** | 句级覆盖率 `≥90%`（或 `<90%` 用户确认后）统一安静灰色 **已完成**；`<90%` 未确认显示灰色 **待确认**。失败原因与日志集中在 **设置 → 高级**，绝不用刺眼红色横幅。非进行中不显示页数；已翻译页数与重试失败页都在文献行右侧 `⋯` 二级菜单里。 |
| **10. 多格式导出与下载** | 中英对照 PDF、纯中文 PDF、纯英文 PDF、**版式保留双页矢量 PDF**、Word（`.docx`）、Markdown（`.md`）——支持页码范围、包含人工修改终稿，全部本地生成。 |

---

## 界面与功能截图

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/sentence-hover.jpg" width="100%" alt="句级悬停对应" />
      <br/><sub><b>每句一一对应（悬停即见译文）</b>——左右真实绘制行框高亮联动 + 译文浮窗</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/formula-preservation.jpg" width="100%" alt="公式同区域保留对照" />
      <br/><sub><b>公式原样保留</b>——同一页同一区域对照：公式 (6)(7)(8) 像素级原位一致</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/citation-preservation.jpg" width="100%" alt="引用同区域保留对照" />
      <br/><sub><b>引用原样保留</b>——作者年份引用与编号引用原样嵌回中文句子</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/figure-translation.jpg" width="100%" alt="图内文字原位翻译" />
      <br/><sub><b>图内文字原位翻译</b>——写回原框，箭头与框线原样不动</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/library.jpg" width="100%" alt="文献库文件夹与自动题名" />
      <br/><sub><b>智能文献库</b>——文件夹与未分类分层展示，真实论文名 + 灰色安静状态</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/edit-popover.jpg" width="100%" alt="行内译文编辑" />
      <br/><sub><b>行内校订</b>——编辑弹窗支持撤销、历史、重译、拆分与合并</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="native-macos/docs/screenshots/native-reader-multitab.jpg" width="100%" alt="原生多标签 PDFKit 阅读器" />
      <br/><sub><b>原生 PDFKit 多标签阅读</b>——矢量页面、鼠标锚点缩放、多文献快速切换</sub>
    </td>
    <td width="50%" align="center">
      <img src="native-macos/docs/screenshots/native-library.jpg" width="100%" alt="原生文献库" />
      <br/><sub><b>原生文献库</b>——文件夹归类、自动论文题名、胶囊计数</sub>
    </td>
  </tr>
</table>

---

## 翻译工作流原理

Translex **不会**把 PDF 粗暴抽成纯文本翻完再重新流式排版，而是把翻译绑定在**几何坐标与句子 ID** 上。

<p align="center">
  <img src="docs/readme-assets/pipeline.svg" alt="Translex 翻译工作流架构图" width="100%" />
</p>

| 阶段 | 具体做法 | 为什么能保住“一一对应”与“不该翻的不翻” |
|---|---|---|
| **1. 结构化版面解析** | PyMuPDF 两遍读取：识别页眉页脚、正文中位字号与栏间沟槽，双栏按“先左后右”排序；断词连字符还原、跨页断句合并（`sentence_page_refs` 记录各页片段）。块分类为正文、公式、参考文献、图注、列表等。 | 每句在解析时就有固定 `sentence_id`、精确行框与 **1:1 `alignment_groups`**——不是翻完再拿字符串相似度硬凑。 |
| **2. 不可译项先行保护** | 整单元 `preserved`（公式、参考文献等，参考文献由 `preserve_references` 控制）不进模型；保护范围覆盖代码、URL、DOI、邮箱、LaTeX 与引用标签。普通数字留在自然语境送译，改为译后校验，避免塞满占位符破坏语法。 | 引用、DOI、URL、公式与参考文献不会被模型改写成破碎句子。 |
| **3. 三条翻译路线，同一管线** | **OPUS-MT（默认）：** `segment_text_for_nmt` 把受保护字面量硬切出去，只把纯文本片段交给 CTranslate2 int8 在 CPU 上翻译（beam 1/2/4），译后把字面量原样拼回。**本地大模型（`llama_cpp`）：** PLaMo 走官方 PFML3 提示格式直连补全接口（`temperature=0`、紧凑 `max_tokens`、连字符清洗与字面量校验、默认 4 路并发调优）；Hy-MT3 走规则前缀缓存 + JSON 批次输出（支持双槽并发）。**第三方 API：** OpenAI 兼容 `/v1/chat/completions`（`httpx`）。 | 三条路线互不污染 OCR 开关与常驻进程；切换由统一的释放规则显式管理。 |
| **4. 译后强校验与分层重试** | 每批校验：① 受保护字面量/占位符恰好出现一次且无残留；② 数值一致（Decimal 归一化，兼容 `125万` ↔ `1,250,000`）；③ 化学式/型号代码原样保留；④ 确实译成中文（防英文原样退回）。只有坏句进入下一轮重试（拆小批 → 无 JSON 纯文本单句直译兜底）；坏输出绝不覆盖可用旧译文。 | 截断、幻觉、漏数值或英文冒充在进入页面前就被拦下。 |
| **5. 原位回填与 CAS 人工锁** | 在 PDF 内容流上只删可译文字指令（`images=NONE, graphics=NONE`、`fill=False`），图片与矢量箭头像素级保留；中文按紧凑原行槽位二分适配字号、零重叠检查，按真实非空白绘制字符偏移算出 `translated_boxes`。入库同一事务重读 `is_manually_edited` 与 `revision`。 | 悬停高亮与画面像素严格一致，译文不压公式，后台重译永远不碰你的人工终稿。 |

**字面量保护小例子：**

```text
原文   : ... shown in Figure 1, respectively (Vaswani et al., 2017) [1] via https://arxiv.org/abs/1706.03762.
LLM    : ... shown in Figure 1, respectively __AC0__ __AC1__ via __AC2__.   (OPUS-MT：字面量直接切出，只送正文片段)
校验   : 占位符/字面量区间逐一原样还原 -> 0 遗漏，数值与 DOI 完整
```

---

## 快速开始

### 从旧版本升级注意（重要变更）

如果你之前用过早期版本，以下是有意的破坏性调整：

- **默认翻译路线改为 OPUS-MT 机翻（`ct2_nmt`）**：约 80 MB CTranslate2 int8 纯 CPU 推理，无需启动 `llama-server`。本地大模型（`llama`）路线的默认型号改为 **PLaMo 3 0.8B**（仍可选 `Hy-MT3 1.8B Q8_0`）。
- **词库（术语表）功能已彻底移除**：首次启动时若检测到旧的 `glossary_terms` 表，会先自动把全部旧词条导出到 `<数据目录>/backups/glossary_terms_removed_backup_*.csv` 再删除数据表。你的译文和人工修改记录**绝不受影响**。
- **设置统一为 6 个栏目**（Intel 版为 5 栏）：旧的「本地模型」页拆分为「本地机翻」「本地大模型」「第三方 API」；旧的「数据管理」改名为「数据与存储」。浏览器版的「主题」与「悬停联动高亮」开关从设置里移到了阅读器顶部工具栏的 **「显示」菜单**。已删掉 `学术严谨/自然流畅` 文体选择与字号/行距等无效滑块。
- **OCR 改为默认全关、按路线独立开启**：早期版本自动跑图内 OCR 的行为已关闭。若你需要位图文字识别，请到对应路线页面底部折叠的 **高级设置** 里单独开启并下载组件；原生矢量图标签永远直接翻译、不需要 OCR。

### 方式 A —— 原生 macOS 应用（SwiftUI + PDFKit）

- 支持 **Apple Silicon (`arm64`)** 完整版与 **Intel (`x86_64`)** 精简版。
  - **Apple Silicon**：OPUS-MT 机翻 + 本地 `llama.cpp` 大模型 + 第三方 API + 可选 GLM-OCR。
  - **Intel**：仅 OPUS-MT 机翻 + 第三方 API；本地 llama 与 OCR **既不打包也不出现在界面任何位置**。
- **构建内嵌运行时的轻量 `.app`（下载双击即用，内嵌独立 Python 3.12 与后端，不打包模型权重）：**

  ```bash
  # Apple Silicon 轻量发布包（输出：native-macos/dist/Translex.app）
  ./native-macos/scripts/build_app.sh --bundle-runtime --out dist

  # Intel x86_64 轻量发布包（输出：native-macos/dist-intel/Translex.app）
  ./native-macos/scripts/build_app.sh --bundle-runtime --arch x86_64 --out dist-intel
  ```

  `build_app.sh` 直接用 `swiftc` 编译 Swift（Xcode 或 Command Line Tools 均可，最低部署目标 macOS 14.0），嵌入可搬迁的 Python 3.12 运行时并按「阿里云 → 清华 → PyPI」镜像顺序安装后端依赖、清理 `__pycache__` 并做本机 ad-hoc 签名。
- **生成 DMG 安装镜像：**

  ```bash
  hdiutil create -volname "Translex" -srcfolder native-macos/dist/Translex.app -ov -format UDZO native-macos/dist/Translex-arm64.dmg
  hdiutil create -volname "Translex" -srcfolder native-macos/dist-intel/Translex.app -ov -format UDZO native-macos/dist-intel/Translex-Intel-x86_64.dmg
  ```

- **Xcode 工程**：用 Xcode 打开 `native-macos/Translex.xcodeproj` 直接 Run。非内嵌开发构建下 `SidecarManager` 会自动向上定位仓库的 `backend/` 与 `.venv/bin/python`。
- **跨机运行未做苹果 Developer ID 公证的包**：本机 ad-hoc 签名没有 Apple 开发者证书，公开分发推荐用 Developer ID + 公证（`./native-macos/scripts/build_app.sh --bundle-runtime --sign "Developer ID Application: ..." --notarize`）。如果你把本机 ad-hoc 构建拷到另一台 Mac 上运行，拖进 `/Applications` 后执行一次去隔离属性即可：
  ```bash
  xattr -dr com.apple.quarantine /Applications/Translex.app
  ```

### 方式 B —— 浏览器版（macOS）

**环境要求**：macOS；Python 3（建议 3.12+）；Node.js ≥ 20 与 npm。

```bash
# 前台启动（自动用国内优先镜像装 .venv 依赖、构建前端、doctor 自检并打开浏览器）
./start.sh

# 后台守护进程方式运行（不自动弹浏览器）
./start.sh --daemon --no-browser

# 安全停止（保存任务进度、停止模型进程）
./stop.sh
```

也可以在访达双击 **`start.command`** / **`stop.command`**。启动后访问 **`http://127.0.0.1:8787`**（默认端口被占用会自动挑空闲端口并打印）。

### 模型与国内优先下载源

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

### 开发模式（热更新）

```bash
npm run dev
# 前端单独开发（连已在 8787 运行的后端）：
npm --prefix frontend run dev -- --host localhost --port 7100
```

---

## 设置项（原生与浏览器完全一致）

原生 SwiftUI 设置与浏览器设置拥有**完全一致的左侧栏目顺序与名称、分区标题、字段、按钮文案与切换规则**：

| 栏目 | 内容 |
|---|---|
| **本地机翻** (`nmt`) | 默认路线（标题旁带「默认路线」蓝胶囊）。推理引擎就绪状态、OPUS-MT 下载/重下/`设为默认机翻`、未安装自动下载开关、速度与精度档位（`快速（贪心解码）`/`均衡（默认）`/`高质量（宽束搜索）`）、真实翻译自检。折叠 **高级设置** 内放本路线独立 OCR 面板（仅非 Intel 显示）。 |
| **本地大模型** (`llm`，仅非 Intel 显示) | 本地推理状态、`改用本地大模型`、模型目录（PLaMo 3 默认本地型号 / Hy-MT3 Q8 / Q4）下载与切换、并发批数（1/2）与每批句数（5/8/10）、启动/停止/真实翻译自检。折叠 **高级设置** 内放本路线独立 OCR。 |
| **第三方 API** (`external`) | Base URL、模型 id、接口可用模型下拉、密码框 API Key（可清除、永不回显明文）。按钮顺序固定：**保存并启用**、**检测连接并获取模型**（连通成功保存连接信息但**绝不改变当前提供方**）、**真实翻译自检**。折叠 **高级设置** 内放本路线独立 OCR。 |
| **翻译偏好** (`translation`) | **参考文献列表默认保留原文**（`preserve_references`）——对**机翻、本地大模型、第三方 API 全部三条路线**都真实生效。 |
| **数据与存储** (`data`) | 数据目录与「在访达中打开」、分类占用统计与「数据库完整性检查通过」、清理预览与导出缓存、本地备份（**立即创建备份 / 校验 / 恢复**，支持上传 `.zip` 恢复，浏览器另有下载链接）、安全迁移数据目录（可选把旧副本移入废纸篓，绝不硬删）、纯本地与隐私说明。 |
| **高级** (`advanced`) | 非打扰式翻译未成功原因与日志：覆盖率、未成功句原因摘要、页级错误、近期后端异常日志（每 10 秒自动刷新），支持 **重试失败页** 和 **确认视为已完成**——全部灰色中性样式。 |

**三路独立 OCR 开关与「释放进程」切换弹窗：**
每条路线有各自的 OCR 开关（`ocr_enabled_nmt` / `ocr_enabled_llama` / `ocr_enabled_api`，默认全关）。在一条路线的「高级设置」里改开关只写本路线标志位，**绝不改动另外两条路线**。
当切换提供方后原路线的进程不再被新路线使用（从 `llama_cpp` 切到非 llama 路线 → 本地 llama 翻译服务；原路线开了 OCR 而新路线没开 → OCR 识别模型），两端都会弹出 **「切换翻译路线：释放不再使用的模型进程？」**，按钮为 **取消 / 保留运行并切换 / 释放并切换**：
- **释放并切换**：只停止弹窗里列出的进程再切换（传 `auto_stop_llama=false`，避免后端重复杀进程）。
- **保留运行并切换**：保持它们继续留在内存里，同样传 `auto_stop_llama=false`（OPUS-MT 下载与自检也遵守此参数，绝不误杀你保留的 llama 进程）。
- **切往第三方 API**：本地 llama 按产品规则必定释放，因此弹窗**不会**把 llama 列为可保留项，只会在有闲置 OCR 模型时询问 OCR 去留。

---

## 第三方模型 API

<p align="center">
  <img src="docs/readme-assets/third-party-api.jpg" alt="第三方 API 设置页" width="88%" />
</p>

1. 打开左侧栏 **设置 → 第三方 API**。
2. 填写 **第三方 API 地址（Base URL）**（如 `http://192.168.1.100:8888/v1`）、**模型名称（model id）**（如 `Hy-MT3-7B-Q4_K_M`）和 **API Key**（只存在本机 SQLite 里、不回显明文；留空保持原密钥，点「清除」删除）。
3. 点 **保存并启用** 开始使用；或先点 **检测连接并获取模型** 验证连通性并拉取模型下拉列表（**不会**悄悄切换当前提供方）。再点 **真实翻译自检** 查看真实样例译文。

**安全约束：**
- 启用第三方 API 会立即停止正在运行的本地 `llama.cpp` 翻译服务，并阻止后台任务在第三方启用期间自动拉起它。
- 切回本地：进入 **本地大模型 → 改用本地大模型** 或 **本地机翻 → 设为默认机翻**（若涉及旧进程闲置，按上面的释放弹窗规则处理）。
- 所有路线共用**同一套**字面量保护、译后校验、参考文献保留与 CAS 人工修改保护引擎。

---

## 快捷键与交互（浏览器版）

| 操作 | 方式 |
|---|---|
| 看某句译文 | 鼠标移到句子上即可（不用点）；移开即消失 |
| 编辑与复制/超链接切换 | **编辑模式**：点击弹编辑框；**阅读模式**（点「退出编辑模式」）：左页框选复制原文、点击 PDF 超链接跳转，右页点句复制译文 |
| 主题与悬停高亮开关 | 阅读器顶部工具栏 **显示** 菜单（`阅读显示设置`）：浅色 / 深色 / 跟随系统主题 + 悬停联动高亮与译文浮窗开关 |
| 从鼠标处缩放 | 触控板捏合、`⌘`/`Ctrl`/`Alt` + 滚轮、工具栏 `+/-`（左右两侧都以光标下那一页那一侧为锚点） |
| 适应宽度 | 工具栏 **适应宽度** 或 `⌘/Ctrl + 0` |
| 搜索 | `/` 文献库全局搜索；`⌘/Ctrl + F` 阅读器内搜索 |
| 看具体页数 / 重试失败页 | 文献行右侧 `⋯` 二级菜单（非进行中不在列表行内显示页数） |

---

## 测试与质量保障

```bash
# 后端 pytest（解析、排版、保护、PLaMo PFML3、OPUS-MT 机翻、翻译、编辑、覆盖率规则、迁移、提供方等）
npm run test:backend

# 前端单元与两端一致性测试（Vitest + Testing Library：设置一致、OCR 独立、释放弹窗、阅读编辑等）
npm run test:frontend

# TypeScript 类型检查与生产构建
npm run build

# 后端 + 前端测试一起跑
npm test

# 原生 Swift 全套测试（纯逻辑、隔离真实侧车 E2E、交互缩放、编辑器语义、设置一致性、实时 SSE）
npm run test:native
# 等价于：./native-macos/scripts/run_tests.sh
```

测试目录分布：`backend/tests/`（pytest 测试）、`frontend/src/test/`（Vitest 测试）、`native-macos/Tests/` 与 `native-macos/scripts/run_tests.sh`（Swift 测试与安装包验证）。历史遗留的浏览器旧 E2E 脚本（`e2e/`）**不包含在开源软件分发中**。上述所有测试都使用**独立临时数据目录**与 mock/脚本模型提供方，绝不触碰你的真实文献库，也不会下载数 GB 的真实模型。运行 Swift 测试与 `run_tests.sh` 需要 Xcode 或 Command Line Tools，以及仓库内创建好的 `.venv` Python。

---

## 项目结构

```text
.
├── backend/                     # FastAPI 后端（Python）
│   ├── app/
│   │   ├── api/                 # HTTP 路由：文献库、阅读器、模型与系统/数据/诊断
│   │   ├── services/            # 解析、保护、翻译、NMT(CT2)、模型管理、版式、OCR、导出、数据管理
│   │   ├── schema.sql, db.py    # SQLite 表结构与事务封装
│   │   ├── assets/              # 内嵌的预子集化快路径中文字体（cjk_fast_base.ttf，约 6.4 MB）
│   │   ├── config.py, events.py # 数据位置指针配置与 SSE 总线
│   │   └── main.py, asgi.py     # FastAPI 装配与 ASGI 入口
│   └── tests/                   # pytest 测试集
├── frontend/                    # React 18 + TypeScript + Vite + Tailwind（浏览器客户端）
│   ├── src/
│   │   ├── pages/               # LibraryPage、ReaderPage、SettingsPage
│   │   ├── components/          # Shell、reader/*、settings/*（路线面板、OCR 面板、切换弹窗）、ui/*
│   │   ├── context/ lib/        # 全局状态、API 客户端、providerSwitch 纯函数规则
│   │   └── test/                # Vitest 单测与两端一致性测试
│   └── dist/                    # 生产构建（由后端托管，不进 Git）
├── native-macos/                # 纯原生 macOS 客户端（SwiftUI + AppKit + PDFKit）
│   ├── Translex/                # Swift 源码（Views、State、Networking、Sidecar、Core、Models）
│   ├── packaging/               # Info.plist、entitlements、AppIcon
│   ├── scripts/                 # build_app.sh、run_tests.sh
│   ├── Tests/                   # Swift 与 Python 测试及安装包验证脚本
│   └── Translex.xcodeproj/      # Xcode 工程（也可用 scripts/build_app.sh 直接构建）
├── scripts/                     # start.sh、stop.sh、doctor.py、dev.mjs、instance_query.py、build_cjk_fast_font.py（开发期字体子集生成脚本）
├── docs/                        # 使用手册、架构说明、安装指南、第三方许可证与 README 配图
├── start.sh / stop.sh           # 转发到 scripts/ 的启动壳脚本
├── start.command / stop.command # macOS 双击启动/停止脚本
└── package.json                 # 根目录快捷命令
```

---

## 隐私与开源许可证

| 项目 | 位置与规则 |
|---|---|
| 数据目录位置指针 | `~/.academic-translator/data-location.json`（可用环境变量 `ACADEMIC_TRANSLATOR_POINTER_FILE` 覆盖）。默认数据目录为 `~/Library/Application Support/AcademicTranslator`（迁移后按指针走）。 |
| 文献与数据库文件 | 全部保存在当前数据目录内：`academic_translator.db`、`pdfs/`、`backups/`、`exports/`、`cache/`、`logs/`。 |
| 安全迁移数据目录 | **设置 → 数据与存储 → 迁移数据目录** 执行“复制 → SHA-256 与 SQLite 完整性校验 → 原子切换位置指针”，默认完整保留旧目录（可选移入 macOS 废纸篓，绝不直接硬删）。 |
| 纯本地模式网络边界 | OPUS-MT 在进程内 CPU 运行；本地 `llama-server` 严格只监听 `127.0.0.1` 并带随机密钥。网络仅用于按需下载模型/引擎/依赖包（均做 SHA-256 校验）。 |
| 第三方 API 模式网络边界 | 启用第三方 API 时，带字面量保护的句子文本会发送到你配置的第三方接口去翻译。严格保密稿件请使用纯本地路线。 |
| API 密钥与本地机密 | 第三方 API 密钥**只保存在本机 SQLite 数据库**，接口返回设置时只给「是否已存密钥」标记、永不回传明文，界面也不回显。本地 `llama-server` 使用每次启动随机生成的内存密钥。 |

- **源码许可证**：[AGPL-3.0](LICENSE) —— Copyright (c) 2026 zzx211。核心 PDF 解析库 `PyMuPDF` 采用 AGPL-3.0（或向 Artifex 购买商业许可），因此开源分发与衍生作品须遵循 AGPL-3.0。
- **第三方组件与模型权重许可证**：见 [docs/THIRD_PARTY_LICENSES.md](docs/THIRD_PARTY_LICENSES.md)。OPUS-MT 权重为 Apache-2.0；GLM-OCR 权重为 MIT；Hy-MT3 权重为 Apache-2.0；**PLaMo 3 Translate 权重采用 [PLaMo Community License](https://plamo.preferredai.jp/info/plamo-community-license-en)**（使用前请阅读其官方条款）。本仓库不再分发任何模型权重文件。
- **内嵌字体说明**：`backend/app/assets/cjk_fast_base.ttf`（随源码与安装包分发）是从 macOS `STHeiti Medium.ttc` 预子集化生成（约 8,000 字形）的快路径字体；超出字符集的罕见字会在本机回退读取系统字体。该字体源自 Apple 系统字体，若将二进制安装包用于商业再分发请先确认字体授权条款（详见 [第三方许可证说明](docs/THIRD_PARTY_LICENSES.md)）。
- **更多文档**：[使用手册](docs/USER_GUIDE.md) · [架构说明](docs/ARCHITECTURE.md) · [安装指南](docs/INSTALL.md) · [原生客户端说明](native-macos/README.md)
