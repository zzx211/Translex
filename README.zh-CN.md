<p align="right">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <img src="docs/readme-assets/logo.svg" alt="Translex Logo" width="104" />
</p>

<h1 align="center">Translex</h1>

<p align="center">
  <strong>本地优先的学术双语阅读器 —— 版式不动，页页对应、句句对应。</strong><br/>
  <sub>macOS 本地离线可用 · 大模型 + OCR 双路翻译 · 保留人工校订的科研工作流</sub>
</p>

<p align="center">
  <img alt="macOS · Apple Silicon" src="docs/readme-assets/badge-platform.svg" height="22" />&nbsp; <img alt="FastAPI · Python" src="docs/readme-assets/badge-backend.svg" height="22" />&nbsp; <img alt="React 18 · TypeScript" src="docs/readme-assets/badge-frontend.svg" height="22" />&nbsp; <img alt="local-first" src="docs/readme-assets/badge-local.svg" height="22" />&nbsp; <img alt="Hy-MT3 · GLM-OCR" src="docs/readme-assets/badge-models.svg" height="22" />
</p>

<p align="center">
  <a href="#为什么选-translex">为什么选 Translex</a> ·
  <a href="#界面与功能截图">界面截图</a> ·
  <a href="#翻译工作流原理">工作流原理</a> ·
  <a href="#快速开始macos">快速开始</a> ·
  <a href="#第三方模型-api">第三方模型</a> ·
  <a href="#快捷键与交互">快捷键</a> ·
  <a href="#隐私与数据位置">隐私与数据</a>
</p>

<p align="center">
  <img src="docs/readme-assets/reader-bilingual.jpg" alt="Translex 双语阅读器" width="96%" />
</p>

---

## 为什么选 Translex

阅读英文学术论文，不该在**翻译质量、原版排版、隐私安全**之间三选一。
Translex 在你的 Mac 本地运行专用翻译模型与视觉 OCR 管线，把中文**原位写回 PDF 版面**，与左侧原始页面并排对照。

- **真正的本地优先。** 纯本地模式下，正文翻译与图内文字识别都在本机完成（`llama.cpp` 严格只监听 `127.0.0.1`，每次启动使用随机端口与随机鉴权密钥）。论文与译文不离开你的电脑。
- **为“对应关系”而设计，而不是贴一坨文字。** 左边第 N 页严格对应右边第 N 页；右侧每一行中文都映射回原始句子 ID，悬停高亮落在**真实绘制出来的行框**上，而不是大概的块级范围。
- **锁死不该翻译的内容。** 独立公式、公式编号、文献引用、DOI、URL、代码与参考文献条目在送入模型前就被保护；在 PDF 内容流里也只擦除可译文字指令，绝不拿白块盖公式或矢量线。
- **你的校订永远优先。** 点句修改自动保存，支持撤销、完整历史版本回退、恢复机翻、合并/拆分。底层采用 CAS（比较并交换）写事务保护，后台重译**绝不会覆盖你的人工修改**。

---

## 核心能力

