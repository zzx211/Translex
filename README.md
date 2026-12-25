<p align="center">
  <img src="docs/readme-assets/logo.svg" alt="Translex logo" width="92" />
</p>

<h1 align="center">Translex</h1>

<p align="center">
  <strong>本地优先的学术双语阅读与校订 —— 每页一一对应，每句一一对应。</strong><br/>
  <sub>免费开源 · Mac 原生客户端下载即用 · 本地机翻默认零配置 · 公式与引用原样保留</sub>
</p>

<p align="center">
  <img alt="macOS · Apple Silicon &amp; Intel" src="docs/readme-assets/badge-platform.svg" height="22" />&nbsp;
  <img alt="Local-first" src="docs/readme-assets/badge-local.svg" height="22" />&nbsp;
  <img alt="OPUS-MT · PLaMo · Hy-MT3" src="docs/readme-assets/badge-models.svg" height="22" />&nbsp;
  <img alt="AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-blue.svg" height="22" />
</p>

<p align="center">
  <a href="#我们的优势">我们的优势</a> ·
  <a href="#细节展示">细节展示</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#使用与设置">使用与设置</a> ·
  <a href="#隐私与许可证">隐私与许可证</a>
</p>

<p align="center">
  <img src="docs/readme-assets/translex-demo.gif" alt="Translex 原生客户端完整流程演示：从文献库打开论文、翻页对照、句级对应、修改译文到导出" width="96%" />
</p>

<p align="center">
  <sub><em>Translex</em> 取自 <em>Trans</em>（跨越、转换）与 <em>Lex</em>（文字、词根），寓意跨越语言而不失学术本意——定位为本地优先、逐页逐句精准对应的学术双语阅读与校订工具。</sub><br/>
  <a href="https://github.com/zzx211/Translex/releases/latest"><strong>下载 Mac 安装包</strong></a> &nbsp;·&nbsp; <a href="#快速开始">快速开始</a>
</p>

---

## 我们的优势

1. **完全本地化路线，免费开源，下载即用。** 默认走 OPUS-MT 本地机翻，纯 CPU 离线推理、无需启动大模型服务；想换更好的表达可随时切本地大模型（PLaMo 3、Hy-MT3）或第三方 API。代码以 AGPL-3.0 开源，Mac 原生安装包内嵌轻量运行环境，**不需要自己装 Python、数据库或后端**，下载拖进应用程序双击即用。
2. **简洁干净的界面。** 大面积留白与浅灰底、单一品牌蓝强调色、文件夹与文献清晰分区，列表状态统一用安静的灰色胶囊，不弹刺眼红字；阅读页只有纯粹的双语对照版面。
3. **Mac 原生应用，调用系统底层 PDFKit，加载极快。** 原生客户端用 SwiftUI + PDFKit 直接渲染矢量页面，不是网页套壳，也不把 PDF 栅格化成图片；已打开文献的标签常驻挂载，切标签不重新加载。本机实测数据如下（MacBook Air，15 页 / 307 句已译完论文，Release 构建）：

   | 实测项目 | 实测结果 |
   |---|---|
   | PDFKit 打开本地原始 PDF 文件 | 中位 **0.37 ms**（首页 2× 矢量绘制中位 **1.04 ms**） |
   | 全新启动 App 后首次双击打开到首屏双语矢量页就绪 | 中位 **0.80 s**（3 次实测 1.03 s / 0.80 s / 0.80 s） |
   | 关闭标签后重新打开（新建阅读视图、热缓存） | 中位 **0.28 s**（4 次实测 0.25–0.29 s） |
   | 演示实录中再次双击打开的热缓存耗时 | **270 ms** |
   | 已打开的标签之间来回切换 | **常驻挂载，零 PDF 重载即时切换** |

   页面加载与模型推理完全解耦，翻页和缩放不吃翻译算力。
4. **不仅同页对应，还同句对应。** 左页第 N 页与右页第 N 页并排连续滚动，像看普通 PDF 一样直接上下翻；鼠标停在**任意一句原文**上不用点击，左侧原句与右侧译文句同时亮起蓝框并浮出译文卡片；按住 ⌘/Ctrl 滚轮或触控板捏合可从鼠标处放大局部细看。
5. **支持手动修改，可复原，可追溯。** 点击句子弹出编辑卡片，点「保存」（或 ⌘S）自动关窗并刷新右侧译文；提供**撤销、历史版本一键恢复、恢复机翻、合并/拆分与重译**。你手动改过的句子会被单独保护，后台翻译和普通重译都不会偷偷覆盖它。
6. **图片也能翻译，并一一对应保留图原貌。** 图中原生矢量文字标签不依赖 OCR 就能直接原位翻成中文；需要识别位图图片里的文字时，可在对应路线的「高级设置」里按需开启图内文字识别（默认关闭、各路线互不影响，Apple Silicon 版提供）。图框、箭头、布局与配色原样保留，公式、引用编号、URL、DOI 和参考文献默认也不动。
7. **支持多种形式导出。** 中英对照 PDF（重排版）、纯中文 PDF、纯英文 PDF、版式对照双页 PDF（左原页 + 右译文）、Word 文档（`.docx`）和 Markdown（`.md`）六种格式，生成后弹出系统保存框即可保存，且包含你的全部人工修改。

---

