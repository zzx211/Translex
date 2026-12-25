<p align="right">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <img src="docs/readme-assets/logo.svg" alt="Translex logo" width="92" />
</p>

<h1 align="center">Translex</h1>

<p align="center">
  <strong>本地优先的学术双语阅读 —— 原生 PDFKit 极速体验或浏览器随开随用，每页、每句一一对应。</strong><br/>
  <sub>OPUS-MT 极速本地机翻 · PLaMo 3 / Hy-MT3 大模型 · 第三方 OpenAI 接口 · 可选按需 OCR · 版式与公式引用保留</sub>
</p>

<p align="center">
  <img alt="macOS · arm64 &amp; x86_64" src="docs/readme-assets/badge-platform.svg" height="22" />&nbsp;
  <img alt="React 18 · TypeScript" src="docs/readme-assets/badge-frontend.svg" height="22" />&nbsp;
  <img alt="Local-first" src="docs/readme-assets/badge-local.svg" height="22" />&nbsp;
  <img alt="OPUS-MT · PLaMo · Hy-MT3" src="docs/readme-assets/badge-models.svg" height="22" />
</p>

<p align="center">
  <a href="#为什么选择-translex">为什么</a> ·
  <a href="#两种客户端一览">客户端</a> ·
  <a href="#核心特性">特性</a> ·
  <a href="#界面截图">截图</a> ·
  <a href="#工作流原理">工作流</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#使用设置与第三方-api">使用与设置</a> ·
  <a href="#隐私与许可证">许可证</a>
</p>

<p align="center">
  <img src="docs/readme-assets/reader-bilingual.jpg" alt="Translex 双语阅读器" width="96%" />
</p>

---

## 为什么选择 Translex

- **默认够快，想要更好随时切。** 默认走 **OPUS-MT（CTranslate2 int8）** 机翻——约 80 MB、纯 CPU、**不需要启动 `llama-server`**。想更润色可一键切到 `llama.cpp` 上的 **PLaMo 3 0.8B** / **Hy-MT3 1.8B**，或任意 **OpenAI 兼容第三方 API**。
- **每页一一对应，每句一一对应。** 左页第 `N` 页对右页第 `N` 页连续滚动；鼠标**悬停不用点**即按固定 `sentence_id` 与行框在两侧精确高亮并浮出译文。
- **不该翻的一个字不动。** 公式、编号、引用、DOI、URL、代码和参考文献在进模型前保护，并以矢量内容原样保留——绝不画白块、绝不重新流式乱排。
- **你的修改永远是终稿。** 自动保存、撤销、历史回退、合并/拆分、非阻塞重译，`is_manually_edited + revision` 事务 CAS 锁保证后台任务**永远不覆盖人工终稿**。

---

## 两种客户端一览

| | **原生 macOS 应用**（`native-macos/`） | **浏览器版**（`./start.sh`） |
|---|---|---|
| 技术栈与渲染 | SwiftUI + AppKit + PDFKit 矢量双页；多文献标签栏 | React 18 + TypeScript + Tailwind；原页图像 + 定位文字层 |
| 安装 | 内嵌 Python 3.12 的轻量 `.app` / `.dmg`——**用户零依赖双击即用** | `./start.sh` 自动准备 `.venv` 与前端（国内 PyPI 镜像优先） |
| 设置页 | **完全一致的 6 栏目**（Intel 为 5 栏） | **完全一致的 6 栏目**（Intel 为 5 栏） |
| 支持矩阵 | **Apple Silicon**：全功能 · **Intel**：仅机翻 + 第三方 API（无 llama/OCR 字样） | 路线一致；通过同一个位置指针共享数据目录 |

两端共用同一引擎与数据库，并且可以共用同一数据目录下已在运行的后端侧车。

---

## 核心特性

| # | 特性 | 一句话说明 |
|---|---|---|
| 1 | **默认本地与隐私** | OPUS-MT 进程内 CPU 推理；可选 llama 严格监听 `127.0.0.1` 带随机密钥；国内镜像优先 + 固定 SHA-256。 |
| 2 | **每页对应与缩放** | 等宽并排连续滚动；从鼠标位置缩放（捏合 / `⌘`+滚轮 / 按钮）。 |
| 3 | **每句对应与悬停** | 1:1 对齐组 + 行框；悬停预览、点击编辑、跨页句分段追踪。 |
| 4 | **校订与回退** | 自动保存、撤销、历史恢复、恢复机翻、拆分合并、不阻塞重译。 |
| 5 | **公式引用保留** | 整单元保留 + 字面量保护 + 原位删改岛（只删可译文字指令）。 |
| 6 | **图内文字翻译** | 矢量标签全路线直翻免 OCR；可选 GLM-OCR 默认全关、各路线独立开关。 |
| 7 | **文献库与回收站** | 文件夹归类、自动论文名、筛选、撤销，原生回收站行内直接「恢复 / 彻底删除」。 |
| 8 | **第三方 API** | 独立「第三方 API」设置页；探测不改提供方，启用自动释放本地 llama。 |
| 9 | **安静灰色状态** | 覆盖率 `≥90%` 灰色「已完成」、`<90%` 灰色「待确认」；原因在「高级」、页数在 `⋯` 菜单。 |
| 10 | **多格式导出** | 中英对照/纯中/纯英 PDF、版式双页 PDF、Word、Markdown，含人工修改。 |

---