| 能力 | 你得到的效果 |
|---|---|
| **1. 完全本地，可离线使用** | 腾讯 **Hy-MT3-1.8B**（GGUF `Q8_0` 高精度 / `Q4_K_M` 低内存）通过 `llama.cpp`（Metal 加速）在本机推理；权重与 Hugging Face 官方 **SHA-256** 逐字节核对。已下载后阅读和本地翻译均可离线进行。 |
| **2. 每页一一对应** | 左原页第 `N` 页、右译文第 `N` 页，同尺寸并排、直接向下连续滚动（无需翻页）。支持**从鼠标光标位置放大**（触控板捏合、`⌘/Ctrl/Alt + 滚轮`、工具栏 `+/−`）。 |
| **3. 每句一一对应** | 解析时即为每句生成固定 `sentence_id` 与坐标框，默认建立 1:1 `alignment_groups`。**悬停免点击**即见译文与左右高亮，移开即消失；跨页断句通过 `sentence_page_refs` 保留各页片段，不重复归属。 |
| **4. 译文可改可回退** | 点击句子弹出编辑框自动保存，支持**撤销、完整历史版本恢复、恢复机器翻译**、一对多拆分与合并还原、手动重译（默认保留人工修改）。 |
| **5. 公式与引用原样保留** | 三层保护：整单元 `preserved` 免译（公式、参考文献、页眉页码）→ 句内 `protect_text` 占位符（`__AC0__` 等）→ PDF **渲染保留孤岛**（只擦可译文字，不动图片、矢量箭头与公式行）。 |
| **6. 图内文字原位翻译** | 矢量标签直接精确读取原文；位图里的文字由 **RapidOCR**（CPU）定位四边形，再由 **GLM-OCR** 逐框识别，采样原图底色盖英文后在原框居中写中文。`VST`、`MoCo` 等模型缩写保留。 |
| **7. 文献库归类与自动题名** | 虚拟文件夹、根层“文件夹 + 未分类”视图、**自动提取论文真实标题**而不是乱码文件名（如显示 `Attention Is All You Need` 而不是 `1706.03762v7.pdf`）、搜索与状态筛选、批量移动、回收站可撤销；阅读中鼠标悬停“文献库”即可快速切换最近文献与文件夹。 |
| **8. 接入第三方模型 API** | 支持任何 OpenAI 兼容 `/v1` 接口（局域网或远程服务，已实测 `Hy-MT3-7B-Q4_K_M`）。启用第三方 API **自动停止本地 llama.cpp 模型**释放内存，并复用同一套术语、保护与校验引擎。 |
| **9. 透明的翻译工作流与克制的状态提示** | 确定性几何绑定 + 先行保护 + 四道强校验 + 仅对坏句分层重试。全灰中性状态：覆盖率 ≥90%（或手动确认）显示已完成，<90% 显示可点击确认的“待确认”，失败日志集中在“设置 → 高级”。 |
| **10. 多格式导出与下载** | 支持中英对照 PDF、纯中文 PDF、纯英文 PDF、**版式对照双页 PDF**、Word（`.docx`）、Markdown（`.md`），可选页码范围，导出内容自动包含人工修改终稿。全部本地生成、直接下载。 |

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
      <br/><sub><b>图内文字原位翻译</b>——上图英文原标签 → 下图中文写回原框，箭头框线不动</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/library.jpg" width="100%" alt="文献库文件夹与自动题名" />
      <br/><sub><b>智能文献库</b>——文件夹与未分类分层展示，真实论文名 + 原文件名，灰色安静状态</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/export-dialog-card.jpg" width="100%" alt="多格式导出弹窗" />
      <br/><sub><b>多格式导出</b>——PDF / Word / Markdown × 中英对照、纯中文、纯英文、版式对照</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/readme-assets/edit-popover.jpg" width="100%" alt="行内译文编辑" />
      <br/><sub><b>行内校订</b>——编辑弹窗支持撤销、历史、重译、拆分、合并与自动保存</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/readme-assets/history-modal.jpg" width="100%" alt="历史版本与回退" />
      <br/><sub><b>版本历史</b>——每次修改、撤销与机翻恢复都有记录，一键回退到任意版本</sub>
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
| **1. 结构化版面解析** | PyMuPDF 两遍读取：识别页眉页脚、正文中位字号与栏间沟槽，双栏按“先左后右”排序；断词连字符还原、跨页断句合并（用 `sentence_page_refs` 记录各页片段）。块分类为正文、公式、参考文献、图注、列表等。 | 每句在解析时就有固定 `sentence_id` 和精确行框，并原子写入默认 **1:1 `alignment_groups`**——不是翻完再拿字符串相似度去硬凑。 |
| **2. 不可译项先行保护** | 整单元标记 `preserved` 不进模型；句内由 `protect_text` 按优先级（代码 → URL → DOI → 邮箱 → LaTeX → 数字引用 → 作者年引用）认领互不嵌套区间换成 `__AC0__` 等占位符。普通数值留在自然语境里送译，改为译后校验，避免塞满占位符破坏主句句法。 | 引用、DOI、URL 和公式对模型来说“不可改写、不可遗漏”；参考文献条目不会被机翻。 |
| **3. 大模型与双路 OCR 协同** | **正文**：Hy-MT3 按官方模型卡习惯只发 user 消息（无 system prompt），约 400 token 规则前缀在前（吃满 llama.cpp LCP 前缀缓存），确认术语表与论文背景在后，`temperature=0.7, top_p=0.6, top_k=20`，JSON 约束按 `sentence_id` 输出。**图内**：RapidOCR 在 CPU 上框出文字四边形（跳过与矢量行重叠 >5% 的框防双画），裁剪放大后交 GLM-OCR（`temperature=0.0`）在独立进程里逐框识别。 | 正文与图像分工明确；GLM-OCR 使用独立进程与独立 KV 槽，不与正文模型互相抢显存/内存导致乱码。 |
| **4. 四道译后强校验** | 每批译文检查：① 每个 `__ACn__` 恰好出现一次且无 `__AC` 残留；② 数值一致（Decimal 归一化，兼容 `125万` ↔ `1,250,000` 量级等价）；③ 化学式/型号原样出现；④ 真译成中文（防英文原样退回冒充）。仅把坏句放入下一轮重试（拆小批 → 无 JSON 纯文本单句直译兜底）；坏输出绝不覆盖可用旧译文。 | 截断、漏句、漏数值或英文冒充等模型问题在进入页面前就被拦住。 |
| **5. 原位回填与 CAS 人工锁** | 在 PDF 内容流上只删可译文字指令（`images=NONE, graphics=NONE`，`fill=False` 不画白块），图片与矢量箭头原样保留；中文按连续紧凑的原行槽位排布（二分适配字号、零重叠检查），按非空白绘制字符流偏移算出每句实际行框 `translated_boxes`。入库同一事务重读 `is_manually_edited` 与 `revision`。 | 悬停高亮与画面像素严格一致，译文不压公式，后台重译永远不碰你的人工终稿。 |