## 细节展示

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/sentence-hover.jpg" width="100%" alt="每句一一对应" />
      <br/><sub><b>每句一一对应</b>——悬停原句，两侧行框同步高亮并浮出译文</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/formula-preservation.jpg" width="100%" alt="公式原样保留" />
      <br/><sub><b>公式原样保留</b>——公式不送模型改写，原位保持原格式</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/figure-translation.jpg" width="100%" alt="图内文字原位翻译" />
      <br/><sub><b>图内文字翻译</b>——标签在图框内原位翻译，框线与布局不动</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/citation-preservation.jpg" width="100%" alt="引用与参考文献保留" />
      <br/><sub><b>引用与参考文献保留</b>——引用编号与文末文献默认留原文</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/library.jpg" width="100%" alt="文献库归类" />
      <br/><sub><b>文献库归类</b>——文件夹分组、自动显示论文名、安静状态标签</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/history-modal.jpg" width="100%" alt="修改历史回退" />
      <br/><sub><b>修改可回溯</b>——每次人工修改留有历史，可一键恢复旧版本</sub>
    </td>
  </tr>
</table>

### 翻译工作流

<p align="center">
  <img src="docs/readme-assets/pipeline.svg" alt="Translex 翻译工作流" width="100%" />
</p>

Translex 不把整页当图片硬翻，而是把翻译绑定在**原页面的句子与几何坐标**上：

1. **解析与定位**：解析原 PDF 的文字块、句子与行级坐标框，建立左右页逐句对应关系，把每句译文放进它自己的位置。
2. **保护不该翻译的内容**：公式、LaTeX、引用编号、URL、DOI、代码与变量在进入模型前先做保护标记；参考文献列表默认整条保留原文；纯矢量图内文字标签单独抽取翻译。
3. **按所选路线推理**：按你当前选择的路线翻译——默认 OPUS-MT 本地机翻（快、零显存占用），或本地大模型（PLaMo 3 / Hy-MT3），或第三方 OpenAI 兼容接口。需要识别位图图片文字时，仅在该路线开启了图内识别的分支上调用 OCR。
4. **校验与矢量回填**：自动检查漏翻、异常重复或保护符丢失，只对出问题的句子补译重试；最后按原坐标把译文写回**矢量 PDF 版式**（绝不贴白块遮盖），并对人工修改过的句子加保护锁，保证手动终稿不被后台任务覆盖。

完整的解析、保护、版式与数据层设计见技术向文档：[架构说明](docs/ARCHITECTURE.md)。

---

## 快速开始

### 方式一：直接下载 Mac 客户端（推荐，普通用户首选）

1. 打开 [GitHub Releases 最新版](https://github.com/zzx211/Translex/releases/latest)：
   - **Apple Silicon（M 系列芯片）**：下载 `Translex-v...-AppleSilicon.dmg`，支持本地机翻、本地大模型、第三方 API 及可选图内识别。
   - **Intel 芯片**：下载 `Translex-v...-Intel.dmg`，支持本地机翻与第三方 API。
2. 打开 `.dmg`，把 **Translex** 拖进「应用程序」文件夹；首次启动若提示无法确认开发者，在访达中右键图标选「打开」即可。
3. 打开后直接把 PDF 拖进窗口即可开始读译；默认使用本地机翻，模型在首次翻译时自动下载，全程无需任何命令行操作。

### 方式二：从源码启动浏览器版

macOS 上装有 Python 3.12+ 与 Node.js 20+ 时，在仓库根目录执行：

```bash
./start.sh        # 自动准备依赖、构建前端并打开 http://127.0.0.1:8787
./stop.sh         # 停止服务
```

模型规格、国内镜像、数据目录默认位置以及原生安装包构建方式见：[安装说明](docs/INSTALL.md)。

---

## 使用与设置

- **文献库**：支持文件夹归类（外层「全部文献」只显示未分类文献）、「最近阅读」、搜索与排序、回收站恢复与彻底删除；行尾 **⋯** 二级菜单里查看已翻译页数、重试失败页。
- **阅读与编辑**：默认编辑模式下悬停看对应译文、点击改译文；点「退出编辑模式」后可自由框选复制原文、点击文内超链接。顶部多标签同时打开多篇文献，**⌘F** 可在当前文献内搜索原文或译文。
- **设置**：独立设置窗口，左侧功能栏包含 **本地机翻、本地大模型（仅 Apple Silicon）、第三方 API、翻译偏好、数据与存储、高级** 六个栏目，左上角「返回」回到打开设置前的页面：
  - **第三方 API**：填好地址（Base URL）、模型名称和 API Key 后，「检测连接并获取模型」只测连通与拉列表、不切换当前翻译方式；「保存并启用」才会切换并自动停掉本地大模型。密钥只保存在本机、不回显明文。
  - **翻译偏好**：「参考文献列表默认保留原文」默认开启。
  - **切换释放提示**：切换翻译路线时，若有旧模型或旧图内识别进程在新路线用不到，会弹窗让你选「取消 / 保留运行并切换 / 释放并切换」。
  - **高级**：集中查看低覆盖率「待确认」文献的失败原因与页级说明，可一键重试失败页或确认视为已完成。

具体操作步骤、快捷键表、历史回退与备份迁移教程见：[使用手册](docs/USER_GUIDE.md)。

---

## 隐私与许可证

- **本地优先**：默认本地机翻与本地大模型都在本机离线运行，论文文本不上传云端；PDF、数据库、模型与备份保存在当前数据目录，可在「设置 → 数据与存储」创建备份或安全迁移位置。
- **第三方 API 提醒**：选择第三方 API 时，正文句子会发送给你配置的第三方接口服务器，请根据论文保密程度选择路线；API Key 只保存在本机。
- **许可证**：本项目以 [AGPL-3.0](LICENSE) 开源（Copyright (c) 2026 zzx211）。内嵌运行时组件、第三方库、字体与模型权重的许可说明见：[第三方许可证](docs/THIRD_PARTY_LICENSES.md)。