## 界面截图

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/sentence-hover.jpg" width="100%" alt="句级悬停" />
      <br/><sub><b>每句一一对应</b>——左右行框高亮联动 + 译文浮窗</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/formula-preservation.jpg" width="100%" alt="公式保留" />
      <br/><sub><b>公式原样保留</b>——公式原位像素级一致</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/figure-translation.jpg" width="100%" alt="图内翻译" />
      <br/><sub><b>图内标签原位翻译</b>——箭头框线原样不动</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/library.jpg" width="100%" alt="文献库" />
      <br/><sub><b>智能文献库</b>——文件夹归类、真实论文名、安静状态</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="native-macos/docs/screenshots/native-reader-multitab.jpg" width="100%" alt="原生阅读器" />
      <br/><sub><b>原生 PDFKit 多标签阅读</b>——矢量双页、快速切换</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/edit-popover.jpg" width="100%" alt="编辑弹窗" />
      <br/><sub><b>行内校订</b>——撤销、历史、重译、拆分合并</sub>
    </td>
  </tr>
</table>

---

## 工作流原理

<p align="center">
  <img src="docs/readme-assets/pipeline.svg" alt="Translex 翻译工作流" width="100%" />
</p>

Translex 把翻译绑定在**几何坐标与固定 `sentence_id`** 上：**版面解析与行框绑定 → 不可译项先行保护 → 三路线模型推理（OPUS-MT / 本地大模型 / 第三方 API）→ 四道强校验只重试坏句 → 矢量 PDF 原位回填 + CAS 人工锁**。

解析、模型层、校验、版式引擎与数据库设计细节见：[架构说明](docs/ARCHITECTURE.md)。

---

## 快速开始

**环境要求**：macOS 14+；浏览器源码运行需 Python 3.12+ 与 Node.js ≥ 20；内嵌运行时的原生 App **零预装要求**（无需装 Python/后端/数据库）。

**原生 macOS 应用 —— 构建内嵌运行时轻量包：**

```bash
# Apple Silicon（输出：native-macos/dist/Translex.app）
./native-macos/scripts/build_app.sh --bundle-runtime --out dist
```

**浏览器版（macOS）：**

```bash
./start.sh                 # 前台启动：自动装依赖构建并打开 http://127.0.0.1:8787
./start.sh --daemon --no-browser
./stop.sh                  # 安全停止
```

**模型与国内镜像一览**：默认 OPUS-MT（约 80 MB，hf-mirror 优先）；llama 默认型号 PLaMo 3 0.8B（约 0.57 GB）；可选 Hy-MT3、第三方 API 或按需 GLM-OCR（默认全关，仅非 Intel）。权重绝不进 Git，全部走国内优先镜像并做固定 SHA-256 校验。

原生打包 DMG、签名公证、数据目录规则与模型规格/存放目录详见：[安装说明](docs/INSTALL.md)。

---

## 使用、设置与第三方 API

- **文献库与阅读**：文件夹归类、自动论文名；悬停看译文、点击编辑；点 **退出编辑模式** 后左页可框选复制原文、点击 PDF 超链接；回收站支持恢复与确认后永久删除。
- **设置（两端一致的 6 栏目，Intel 为 5 栏）**：**本地机翻、本地大模型（仅非 Intel）、第三方 API、翻译偏好、数据与存储、高级**。各路线 OCR 开关在各自折叠的 **高级设置** 内**互相独立**。切换提供方若有闲置进程会弹出释放弹窗（**取消 / 保留运行并切换 / 释放并切换**），自行决定是否停止不再使用的模型进程。
- **第三方 OpenAI 兼容 API**：在「第三方 API」页填好地址/模型/密钥后点 **保存并启用**（密钥只存本机 SQLite、不回显明文）；**检测连接并获取模型** 只测连通与拉取模型列表，**不改变当前提供方**。

<p align="center">
  <img src="docs/readme-assets/third-party-api.jpg" alt="第三方 API 设置" width="80%" />
</p>

界面操作步骤、快捷键表、回收站细则与各栏目设置说明见：[使用手册](docs/USER_GUIDE.md)。

---

## 测试

```bash
npm run test:backend    # pytest（backend/tests）
npm run test:frontend   # Vitest（frontend/src/test）
npm test                # 后端 + 前端测试一起跑
npm run test:native     # Swift 全套测试与隔离侧车 E2E（native-macos/Tests）
```

所有测试使用**独立临时数据目录**与 mock/脚本模型提供方，不碰真实文献库也不下载大模型。原生 Swift 测试需要 Xcode/命令行工具及仓库 `.venv`。前端类型检查与生产构建用 `npm run build`。

---

## 隐私与许可证

- **本地数据**：PDF、SQLite、模型与备份全部保存在当前数据目录（指针 `~/.academic-translator/data-location.json`）。备份与校验迁移在 **设置 → 数据与存储** 操作，旧目录默认保留、绝不硬删。
- **网络与密钥**：纯本地路线不上传文本；**第三方 API** 会把带保护的句子文本发给你配置的接口。第三方 API Key **只存本机 SQLite**。
- **许可证**：[AGPL-3.0](LICENSE)（Copyright (c) 2026 zzx211；PyMuPDF 为 AGPL-3.0/商业双许可）。模型权重与内嵌中文字体各自许可证说明见：[第三方许可证](docs/THIRD_PARTY_LICENSES.md)。