**占位保护真实小例子（`protection.py`）：**

```text
原文   : ... shown in Figure 1, respectively (Vaswani et al., 2017) [1].
送模型 : ... shown in Figure 1, respectively __AC0__ __AC1__.
映射表 : __AC0__ = (Vaswani et al., 2017)   __AC1__ = [1]
校验   : restore_text 还原后与原文逐字一致 -> 占位遗漏数 = 0
```

---

## 快速开始（macOS）

### 环境要求

- **macOS**（推荐 Apple Silicon / arm64）——首选平台，`llama.cpp` 走 Metal 加速。
- **Python 3**（建议 3.12 及以上；`start.sh` 检测到没有 `.venv` 时自动用 `python3 -m venv` 创建并安装 `backend/requirements.txt`）。
- **Node.js ≥ 20** 与 npm（首次运行 `start.sh` 时自动安装依赖并构建前端）。

### 一键启动

```bash
# 前台启动（自动准备 .venv、前端构建、doctor 环境自检）
./start.sh

# 后台守护进程方式运行（不自动弹浏览器）
./start.sh --daemon --no-browser

# 安全停止（保存任务进度、停止本地模型进程）
./stop.sh
```

在 macOS 访达（Finder）里也可以直接双击 **`start.command`** 启动、双击 **`stop.command`** 停止。

启动后浏览器打开 **`http://127.0.0.1:8787`**（若默认端口被占用，`start.sh` 会自动挑选空闲端口并在终端/日志中打印）。

### 首次启动引导与本地模型

首次打开时，引导向导会自动识别本机已有的模型权重与 `llama.cpp` 运行时（包括项目本地 `.data/` 缓存），或者从 Hugging Face 官方仓库下载并通过 **SHA-256 哈希校验**，随后启动本地模型并完成一次**真实翻译自检**，全部通过后开始上传文献。

| 角色 | 模型 | 来源与许可证 | 说明 |
|---|---|---|---|
| 正文翻译（本地） | **Hy-MT3-1.8B-GGUF**（`Q8_0` 约 1.91 GB / `Q4_K_M` 约 1.35 GB） | [tencent/Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) · Apache-2.0 | 102 语种专用翻译模型，可在设置中切换精度档位 |
| 图内位图文字识别 | **GLM-OCR-Q8_0** + 视觉投影 `mmproj`（约 0.95 GB + 0.48 GB） | [ggml-org/GLM-OCR-GGUF](https://huggingface.co/ggml-org/GLM-OCR-GGUF) · 基座 `zai-org/GLM-OCR` MIT | 按需拉起独立进程，闲置约 180 秒自动卸载释放内存 |
| 文字框定位 | **RapidOCR**（`rapidocr-onnxruntime`） | 已包含在 `backend/requirements.txt` | 纯 CPU 四边形文字检测，与 GLM-OCR 分工配合 |
| 本地推理引擎 | **llama.cpp**（`llama-server`） | 自动配置到数据目录 `runtime/llama.cpp` | 只监听 `127.0.0.1`，随机端口 + 随机 32 字节 API 密钥 |

### 开发模式（热更新）

```bash
# 前后端一起起（后端 API + Vite 开发服务器）
npm run dev

# 前端单独开发（连接已在 8787 运行的后端）
npm --prefix frontend run dev -- --host localhost --port 7100
```

---

## 第三方模型 API

如果你希望用更大的模型（例如局域网工作站上跑的 **Hy-MT3-7B**）加速正文翻译，同时让 OCR 与排版渲染留在本机，可以一键切换第三方 API。

<p align="center">
  <img src="docs/readme-assets/third-party-api.jpg" alt="第三方 API 设置页面" width="92%" />
</p>

1. 点击左下角 **设置**，进入左侧功能栏的 **本地模型**。
2. 在 **第三方 API 翻译** 一节，把 **翻译提供方** 选为 `第三方 API（自动停本地模型）`。
3. 填写三项：
   - **第三方 API 地址（Base URL）**：以 `/v1` 结尾的 OpenAI 兼容地址，如 `http://<你的主机>:8888/v1`
   - **模型名称（model id）**：如 `Hy-MT3-7B-Q4_K_M`
   - **API Key**：Bearer 密钥（只保存在本机 SQLite 数据库中，界面不回显明文）
4. 点击 **保存并启用**，再依次点 **检测连接并获取模型** 与 **真实翻译自检** 验证可用性。

也可以在终端先测试接口连通性：

```bash
curl -X GET "http://<你的主机>:8888/v1/models" \
  -H "Authorization: Bearer <你的API密钥>" \
  -H "Content-Type: application/json"
```

**安全与切换约束：**

- 启用第三方 API 的瞬间会自动停止本地正在运行的 llama 翻译进程，并阻止后台任务把它重新拉起来。
- 想切回本地模型，点一下 `切回本地 llama 模型` 即可。
- 第三方接口和本地模型共用**同一个** `TranslationEngine`：确认术语表、占位保护、JSON 格式约束与四道强校验完全一致。

---

## 快捷键与交互

| 你想做的事 | 操作方式 |
|---|---|
| 看某句原文对应的译文 | 鼠标移到句子上即可（不用点）；移开鼠标浮窗与高亮自动消失 |
| 修改 / 复制按模式区分 | **编辑模式**（默认）：点句子弹编辑框；**阅读模式**（点“退出编辑模式”）：左页可框选复制原文、点击超链接，右页点句复制译文 |
| 从鼠标位置放大缩小 | 触控板捏合、`⌘` / `Ctrl` / `Alt` + 滚轮、或工具栏 `+`/`−`（左原页和右译文页都会以光标下的那一侧为锚点） |
| 恢复适应宽度 | 工具栏 **适应宽度** 或 `⌘/Ctrl + 0` |
| 快速聚焦文献库搜索框 | `/` |
| 阅读器内全文搜索 | `⌘/Ctrl + F` |
| 取消未保存的编辑输入 | `Esc` |
| 查看文献详情与阅读记录 | 双击文献行（或右侧 `⋯` 菜单 → 文献详情与阅读记录） |
| 看具体已翻译页数 / 重试失败页 | 文献行最右侧 `⋯` 菜单 → 已翻译 X/Y 页 / 重试失败页 |

**克制的状态显示规则（刻意设计，不用刺眼红色打断阅读）：**
- 句级覆盖率 `≥ 90%`（或 `<90%` 由你手动确认过）的文献统一显示安静的灰色 **已完成**。
- 覆盖率 `< 90%` 未确认的文献显示安静的灰色 **待确认** 小胶囊（点一下即可确认视为已完成）。失败原因与日志统一在 **设置 → 高级** 中查看。
- 页进度条只在**翻译进行中**显示；非进行中时页数只放在右侧 `⋯` 二级菜单里。

## 项目结构

```text
.
├── backend/                     # FastAPI 后端（Python）
│   ├── app/
│   │   ├── api/                 # HTTP 路由：文献库核心、阅读器、模型与系统/数据
│   │   ├── services/            # 核心引擎：解析、保护、翻译、排版、OCR、导出、数据管理
│   │   ├── schema.sql, db.py    # SQLite 表结构与事务封装
│   │   ├── config.py, events.py # 数据位置指针配置与 SSE 事件总线
│   │   └── main.py, asgi.py     # FastAPI 装配与 ASGI 入口
│   └── requirements.txt         # 后端运行依赖
├── frontend/                    # React 18 + TypeScript + Vite + Tailwind 前端
│   ├── src/
│   │   ├── pages/               # LibraryPage、ReaderPage、SettingsPage
│   │   ├── components/          # Shell、reader/* 阅读组件、ui/* 基础组件、抽屉与弹窗
│   │   └── context/ hooks/ lib/ # 全局状态、句编辑器、API 与对齐/坐标工具
│   └── dist/                    # 生产构建（由后端直接托管，构建时生成）
├── scripts/                     # start.sh、stop.sh、doctor.py、instance_query.py 与 dev.mjs
├── docs/                        # 使用手册、安装说明、架构、许可证与 README 配图
│   └── readme-assets/           # README 使用的本地 SVG 图与截图
├── start.sh / stop.sh           # 转发到 scripts/ 的入口壳脚本
├── start.command / stop.command # macOS 双击启动/停止脚本
└── package.json                 # 根命令快捷入口
```

---

## 隐私与数据位置

| 项目 | 位置与规则 |
|---|---|
| 数据目录位置指针 | `~/.academic-translator/data-location.json`（也可用环境变量 `ACADEMIC_TRANSLATOR_POINTER_FILE` 指定）。未迁移时默认在 `~/Library/Application Support/AcademicTranslator`。 |
| 文献与数据库文件 | 全部保存在当前数据目录内：`academic_translator.db`、`pdfs/`、`backups/`、`exports/`、`cache/`、`logs/`。 |
| 安全迁移数据目录 | **设置 → 数据管理** 执行“复制 → SHA-256 与 SQLite 完整性校验 → 原子切换位置指针”，默认完整保留旧目录（可选清理由 macOS 废纸篓回收，绝不直接硬删）。 |
| 纯本地模式网络边界 | 本地 `llama-server` 只监听 `127.0.0.1` 并带随机鉴权密钥。网络仅在你主动下载模型时访问官方源（带 SHA-256 校验）。 |
| 第三方 API 模式网络边界 | 启用第三方 API 时，带保护占位符的句子文本与你的术语表会发送到你配置的第三方接口去翻译。处理严格保密稿件请使用纯本地模式。 |

---

## 文档与许可证

- [使用手册](docs/USER_GUIDE.md) · [架构设计](docs/ARCHITECTURE.md) · [安装说明](docs/INSTALL.md) · [第三方开源许可证](docs/THIRD_PARTY_LICENSES.md)
- 模型权重许可证：**Hy-MT3**（`tencent/Hy-MT3-1.8B`）为 Apache-2.0；**GLM-OCR** 基座（`zai-org/GLM-OCR`）为 MIT。完整条款请以 `docs/THIRD_PARTY_LICENSES.md` 与 Hugging Face 各模型主页说明为准。
