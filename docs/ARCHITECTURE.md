# 架构与数据库设计

## 1. 总体架构

前后端分离、单机单用户、本地优先；同时提供**浏览器客户端**与**纯原生 macOS 客户端**，两者共用同一个 FastAPI 引擎与数据库：

- **两种客户端前端**：
  - **浏览器端**：React 18 + TypeScript + Vite + Tailwind CSS + Radix UI。路由 `/` 文献资料库、`/reader/:documentId` 沉浸式双语阅读、`/settings` 独立左侧功能栏设置页。
  - **原生端**（`native-macos/`）：SwiftUI + AppKit + PDFKit。左右两页由 PDFKit 直接绘制矢量 PDF（原 PDF + 后端按需生成的矢量译文 PDF），支持多文献标签并排切换、光标锚点缩放、悬停双向行框联动与 NSPopover 编辑。`SidecarManager` 内嵌独立 Python 3.12 运行时起 uvicorn 子进程，通过 `instance-info.json` 复用同库已运行侧车，退出时优雅 SIGTERM。
- **统一设置规格**：原生与浏览器设置共用完全一致的栏目顺序、标题与字段——非 Intel 为 **6 个栏目**：`本地机翻(nmt)`、`本地大模型(llm)`、`第三方 API(external)`、`翻译偏好(translation)`、`数据与存储(data)`、`高级(advanced)`；Intel 精简版隐藏 `本地大模型`（共 5 栏，且所有可见页面文本不含本地 llama 与 OCR 入口，由 `supports_llama` 标识驱动）。
- **后端**：Python + FastAPI + SQLite（WAL）+ PyMuPDF。浏览器模式下由 FastAPI 直接托管 `frontend/dist` 与 SPA fallback。
- **实时通信**：SSE（`GET /api/events`）。进程内 `EventBroker` 异步队列广播；15 秒心跳注释帧防代理超时；断线自动重连与低频兜底轮询。原生端与浏览器端都根据 SSE 增量刷新进度与已译句子。
- **三条翻译路线**（`model.provider`）：
  - `ct2_nmt`（**默认**）：`CTranslate2NMTProvider`（`nmt_service.py`）在进程内用 CPU int8 推理 OPUS-MT，不启动 `llama-server`。
  - `llama_cpp`：本地大模型（仅非 Intel），`OpenAICompatibleLocalProvider` 对接本机 `llama-server`（严格回环地址 + 随机端口 + 随机密钥）；`PLaMo` 模型走专用 `plamo_pfml3` 直连补全与 PFML3 提示协议。
  - `external_api`：OpenAI 兼容第三方接口（局域网或远程）；启用第三方按规则停止本地 llama。
- **图内 OCR 与版式保持渲染**：矢量图标签始终直接读取 PDF 文字层翻译（不走 OCR）；位图图标签识别（`GLMOCRService` + 按需 OCR 运行库）**默认在三条路线全部关闭**，仅当对应路线 `ocr_enabled_*` 开启且用户已下载运行库/模型时工作，进程闲置自动卸载。

## 2. SQLite 数据库设计

数据库文件：`{data_dir}/academic_translator.db`，启动开启：

```sql
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA busy_timeout = 30000;
```

每个请求/操作使用独立连接并通过 `BEGIN IMMEDIATE` 写事务 + 进程内可重入写锁串行化写操作，避免跨线程共享游标与“database is locked”。删除文档时由外键 `ON DELETE CASCADE` 正确级联清理。

### 需求规定的核心表

1. **folders**：`id`（UUID PK）、`name`、`sort_order`、`created_at`、`updated_at`。
   - 唯一索引 `idx_folders_name_nocase ON folders(name COLLATE NOCASE)` 保证同级扁平名称不重复。
2. **documents**：`id`（PK）、`folder_id`（`REFERENCES folders(id) ON DELETE SET NULL`）、`title`、`original_filename`、`file_path`（存相对文件名 `"{id}.pdf"`，迁移目录无需改库内路径）、`file_size`、`sha256`、`page_count`、`status`（`not_started/translating/paused/completed/failed`）、`parse_status`（`pending/parsing/ready/failed`）、`error_message`、`notes`、`authors`、`doi`、`toc_json`、`title_manually_set`、统计列（`total_sentences/translated_sentences/completed_pages/failed_pages`）、阅读位置列（`last_page/scroll_ratio/last_read_at`）、`deleted_at`（软删除时间，回收站）、`pre_trash_status`（恢复时参考）、时间戳。
3. **pages**：`page_id`（PK）、`document_id`（CASCADE）、`page_number`、`width`、`height`、`raw_text`、`status`（`pending/translating/completed/failed`）、`sentence_count`、`completed_sentences`、`error_message`、`priority`（用户“优先翻译本页”提升值）、时间戳，`UNIQUE(document_id, page_number)`。
4. **paragraphs**（结构辅助表）：`paragraph_id`（PK）、`document_id`（CASCADE）、`page_number`、`end_page_number`、`kind`、`order_index`、`source_text`、`bbox_json`。
5. **sentences**：
   - 需求要求字段全部具备：`sentence_id`（PK）、`document_id`（CASCADE）、`page_number`、`source_text`、`machine_translation`、`edited_translation`、`final_translation`、`is_manually_edited`（CHECK 0/1）、`updated_at`。
   - 扩展字段：`end_page_number`、`paragraph_id`（SET NULL）、`page_id`（CASCADE）、`order_index`、`sentence_index`、`kind`、`bbox_json`、`revision`（人工编辑乐观锁版本号）、`translation_status`（`pending/translating/completed/failed/preserved`）、`warning`、`retry_count`、`created_at`。
6. **translation_tasks**：`id`（PK）、`document_id`（CASCADE）、`status`（`queued/running/paused/completed/failed/cancelled`）、`pause_reason`（`user/model_unavailable/model_offline/low_memory`）、`priority`、`current_page`、`completed_pages/failed_pages/total_pages`、`attempt_count`、`last_error`、`worker_id`、`heartbeat_at`、时间戳。
   - **部分唯一索引** `idx_tasks_one_active_per_doc ON translation_tasks(document_id) WHERE status IN ('queued','running','paused')` 保证同一文献最多一个活跃任务，从数据库层杜绝并发重任务。
7. **edit_history**：`id`（PK）、`sentence_id`（CASCADE）、`document_id`（CASCADE）、`source`（`manual/machine/machine_background/restore_machine/undo_audit/retranslate_replace/history_restore`）、`old_text/new_text`、完整的前后快照（`old/new_final_translation`、`old/new_edited_translation`、`old/new_is_manually_edited`、`old/new_machine_translation`）、`note`、`undone`（撤销标记，支持连续多步撤销栈）、`created_at`。
8. **app_settings**：`key`（PK：`model`、`translation`、`reading`、`app`）、`value_json`、`updated_at`，设置服务与默认值深合并并逐字段范围校验。

### 支撑映射、队列与阅读的辅助表

- `sentence_page_refs(sentence_id FK CASCADE, page_number, segment_text, PK(sentence_id, page_number))`：记录一个句子在每个原始页上的精确片段，支撑跨页句追踪与第 N 页“承接上页”索引。
- `alignment_groups(id PK, document_id FK CASCADE, page_number, paragraph_id, source_sentence_ids JSON, custom_translation, order_index, updated_at)` + `alignment_history`：表达默认 1:1、合并 N:1（一个组含多个源句 ID）与拆分 1:N（多个组共享同一源句 ID）。单句组 `custom_translation` 为空，始终跟随句子的 `final_translation`；组块自定义文本优先用于展示和导出，单句字段仍完整保留。`undo_group` / 历史恢复通过 `alignment_history` 与 `edit_history` 支持。
- `parse_jobs`：解析队列持久化表（含每文档一个活跃解析的部分唯一索引）。
- `reading_sessions`：按 `(document_id, client_session_id)` 唯一记录每次阅读会话的开始时间、最后活跃时间、最后阅读页与累计秒数。
- `figure_labels(label_id PK, document_id FK CASCADE, page_number, bbox_json, origin('vector'|'ocr'), source_text, translation, is_manually_edited, bg_color_json, updated_at)`：插图内标签（矢量文字行或 OCR 文字框）的原文、译文、人工编辑标记与光栅背景色采样。非破坏增量同步：只插入新出现的标签、只填补 NULL 译文、清理已消失的自动标签 ID，绝不把已有/人工译文重置回 NULL。
- 图标签 OCR 完成标记保存在 `app_settings` 的 `ocr_done:{document_id}:{page_number}`（`value_json.sig` 为页数:句数签名，文献重解析后自动失效重做）。

## 3. PDF 解析与跨页合并管线

### 翻译工作流五阶段概览

Translex 不把 PDF 粗暴抽成纯文本翻完再重新流式排版，而是把翻译绑定在**几何坐标与句子 ID** 上。完整管线图见 [pipeline.svg](readme-assets/pipeline.svg)。

| 阶段 | 具体做法 | 为什么能保住「一一对应」与「不该翻的不翻」 |
|---|---|---|
| **1. 结构化版面解析** | PyMuPDF 两遍读取：识别页眉页脚、正文中位字号与栏间沟槽，双栏按「先左后右」排序；断词连字符还原、跨页断句合并（`sentence_page_refs` 记录各页片段）。块分类为正文、公式、参考文献、图注、列表等。 | 每句在解析时就有固定 `sentence_id`、精确行框与 **1:1 `alignment_groups`**——不是翻完再拿字符串相似度硬凑。 |
| **2. 不可译项先行保护** | 整单元 `preserved`（公式、参考文献等，参考文献由 `preserve_references` 控制）不进模型；保护范围覆盖代码、URL、DOI、邮箱、LaTeX 与引用标签。普通数字留在自然语境送译，改为译后校验，避免塞满占位符破坏语法。 | 引用、DOI、URL、公式与参考文献不会被模型改写成破碎句子。 |
| **3. 三条翻译路线，同一管线** | **OPUS-MT（默认）：** `segment_text_for_nmt` 把受保护字面量硬切出去，只把纯文本片段交给 CTranslate2 int8 在 CPU 上翻译（beam 1/2/4），译后原样拼回。**本地大模型（`llama_cpp`）：** PLaMo 走官方 PFML3 提示格式直连补全接口（`temperature=0`、紧凑 `max_tokens`、连字符清洗与字面量校验、默认 4 路并发）；Hy-MT3 走规则前缀缓存 + JSON 批次输出。**第三方 API：** OpenAI 兼容 `/v1/chat/completions`（`httpx`）。 | 三条路线互不污染 OCR 开关与常驻进程；切换由统一的释放规则显式管理。 |
| **4. 译后强校验与分层重试** | 每批校验：① 受保护字面量/占位符恰好出现一次且无残留；② 数值一致（Decimal 归一化，兼容 `125万` ↔ `1,250,000`）；③ 化学式/型号代码原样保留；④ 确实译成中文（防英文原样退回）。只有坏句进入下一轮重试（拆小批 → 无 JSON 纯文本单句直译兜底）；坏输出绝不覆盖可用旧译文。 | 截断、幻觉、漏数值或英文冒充在进入页面前就被拦下。 |
| **5. 原位回填与 CAS 人工锁** | 在 PDF 内容流上只删可译文字指令（`images=NONE, graphics=NONE`、`fill=False`），图片与矢量箭头像素级保留；中文按紧凑原行槽位二分适配字号、零重叠检查，按真实非空白绘制字符偏移算出 `translated_boxes`。入库同一事务重读 `is_manually_edited` 与 `revision`。 | 悬停高亮与画面像素严格一致，译文不压公式，后台重译永远不碰人工终稿。 |

```text
原文   : ... shown in Figure 1, respectively (Vaswani et al., 2017) [1] via https://arxiv.org/abs/1706.03762.
LLM    : ... shown in Figure 1, respectively __AC0__ __AC1__ via __AC2__.   (OPUS-MT：字面量直接切出，只送正文片段)
校验   : 占位符/字面量区间逐一原样还原 -> 0 遗漏，数值与 DOI 完整
```

`backend/app/services/pdf_parser.py`：

1. 两遍读取（用 `load_page` 逐页读取并及时释放页面对象，从不渲染整页位图，内存占用低）：
   - 第一遍对最多 30 个均匀采样页统计正文中位字号，以及页顶/页底短文本（≤2 行、≤140 字符）归一化模式（数字替换为 `#`）的出现频次，识别跨页重复页眉页脚。**多行正文段落绝不进入页眉页脚候选**。
   - 第二遍逐块提取行与 span 字体信息，过滤严格页眉/页脚几何区内的重复模式、孤立页码与竖排侧标。
2. 双栏排序：按块 x 坐标分布判断是否为双栏；若双栏则识别跨栏全宽分隔块（标题、摘要、跨栏图表），在相邻全宽块形成的水平带内先左栏自上而下、再右栏自上而下排序。
3. 块分类与合并：标题、各级标题（编号/正则/字号与加粗启发）、图注（`Figure 1.`/`Table 2:` 带标点或较小字号短文本，避免把 `Table 2 reports...` 正文句误判成图注）、公式（公式字体特征或高数学符号密度短文本）、参考文献区（References/Bibliography 至 Appendix 之间或典型 `[n]` 带年份条目）、脚注（小字号底部）、列表项、普通段落。
4. 段内断词与跨页合并：同段相邻块及跨页首正文块（前页尾部段落无句末终止符或以连字符/逗号/连词结尾、后页起始小写）合并为逻辑段落；断词连字符按词根与前缀规则去除（`transfor-` + `mer` → `transformer`），并记录连接符保证各页精确子片段可无损拼回完整句。
5. 句子切分：先长度无关方式遮蔽 URL/DOI 中的点、`et al.`/`e.g.`/`Fig.` 等缩写点、人名单首字母点、小数点与省略号，再按句末标点与后续大写/编号边界扫描，并对句末 `[12]` 引用不拆分；超长句在分号/从句边界二次切分。参考文献、公式、标题等保持整单元。
6. **原子持久化**：解析计算在后台线程完成后，通过一次数据库写事务同时写入页面、段落、句子、页引用、默认 1:1 `alignment_groups`、解析任务状态并创建翻译任务。解析中途应用退出不会留下半截页面数据，重启将 `parsing` 恢复为 `pending` 重新原子解析。
7. **扫描页识别**：页面正文字符数 < 25 且含图片/大量矢量图形时标记该页 `failed`（明确错误说明）；若全篇平均字符 < 60 且 ≥80% 页面为图像页则标记整篇扫描版失败，不创建翻译任务、不生成任何假译文，原始 PDF 保留。

## 4. 多路线模型层（OPUS-MT 机翻 · PLaMo / Hy-MT3 大模型 · 第三方 API）

`model_manager.py` 负责模型与运行时全生命周期，`nmt_service.py` 负责默认机翻，`translator.py` 负责统一提示词/保护/校验与失败重试。

### 提供方选择与生命周期隔离

- **默认路线 `provider = "ct2_nmt"`**：OPUS-MT en→zh CTranslate2 int8（仓库 `Zoowr/opus-mt-en-zh-ct2-int8`，固定 revision 与逐文件 SHA-256，总大小约 80 MB），存放于 `<数据目录>/models/ct2/opus-mt-en-zh-ct2-int8/`。推理在 FastAPI 进程内完成（CPU），不启动常驻子进程；自检通过 `run_self_test` 真实翻译示例句。
- **本地大模型目录 `MODEL_CATALOG`**（仅非 Intel 可用）：
  - `plamo-3-translate-0.8b-q4`（**llama 默认本地型号**，`Q4_K_M` 573,126,848 B，官方 SHA-256 `70891ec7…9ec6`，`profile = "plamo_pfml3"`，默认 4 槽并发，最低约 3 GB 内存）。
  - `hy-mt3-1.8b-q8`（高精度 `Q8_0` 约 1.91 GB，`profile = "hy_mt3"`）与 `hy-mt3-1.8b-q4`（低内存 `Q4_K_M` 约 1.35 GB）。
- **下载源国内优先与 SHA-256 强校验**（`download_sources.py`）：
  - GGUF 模型（PLaMo、Hy-MT3、GLM-OCR）：ModelScope（有对应仓库时）→ `hf-mirror.com` → Hugging Face 官方。
  - OPUS-MT CT2：`hf-mirror.com` → Hugging Face 官方。
  - `llama.cpp` 发行包（固定 `b13623`）：`gh-proxy.com` → `ghproxy.net` → GitHub 官方。
  - 应用运行时与打包脚本安装 Python 包：阿里云 PyPI → 清华 PyPI → PyPI 官方。
  - 镜像只做传输加速，下载后一律按代码内嵌官方 SHA-256 逐字节校验；失败自动换下一个镜像并重下/续传。
- **第三方 API**：`provider = "external_api"` 时使用用户配置的 `external_base_url` / `external_model` / `external_api_key`。`external_api_key` 只落本机 SQLite，GET 设置只返回 `external_api_key_set` 布尔标记；清除传 `external_api_key_clear: true`。探测接口 `/api/model/external-probe` 支持未保存表单参数测试，不改动 `provider`。
- **Intel 精简版隔离**：`supports_local_llama()` 在 macOS `x86_64` 返回 `False`；`/api/settings` 的 `app.supports_llama` 与 `/api/model/status` 的 `supports_llama` 同步返回 `False`。Intel 下模型安装接口拒绝 llama 安装（`LLAMA_NOT_SUPPORTED`），OCR 接口提示不支持，前端与原生设置隐藏全部本地 llama/OCR 控件与字样。
- **进程释放与 `auto_stop_llama` 语义**：
  - `PUT /api/settings?auto_stop_llama=<bool>`：切到 `ct2_nmt` 时仅当 `auto_stop_llama=true` 才停旧 llama；切到 `external_api` 时本地 llama 必定释放。
  - 前端与原生在切换前用同一纯函数规则 `switchReleasePlan` / `resolveSwitchPrompt` 计算闲置进程：原路线 OCR 开而新路线 OCR 关 → 列为可释放 OCR 模型；离开 `llama_cpp` 且目标非 `llama_cpp` → 本地 llama 翻译服务（若目标是 `external_api` 则 llama 为必定释放项，弹窗只询问可选保留的 OCR）。
  - 用户选择「释放并切换」时前端显式调用 `/api/model/stop` 和/或 `/api/model/ocr/stop` 后再以 `auto_stop_llama=false` 发 PUT；选择「保留运行并切换」则不发任何 stop 请求、只传 `auto_stop_llama=false`。
  - 下载 OPUS-MT 机翻模型接口 `POST /api/nmt/install?auto_stop_llama=...` 与其流水线同样遵守 `auto_stop_llama`：用户选了保留运行时，下载和机翻自检都不会杀掉保留的 llama 进程。

### 三种本地/接口推理格式

- **OPUS-MT 机翻（`nmt_service.py`）**：先用 `segment_text_for_nmt` 按受保护类型（`code`、`url`、`doi`、`email`、`latex_display`、`latex_inline`、`cite_numeric`、`path`）切分源句，把受保护字面量作为硬分隔段保留原文，仅对文本片段调用 CT2 翻译（贪心 `beam_size=1`、均衡 `2`、高质量 `4`），再按序精确拼回；句首特殊控制 token 与连字符碎片做规范化拼接。
- **PLaMo 3（`plamo_pfml3`）**：调用 `llama-server` 原生 `/v1/completions`（`complete_text`），按官方 PFML3 指令模板包装（英中方向指定），`temperature=0`，`max_tokens` 按源句长度动态上限；输入清理源文连字符换行残留，输出做字面量（URL/DOI/引用/数值）保留校验，失败时最多以 `temperature=0.2` 重试 1 次，不做分段硬拼以免破坏句法。
- **Hy-MT3（`hy_mt3`）与通用 LLM 路线**：按官方模型卡只发 `user` 消息（无 system prompt），固定规则前缀在最前以命中 llama.cpp LCP 前缀缓存；Hy-MT3 采用官方 JSON 结构（背景放 `background` 字段且禁译，`temperature=0.7, top_p=0.6, top_k=20, repetition_penalty=1.05` + `response_format` JSON 约束，不支持时自动降级），按 `sentence_id` 输出。
- **本地大模型 llama-server 启动参数**：固定 `--host 127.0.0.1 --port <随机> --api-key <随机>`、`--no-webui`、`--jinja`、Metal `-ngl 99`；上下文与并发槽位按模型 profile 分配（如 PLaMo `-c 8192 -np 4`；Hy-MT3 默认 1 槽或按并发设置 2 槽，`-ctk q8_0 -ctv q8_0 -fa on`）。加载进程健康复用核对 `_loaded_model_path == active_model_path()`，切换模型先停旧进程再启动新模型。

### 占位符保护与译后校验（基于真实失败迭代）

- 占位符仅保护 `__AC0__` 格式的高价值不可变内容：引用 `[1]`、`[12, 15]`、`(Smith et al., 2023)`、`Smith et al. (2023)`、DOI、URL、邮箱、代码片段、文件路径、LaTeX 公式和专业全大写缩写。独立 `formula` 块与 `reference` 条目直接保留原文。路径匹配带前置非字母数字边界（`(?<![A-Za-z0-9])`）且拒绝全单字符段斜杠链，避免把 `RGB/D/T` 模态标签里的 `/D/T` 误识别为路径造成相邻双占位符。
- **不把普通数字全部替换成占位符**（真实测试发现密集占位符会破坏句法导致主句漏译），改为**译后校验**：
  - 所有占位符在模型输出中必须原样且**各恰好出现一次**，恢复后无残留异常标记。
  - 提取源句所有数值（去千分位逗号、Decimal 归一化、兼容上标数字）检查译文计数不缺失，同时接受等价中文量级表达（如 `1,250,000` ↔ `125万`，并在提示词中优先引导阿拉伯数字原样保留）。
  - 多字母化学式/型号标识（含数字且至少两个字母，如 `H2O`、`CO2`、`CH4`）检查原样出现；单字母页码标签如 `P1`、`T2` 不强制逐字。
  - 检查未翻译成中文（无汉字或英文重叠率极高）。
- **重试策略**：批量失败只把失败/遗漏的句子放入下一轮重试（已成功句子绝不重复请求）；反馈错误原因给模型修正；多轮失败则二分拆分批次，顽固单句最后走 Hy-MT3 原生**纯文本单句直译提示词**（无 JSON 包装）再经同样严格校验。若带占位符单句直译仍反复失败，再执行**无占位原文直译兜底**（占位符只是内部辅助，不将其作为最后失败的根源），该兜底跳过占位符比对但仍严格校验无残留 `__AC`、中文可译性、全部数值、化学式/型号以及原文 URL/DOI/数字引用编号逐字存在；只有全部防线都失败才将该句标为 `failed`，坏输出绝不写入 `final_translation` 覆盖可用旧译文。

## 5. 后台任务队列与人工锁保证

### 回收站软删除与永久删除（跨原生与浏览器一致的后端语义）

- **移入回收站（软删除）**：`DELETE /api/documents/{id}`（默认 `permanent=false`）或批量 `action="trash"`：写入 `deleted_at` 与 `pre_trash_status`，取消该文献处于 `queued/running/paused` 的翻译任务与排队解析任务，**不删除数据库行与磁盘 PDF**。原生与 Web 前端在移入回收站时会自动关闭该文献打开的阅读标签页。
- **恢复**：`POST /api/documents/{id}/restore`（或批量 `restore`）：仅对 `deleted_at` 非空的行生效，清空 `deleted_at` 并将状态恢复为 `paused`（未解析完则 `not_started`）；若 `parse_status == "ready"` 自动确保有排队任务可继续补翻。
- **永久删除**：`DELETE /api/documents/{id}/permanent`（或 `DELETE /api/documents/{id}?permanent=true`、批量 `action="delete_permanently"`）→ 同一事务 `DELETE FROM documents WHERE id=?` 依赖外键 `ON DELETE CASCADE` 级联清除 `pages/sentences/alignment_groups/edit_history/translation_tasks` 等全部关联行，提交后调用 `_remove_files_for_ids` 在 `ensure_within(pdf_dir)` 保护下删除 `pdfs/<id>.pdf` 并清理 `exports/<id>/`，**不可恢复**。前端在确认弹窗通过后才调用该接口；原生 `AppState.permanentlyDeleteDocument` 成功后调用 `closeTabs(forDocId:)` 并刷新列表与侧栏 `librarySummary.trash` 角标。回收站中的文献 `GET /api/documents/{id}` 仍返回详情（`get_row` 默认 `include_deleted=True`，带非空 `deleted_at`），但常规列表查询（`view=all/uncategorized/folder`）不包含它。

`worker.py` 在 FastAPI lifespan 启动两个 asyncio 循环（解析队列、翻译队列），所有持久化在 SQLite，浏览器关闭不影响后台任务：

- **解析循环**：认领 `parse_jobs` → 后台线程 `parse_pdf`（通过 `_active_ops` 计数纳入维护门闸）→ 单事务原子写库 → 创建翻译任务并立即 `notify_work_changed()` 唤醒翻译循环（上传接口也主动调用唤醒，无 1 秒轮询延迟）。
- **翻译循环**：每次只认领一个 `queued` 任务（优先级、创建时间排序）。选页查询 `pages.status IN ('pending','failed') AND sentence_count>0 ORDER BY priority DESC, page_number ASC` 按页码顺序混排挑选（避免第 6–8 页失败后排在第 9–13 页后面）；其中 `failed` 页只有在仍含非人工 `pending/translating/failed` 句且每个 `(document_id, page_number)` 在一轮任务内自动补跑次数未达上限（2 次）时才重选（防止顽固句无限死循环，人工点击“重试失败页”走 `pending` 不受该计数限制；若失败页已无未完结句则直接重算其完成状态）：
  0. **页前自动保留预处理**：进页先扫描本页非人工待翻/失败句，`kind='formula'`、`is_dense_numeric_data(source_text)`（≥8 个数字 token 且小写单词 ≤4 的实验数值行）或 `preserve_references` 开启时的 `looks_like_reference_entry`（如 `[Houlsby et al., 2019] ...` 文献条目）直接 UPDATE 为 `preserved`（`final_translation = source_text`），不送 LLM，根除数字表与作者名单引发的“未翻译成中文”重试风暴。
  1. 页标记 `translating` 并立即广播 `page.status`。
  2. 每批开始前检查任务是否仍 `running`（用户暂停/回收站取消立即中止）、磁盘/内存保护阈值（`psutil.virtual_memory().available`）。标记本批待翻句为 `translating`（CAS 条件 `is_manually_edited=0` 且未完成）。
  3. 调用 `TranslationEngine` 翻译。传输/进程错误 `ModelError`（offline/crash/timeout）触发最多 3 次 `restart_after_crash` 自动恢复；仍失败则任务置为 `paused` + `pause_reason='model_offline'`（**不判页面内容失败**），所有在飞未完成句回置 `pending`。
  4. 成功结果通过 `ReaderService.save_machine_result` 在**数据库写事务内再次读取最新行**原子更新（见下），坏句标失败并继续页内其他句与后续页面——**单句/单页失败不会导致整篇中断**。
  5. **每批落盘后立即刷新实时进度**：在轻量写事务中重算当前页 `completed_sentences` 与全篇 `documents.translated_sentences`（仅按当前页/文档索引计数，不重扫全库页面），更新任务心跳并广播带 `partial_batch: true` 的 `page.updated`，使阅读器页内计数、右栏已译句子和资料库进度实时增长而不必等整页收尾。
  6. 每完成一页汇总页面状态为 `completed` 或 `failed`、调用 `recompute_document_stats` 全量对齐计数、发布 `page.updated` 与 SSE。全部待翻页处理完后统一结算任务 `completed`（无失败页）或 `failed`（列出失败页数并保留所有已完成内容）。
- **恢复与自动继续**：
  - 启动 `recover_interrupted_state()` 把遗留 `running` 任务、`translating` 页和未完成 `translating` 句恢复为 `queued`/`pending`（`is_manually_edited=1` 的绝不动，已完成句子保持 `completed` 不重翻），下次循环自动从断点继续。
  - 正常优雅退出（SIGTERM）取消 worker 任务并把运行中任务标回 `queued`。
  - 因模型/内存自动暂停（`pause_reason IN ('model_unavailable','model_offline','low_memory')`）的任务每 8 秒检查恢复条件（低内存需恢复到阈值 1.3 倍才重启），模型安装/自检成功通过 `model_manager.on_ready` 回调立即恢复；**用户手动暂停（`pause_reason='user'`）永不自动恢复**。
  - **手动停止模型的语义**：用户在设置中点击“停止模型”时 `ModelManager` 记录 `user_stopped_manually=True`，后台新任务不会立刻违背用户意愿把模型重新拉起，而是暂停排队等待；用户再次点击“启动模型”（或重启应用后自动预热开启）时清除该标记并自动继续排队任务。备份/迁移内部停模型使用 `stop_server(manual=False)`，不改变用户意图标记。

### 人工修改永不被覆盖的原子 CAS（`save_machine_result`）

每个句子保存机器结果时在同一写事务中执行：

- 若文档已不存在或 `deleted_at` 非空（用户在模型推理期间移入回收站/删除）→ 丢弃本次结果不写库（`skipped_deleted`）。
- 若 `is_manually_edited=1`，或请求开始时记录的 `revision` 与当前 `revision` 不同（说明推理期间用户在另一窗口做了新编辑）→ **只更新 `machine_translation` 列，绝不修改 `edited_translation`、`final_translation` 与 `is_manually_edited`**，并在 `edit_history` 记录一条 `machine_background`（注明已保留人工修改）。
- 仅在句子非人工锁定且版本未变（或用户在重译弹窗明确点击覆盖且版本未变）时才更新 `final_translation`。
- 所有状态在单事务提交后广播 SSE，因此“先读再写”之间没有任何并发窗口可以覆盖人工修改。

## 6. 单实例隔离、GLM-OCR 图标签识别与版式保持渲染引擎

### 6.1 数据目录独占实例锁（`instance_guard.py`）

- 每个后端在 lifespan 最先执行 `DataDirInstanceGuard.acquire(listen_port)`：对 `{data_dir}/.at-backend.lock` 加 `fcntl.flock(LOCK_EX|LOCK_NB)`，随后原子写 `instance-info.json`（`pid/port/data_dir/started_at`）。抢锁失败立即抛 `InstanceLockError`，在 `worker.start()`、任务恢复或模型启动**之前**退出（uvicorn 退出码非 0），绝不修改数据库。
- 锁获取后的启动步骤整体包在 `try/except/finally` 中：启动中途失败或正常退出都会 `instance_guard.release()` 释放文件锁并清理自己写的 `instance-info.json`。
- `resolve_actual_listen_port` 优先解析 `sys.argv --port`（与真实监听端口一致，而非配置默认值）。
- `start.sh` 与 `scripts/instance_query.py` 启动前查询同库 `instance-info.json` 并访问 `/api/health` 验证存活与身份，健康则直接复用打开浏览器退出；`scripts/dev.mjs` 同样复用已有健康后端（只起 Vite，设 `AT_BACKEND_PORT` 代理过去，关闭时不杀非自己拉起的后端）。
- **数据目录迁移锁重绑**：`instance_guard` 注册进 `data_manager.extra_rebinders`，`rebind_paths` 采用事务式切换——先在新目录 `acquire` 拿到新锁，再释放旧目录锁 fd 并清理旧 `instance-info.json`；任一步失败恢复原目录路径与旧锁 fd（不依赖 `Path.root`，显式区分 `Path` 与 `AppPaths`）。

### 6.2 可选 GLM-OCR 本地识别服务（`ocr_service.py`，默认关闭、按路线独立）

- **开关与生效条件**：三条路线各有独立开关 `ocr_enabled_nmt` / `ocr_enabled_llama` / `ocr_enabled_api`（默认全部 `False`）。`layout_service.effective_ocr_policy()` 只读取**当前激活路线**的那一个开关：仅当前路线开关开启、运行库已安装且 GLM-OCR 权重已下载时才对位图文字启用 OCR；其他路线开关状态完全不互相影响。Intel（`supports_local_llama() == False`）下 `supported=False` 且界面无入口。
- **职责分工与矢量优先**：
  - **矢量标签**（PDF 自带文字层的图内文字）：三条路线都直接读取原 PDF 文字行坐标与原文，**永远直接翻译、不走 OCR**（原生文字层 100% 准，不受 OCR 开关影响）。
  - **光栅位图标签**（烘焙在像素里的文字）：仅在当前路线 OCR 开启时处理——OCR 运行库（onnxruntime 等依赖按需下载到数据目录，App 安装包不内置）做文字位置检测，GLM-OCR 逐框识别英文后交当前翻译路线翻译并原位回填。
- **按需下载接口（全部位于各路线「高级设置」面板）**：
  - `GET /api/ocr/runtime/status`：返回运行库 `installed/installing/progress` 及 `glm`（`installed/running/state/download`）。
  - `POST /api/ocr/runtime/install` 与 `/api/ocr/runtime/cancel`：安装/取消 OCR 运行库（约 205 MB，存于数据目录）。
  - `POST /api/model/ocr/install`、`/api/model/ocr/cancel-download`、`/api/model/ocr/stop`、`/api/model/ocr/test`：下载/取消/停止/自检 GLM-OCR 权重（`GLM-OCR-Q8_0.gguf` 950,433,408 B + `mmproj-GLM-OCR-Q8_0.gguf` 484,403,648 B，固定 SHA-256 校验，存于 `{data_dir}/models/ocr/`，下载源 ModelScope → hf-mirror → HF）。
  - 未开启且未手动点击下载时，**绝不自动下载** OCR 运行库或模型。
- **进程隔离与闲置卸载**：GLM-OCR 在独立 `llama-server` 子进程运行（固定 `-c 8192 -np 1 -b 512 -ub 256 --flash-attn off -fit off -ngl 99` 与随机 `--api-key`，实测该多模态模型须关闭 Flash Attention 与 KV 量化）。识别提示词 `"Text Recognition:"`、`temperature=0.0`；`_idle_watch_loop` 每 30s 检查，闲置超过 `idle_unload_seconds=180` 秒自动卸载子进程释放约 1.5 GB 内存；释放弹窗停止 OCR 只调 `/api/model/ocr/stop`（绝不影响翻译 llama 进程）；后端 lifespan 退出显式 `ocr_service.shutdown()`。

### 6.3 版式保持译文页引擎（`layout_service.py`）

- **内容流擦除而非白块覆盖**：在原 PDF 页（`pymupdf.open` 后 `load_page`，内存中修改，绝不写回用户 PDF）上，对目标译文行加 `add_redact_annot(rect 外扩 x±2.4pt / y±0.6pt, fill=False, cross_out=False)`，一次 `apply_redactions(images=PDF_REDACT_IMAGE_NONE, graphics=PDF_REDACT_LINE_ART_NONE, text=PDF_REDACT_TEXT_REMOVE)`。
  - 只从内容流移除文本绘制指令，**不画白底、不删图片像素、不动彩色虚线框/箭头/矢量图形**；外扩保证斜体字包围盒完整落入被删除（避免斜体残字）。
- **保留孤岛互斥切分**：可译行排除 `is_math`（公式编号 `(12)`、独立数学行；含 `∈`/`×` 尺寸符号但带充足英文实词/连接词的散文句不判数学）、`is_email`、`is_author`、`pres_line_set`（参考文献/保留句/公式行框）、`in_table_set`（数字密集行簇与吸收表头）以及 `fig_line_idx_set`（近图块短矢量图标签行）——最后这一项与 `figure_labels_geom` **严格互斥**，同一物理行绝不可能既被标签层认领又被正文单元认领。保留行既不擦除也不绘制覆盖，原公式样式与作者邮箱因此 100% 保持原样。正文 `preserved_emails` 中的邮箱字符串会从中文里剥离以免重复显示。
- **精确字体、预子集快路径与基线绘制**：`page.insert_text((x, y_baseline), line, fontname=..., fontfile=..., fontsize=...)` 逐行写基线。优先使用仓库内嵌的预子集字体 `backend/app/assets/cjk_fast_base.ttf`（`FFast`，覆盖 GB2312 与常用符号约 8,000 字形，配合进程级 `_CJK_WIDTHS_CACHE` 完整 BMP 字宽表避免重复几十万次 `text_length` C 调用）；超出字符集的罕见字再回退到本机 `STHeiti Medium.ttc`（`FHead`/`FBody`，`Songti` 仅作回退），未翻译原文回退内置 Times `"tiro"`。导出 PDF 统一用 `subset_fonts()` 子集嵌入（实测增量约 150KB）。
- **图区标签**：图片碎片按 70pt 间距聚成大图簇，下边界对齐图注 `Figure N:` 顶边；矢量短标签（≤48 字符、非数学非图注、字号 ≤10.5）按**原单行**存 `figure_labels`（`origin='vector'`），在**原行基线 `origin_y`** 单行居中画中文（不劈开中文词）；OCR 标签采样边缘像素底色 `bg_color` 画底块盖字后框内居中写中文，绘制前做重叠面积 >0.22 去重。标签翻译经 `protect_text` 保护缩写 → JSON 批量 → 3 轮补漏 + 单句非 JSON 直译兜底。纯全大写缩写标签直接保留原文。
- **单一排版真源 `_compute_unit_layout`（槽位确定性排版）**：对带 `slot_info` 的正文单元，直接在 `_attach_slots` 为该单元分配的去重原始行槽位基线上排版——用 `_wrap_lines_fast`（进程级字符/词单位宽缓存，数学上与 `wrap_lines` 等价）二分查找最大字号使换行数 `k ≤ 槽位数 m`，再均匀选取互不相同的槽位并限制字号使相邻基线间距满足字形框最小净距；极端 `k > m` 窄槽回退按槽位基线跨度均匀铺开且永不截断文本。非槽位标签/基线单元沿用字号步进缩号与 `use_baseline` 单行适配。`_draw_fitted` 与 `_compute_group_boxes` 都调用它，因此**有译文与槽位的单元绝不因“放不下”被丢弃，原始英文行也不残留**。
  - `_compute_group_boxes` 用非空白字符流偏移把每个绘制行映射回各 `group_id` 的字符区间（`group_ids` 中的 `g__rN` 多段键统一归并回规范 `g`），计算**该组在本行实际绘制的子行矩形**，因此 `translated_boxes[gid]` 精确到每个组画出来的中文子行（同行共享或用户拆分的不同组各有独立不重叠矩形）。
  - **合并式碰撞抛光**：定稿前对所有槽位单元两两检查实际绘制行框相交（高 ≥2 且宽 ≥3），若相交则把两个单元的 `group_ids`、`sentence_ids` 与不相交 `redact` 合并为一单并重新构建槽位，单元数严格递减保证有限步收敛到零重叠。共享物理行的引导句/后续句由“组补全”挂入同一 `group_ids`（原文与译文按各自字符段拆框）。跨页句在起始页与续页通过 `_slice_zh_for_page` 按各页源文本长度比例在中文标点附近无缝切分（`continuations` 生成 `cont-<sid>` 条目），起始页与续页悬停均可见完整译文。
  - **两遍精准擦除**：第一遍常规外扩 redact 擦除后，用 `rawdict` 扫描中心点仍落在目标擦除行内的幸存字符（MuPDF 对多重叠 quad 偶发漏删跨框上下标字形），按连续目标字符段成组、互不重叠矩形再擦一次。`is_email` 邮箱行识别覆盖 `{a, b}@domain` 花括号组合；`pres_line_set` 与表格区 `in_table_set`（数字密集行簇吸收紧邻表头/箭头行）作为保留孤岛不擦不画，表注/图注正常翻译；`_clean_zh_text` 与翻译入库双重剥离 C0/C1 控制字符（杜绝 `U+001A` 显示成方框）；`is_non_sentence_label` 把 `GAP Sigmoid Conv Conv` 等短技术表头自动保留原文，不再因“未翻译”误杀拖垮整页。
- **缓存与失效**：几何使用**线程安全有界内存缓存**（`OrderedDict` + `RLock`，最多 16 页，键为 `parse_sig + _page_text_sig + LAYOUT_ENGINE_REV`），键中的文本签名覆盖 `final_translation/translation_status/custom_translation/标签译文`，任何正文编辑、标签修改、状态变化或版式引擎版本升级都会立即换键重算；所有入口（`get_page_meta`、`render_translated_page_image`、`_render_sync`、`schedule_ocr_for_page`、`_sync_vector_labels_to_db`）通过传入/命中同一 `geom` 把原先单次请求 7–8 次的几何重复计算降为最多 1 次。`_render_sync` 在 `_RENDER_SEMAPHORE(2)` 内做双检磁盘缓存并在锁内读取 `psig` 保证文件名与字节内容严格一致。成品译文页 JPEG 按 `_page_text_sig` + `dpi` 缓存到 `cache/translated_pages/`；首次请求若存在未译标签则后台调度标签翻译；仅当当前激活路线的 OCR 开关开启且组件就绪时（`effective_ocr_policy()` 计算 `ocr_needed`）才后台调度位图 OCR 识别，完成后广播 `page.layout_updated` SSE。
- **版式对照双页 PDF**：`GET /api/documents/{id}/export/layout-pdf` → `build_dual_layout_pdf` 为每页新建宽 `w*2+28`、高 `h` 的横版页，左 `show_pdf_page` 嵌入原页，右嵌入经 `_apply_translations_to_page` 处理的译文页，使用户下载的 PDF 与阅读器效果一致。

## 7. 阅读器架构：浏览器双页对照与原生 PDFKit 矢量双页

> 本节前半部分描述**浏览器 React 阅读器**（`frontend/src/pages/ReaderPage.tsx`）；原生客户端阅读器见本节末「原生阅读器与侧车生命周期」。

### 原始 PDF 渲染与逐句精确坐标

- `GET /api/documents/{id}/pages/{n}/image?dpi=` 用 PyMuPDF 渲染原页 JPEG（质量 85，`BoundedSemaphore(2)` 限并发），`dpi` 允许范围 **72–320**（覆盖放大到 200%+ 所需的 230/300 DPI，修复了原先上限 200 导致放大请求 422 的缺陷），磁盘缓存于 `{data_dir}/cache/pages/`，带 ETag 与 304 支持；数据与存储的“清理预览与导出缓存”同时清理该目录。
- `GET /api/documents/{id}/pages/{n}` 返回 `sentence_bboxes`（按原词坐标对齐 + 阅读顺序 `rank` 单调约束 + 字符区间互斥 `claimed` 消歧，同页重复短语如 4 个 `MoCo Pre-trained` 各自落在唯一位置）、`translated_boxes`（精确组子行框）、`figure_labels` 与 `layout_flags`。

### 连续滚动与缩放视图（`ReaderPage` + `ReaderPagePair`）

- 单一滚动容器 `data-testid="continuous-reader-scroll"` 渲染全部 `<section data-page-section={n}>`（`ReaderPagePair`）：左 `data-testid="pdf-page-{n}"`（原页 JPEG）、右 `data-testid="trans-page-{n}"`（版式译文页 JPEG），两页固定同宽同高 `aspectRatio: pageW/pageH`，连续向下滚动免翻页。**图片挂载采用当前可见页 ±2 页的邻近窗口**（外加 `selectedPage` 搜索/目录选中页），窗口外页面只渲染精确等比例占位框不挂载 `<img>`——避免一次并发请求全篇几十张重型版式图占满浏览器 HTTP/1.1 每源 6 条连接（SSE 长连接还占 1 条）导致缩放/API 请求排队饿死，同时避免无关页提前触发 OCR/标签任务。跳转目标页在 `scrollToRow` 入口立即更新 `currentVisiblePage` 使目标图立刻开始加载。SSE `partial_batch` 的右图重渲按每页 3.2s 节流，整页完成替换计时器及时刷新。窄屏容器内横向滚动（`overflow-auto`），不产生整页级横向溢出。
- **缩放（精确鼠标位置锚定）**：`zoom` 状态（`1.0` 为适应宽度），`pageCssWidth = fitPageWidth * zoom`；DPI 按 `ceil((pageCssWidth * devicePixelRatio * 72 / pdfW * 1.25) / 10) * 10` 计算并夹在 `150–300` 区间（下限 150 保证 100% 适应宽度时约 1.85 倍超采样避免小字摩尔纹发虚，1.25 倍系数保证缩放时 DPI 单调上升）。所有缩放入口（`⌘/Ctrl + wheel` 触控板捏合、`−/+` 按钮、`⌘/Ctrl + ±/0`、比例下拉）统一走 `zoomTo`：缩放前找到鼠标下（或鼠标最后停留页面位置/视口中心）左页元素的 PDF 相对比例坐标 `(relX, relY)` 并记录屏幕锚点 `(clientX, clientY)`，在 `useLayoutEffect` 中 DOM 已按新尺寸渲染后、绘制前精确换算新 `scrollLeft/scrollTop` 使同一 PDF 点仍位于原屏幕锚点——居中 `mx-auto` 布局下也不漂移（实测 `Ctrl+滚轮` 漂移 0.365pt、`+` 按钮 0.151pt）。

### 阅读模式（退出编辑模式）、复制与超链接

- 工具栏 `toggle-edit-mode` 切换 `editMode`（默认 `true` 编辑模式点击弹 `PageEditPopover`）。切到阅读模式立即关闭编辑弹窗（`PageEditPopover` 也支持 document 级 Esc 关闭，兼容尚未聚焦 textarea 的情况且防输入法组词误触）。
- 后端 `DocumentService.page_text_spans_and_links` 在 `GET /pages/{n}` 返回 `text_spans`（原 PDF 文本层 span 的 `text/bbox/size/baseline`，按顶 y 与 x 排序）与 `links`（`page.get_links()` 的 `bbox`、`uri`、`target_page`）。
- 阅读模式下左页渲染 `pdf-selectable-layer`（固定 PDF 点尺寸容器 + `transform: scale(pageCssWidth/pageW)`，内部透明 `<span>` 按坐标绝对定位，选中时 `::selection` 蓝色半透明高亮），用户可直接鼠标拖选 `⌘C` 复制原文；拖选过程 `e.buttons !== 0` 抑制 hover 更新、选区非空时不触发点击气泡。链接覆盖层 `<a>` 阅读模式下 `pointer-events: auto`（外链 `target="_blank" rel="noopener noreferrer"`，内链 `preventDefault` 调 `scrollToRow` 跳页），编辑模式 `pointer-events: none` 不挡编辑。右页点击句子弹出只读气泡 `read-view-popover`（clipboard API + fallback 复制译文，绝不进入编辑）。
- **不闪白换图**：`SmoothPageImage` 内部用 `new Image()` 预加载新 URL，`onload` 后才切换 `<img src>`，加载失败做 3 次递增退避重试，并暴露 `data-target-src` 供测试观测目标分辨率。

### 悬停看译文、点击才编辑

- `findTargetOnPage`：屏幕坐标按页面显示尺寸换算为 PDF 点坐标，`findHitBBox` 在容差内选**面积最小**的包含矩形——右页优先匹配图标签 `fl:{label_id}` 再匹配 `translated_boxes`（精确组子行框），左页只匹配 `sentence_bboxes`（绝不混用右页坐标兜底）。
- **悬停**：`onMouseMove` 经 `requestAnimationFrame` 节流更新 `hover`（含 `leftRects`、`rightRects`、`mainText` 译文），当 `highlight_active` 开启时双页画 `tone="hover"` 框并渲染 `hover-translation-tooltip` 浮窗，不打开编辑框。
- **点击**：`handleClickPoint` 设置 `editState` 打开 `PageEditPopover`。SVG 高亮框统一使用**原生 `fillOpacity` / `strokeOpacity` 内联 style**（`hover` 0.14 石板灰、`selected` 0.10 蓝、`editing` 0.11 琥珀色实线描边），绝不依赖 Tailwind 斜杠透明度类（曾因非标准 `/18` 不生成 CSS 导致 SVG 默认纯黑填充盖住文字），也**不使用 `stroke-dasharray`**（非均匀 viewBox 缩放叠加 `<img>` 层时 Chrome/Skia 虚线描边光栅化会产生密集黑带伪影，已最小复现证实并规避）；正在编辑的目标自动从 `selected`/`hover` 高亮中去重，保证同一区域只叠一层。
- `PageEditPopover` 复用 `useSentenceEditor` Hook（`draftRef/savedRef/revRef` 镜像、防抖自动保存、输入法 composition 保护、失败重试、本地草稿恢复、409 冲突处理），支持撤销/历史/恢复机翻/重译（保留人工选择弹窗）/拆分/合并下一句/还原逐句；图标签编辑走 `PATCH /api/documents/{id}/figure-labels/{label_id}`。`HistoryModal`、`SplitDialog` 复用 `ReaderDialogs`。高亮关联通过 `computeLinkedGroupIds` 对“组 ↔ 源句 ID”做 BFS，与数组顺序无关。

### 原生阅读器与 Sidecar 进程生命周期（`native-macos/`）

- **矢量双页 PDFKit 渲染**：原生左页直接打开后端 `/api/documents/{id}/file` 下载的原始 PDF 本地缓存并用 `PDFDocument` 绘制；右页使用 `/api/documents/{id}/translated-vector-pdf?mode=preview`（先行返回）与 `mode=full` 生成的**单页等尺寸矢量译文 PDF**，修改句子后通过单页接口 `fetchTranslatedVectorPagePDF` 做局部页面替换（`pageOverrides`），不整体替换 `PDFDocument`、不触发整窗重排跳滚动。两侧在单一 `NSScrollView` 内连续纵向滚动，采用当前可见页 ±3 页窗口化挂载。
- **侧车查找与复用规则（为什么有时看到 `.venv` 进程）**：原生 `SidecarManager` 启动顺序为——
  1. 根据指针文件或环境变量确定目标 `data_dir`，查看该目录 `instance-info.json`；若其中记录的 PID/端口存活、健康检查通过且 `/api/documents/{id}/translated-vector-pdf` 存在，**直接复用该运行中的后端侧车**（记 `ownsProcess=false`，原生 App 退出时**不杀死**这个外部侧车）。
  2. 若旧侧车缺少原生矢量端点且属于本应用进程，则先优雅 SIGTERM 重启升级再接管；没有健康实例时拉起自己的子进程并负责退出停机。
  3. 拉起新子进程时的代码与 Python 选择：优先使用 `.app` 内嵌的 `Contents/Resources/backend` 与 `Contents/Resources/runtime/python/bin/python3`（内嵌运行时不依赖用户机器上的 Python）；若是非内嵌构建（如 `build/Translex.app`），向上最多 7 层查找 `backend/app/asgi.py`，Python 依次回退到环境变量 `TRANSLEX_PYTHON` 或 `<仓库根>/.venv/bin/python`。**因此只要同一数据目录已有一个由终端/浏览器启动的 `.venv` 侧车在跑，原生 App 也会复用它而不是另起内嵌 Python**——需要强制全部用最新内嵌运行时，先停掉旧侧车再启动原生 App。

## 8. 备份、恢复与数据目录迁移

### 维护门闸（`DataManager._maintenance`）

备份、恢复、迁移统一通过同一个异步维护上下文执行：

1. 拒绝在模型下载/安装/切换进行中启动维护。
2. 设置 `maintenance_active=True` → 中间件对新的非状态查询 API 返回 503 `DATA_MAINTENANCE`（前端自动等待重试），开始 API 写入计数跟踪并等待在途写入归零。
3. `worker.enter_maintenance()` 暂停领取新任务/批次并等待在飞模型批次完成（默认最多 120 秒）。
4. 需要时停止模型子进程释放 mmap。维护结束后 `finally` 恢复 worker 并清除标志，SSE 广播通知前端。

### 备份

- SQLite 官方在线备份 API `Connection.backup()` 写入快照数据库（不是直接复制正在写的 WAL 文件）→ 快照库 `integrity_check` → 按快照库中文献清单复制对应 PDF（新并发上传的文献不在快照内也不会混入，保证 DB 与 PDF 集合严格一致）→ 逐文件流式复制计算 SHA-256 → 写 `manifest.json`（文件路径、大小、SHA-256、各表行数、DB SHA-256）→ 打包（PDF 用 `ZIP_STORED` 免二次压缩、DB 与清单用 `ZIP_DEFLATED`）→ `ZipFile.testzip()` CRC 全检 → 原子改名 `.part` 为 `.zip`。

### 恢复（带自动回滚）

- 先在数据目录内暂存目录完整解压与验证：拒绝 `..`、绝对路径、反斜杠与符号链接（防 Zip Slip）；限制条目数、总解压量与压缩比（防 Zip Bomb）；DB 与每个 PDF 重算 SHA-256 对比清单；`integrity_check` 与外键检查；验证数据库引用的每一个 PDF 都在备份内且行数一致；转换为无 WAL 依赖的独立库。
- 通过全部验证后才动原数据：在维护门闸内先生成一份 `pre-restore` 安全备份 zip（保留在 `backups/`）→ 用精确移动标志位把原 DB/WAL 与原 `pdfs/` 移入同级 `rollback` 目录（同卷 `rename` 原子）→ 把已验证的新 DB 与 `pdfs/` 原子就位 → 对新库做实时完整性与记录数复检。
- 任何步骤出错只删除本次放置的新文件、只搬回本次移走的旧文件（绝不盲删原有目录），回滚完成后抛错说明；同时磁盘上还有 `pre-restore` 备份 zip 双保险。

### 数据目录迁移（默认保留安全副本，可选验证后移入废纸篓）

1. 严格校验目标：绝对路径、非 `/` 或家目录本身、与当前数据目录不相同也不互相嵌套、不存在或为空目录、父目录可写。计算预计复制总量并检查目标所在文件系统剩余空间（预留 15%+300MB）。
2. 在目标父目录创建同级暂存目录 `.{name}.at-migrating-<uuid>`（保证与目标同一文件系统可原子 rename）→ 用 SQLite backup 写一致快照 DB → 流式复制并哈希全部 PDF、（可选）模型 GGUF 与本地 llama.cpp 运行时 → 检查暂存 DB 完整性与各表行数和迁移前静止计数完全一致 → 独立二次重读磁盘哈希全部暂存文件。
3. 暂存目录原子 `os.replace` 到目标路径 → 在真实目标路径再次复检数据库完整性与各表行数、PDF 存在与大小。
4. **以上全部通过后才切换**：原子写位置指针 JSON（写临时文件 + `fsync` + `os.replace`）→ 切换 `db.path` 与各服务 `paths` → 读取新位置 DB 验证行数与 PDF 可读。切换完成后运行时所有路径（含模型与实例锁）全部绑定到新目录。
5. 切换若异常：原子恢复旧指针字节内容并恢复旧 `db.path`/`paths`，原位置文件从未被移动或修改过，100% 完好；清理失败的目标副本与暂存目录。成功时旧目录默认作为安全备份保留在原处（程序不再读写），返回字段 `old_location_preserved=True`、`old_moved_to_trash=False`。
6. **可选 `trash_old=True`（请求体 `MigrationRequest.trash_old`）**：在 `_maintenance` 上下文退出（模型/运行时在新位置恢复）后执行 `_move_old_root_to_trash`——硬性检查新路径非旧路径子目录、`self.paths.root` 与 `self.db.path` 已指向新目录、拒绝系统级路径后，把旧目录经 `os.rename`（跨卷回退 `shutil.move`）原子移入 `_macos_trash_dir()`（`~/.Trash`，测试 monkeypatch 该函数到临时目录，绝不碰真实废纸篓），文件名带时间戳防重名。返回 `old_moved_to_trash=True`、`old_location_preserved=False`、`trash_path`，`message` 明确说明可在废纸篓恢复或清倒释放空间。若废纸篓移动失败只记录提示、不回滚已成功的新目录切换。

### 物理行合并、全页阅读流句框与确定性槽位版式（layout_service / pdf_parser / document_service）

- **物理视觉行合并 `merge_visual_line_dicts`**：LaTeX PDF 常把上下标/数学符号拆成不同 `line` 甚至不同 `block`（如 `F x` 与 `β is...`、`4.4.4` 与小型大写标题）。解析器、`layout_service` 与 `page_sentence_bboxes` 共用同一合并器（按主文字基线 `origin_y` 聚类 + 水平重叠/章节编号间距条件，严禁跨栏合并），保证 `mlines` 在三处完全一致；块 `bbox` 取非空 span 紧框并集，消除块间纵向重叠。块内标题行（编号标题、已知章节名、大字号短行，排除纯数字与小写正文换行）拆成独立 heading 子块，图区域内短标签块不进入正文段落与跨页合并；`References` 与首条文献同块时拆出独立标题，`reference` 草稿按 `[n]` 与 `[Author, year]` 标签逐条拆分。
- **全页阅读流 `page_sentence_bboxes`**：以合并物理行在 `order_page_blocks` 阅读顺序下拼接成单一全页 alnum 流，词框由原子序 span 直接构造（保证词序与解析器文本 100% 一致且同行多句词框互不重叠）；按页内 `segment_text` 精确优先匹配，部分命中用区间桥接覆盖首尾整句所有行，结果缓存键含句框文本签名哈希。
- **确定性槽位排版 `layout_service`**：物理行按最大重叠面积归属唯一句子与 `gkey`（同行拆分组共享一个候选单元），再切分为严格物理连续段（段内不得夹保留行/其他组行，跨栏断开；多段中文按比例在标点处切分），跨页续句从 `continuations` 生成 `cont-<sid>` 条目按页比例切分译文。单元 `redact` 与 `group_ids` 天然两两不相交，不经过并框合并；`_compute_unit_layout` 对这些单元直接在各自已擦除的原始行槽位基线上排版（二分字号拟合使换行数 ≤ 槽位数，`min_dy` 间距约束字号上限，文本 100% 绘制不截断），配碰撞合并抛光（碰撞单元合并其不相交槽位与 `group_ids`）与最终规范组名对账（杜绝任何路径丢组或重复组）。`_wrap_lines_fast` 用进程级字符单位宽度缓存替代重复 MuPDF `text_length` C 调用，单页几何从数秒降至百毫秒级。矢量图标签与正文行严格互斥（图标签须近 `image_info` 图块且在图区内），同步时清理非人工陈旧矢量标签并继承同原文译文、保留人工标签。

## 9. 安全与隐私设计

- FastAPI 仅绑定 `127.0.0.1`；中间件检查 `Host` 头只允许本机主机名（防 DNS 重绑定），对非 GET 请求检查 `Origin` 必须为本机源（防恶意网页跨站 POST 本地服务），CORS 仅允许本机正则来源且不携带凭据。
- `llama-server` 同样只绑 `127.0.0.1` 随机端口，并传入每次启动随机生成的 `--api-key`，客户端带 `Authorization: Bearer` 调用；无密钥的外部请求返回 401（已在真实模型测试中验证）。
- 存储文件名由 UUID 决定，原始文件名仅用于展示与下载头（经过控制字符与分隔符清理，响应头使用 RFC 5987 `filename*=UTF-8''` 编码）。读取/删除 PDF 时通过 `ensure_within` 校验解析路径必须位于当前 `pdfs/` 目录内。
- 数据库完整性在启动时检查，异常时不静默覆盖，返回明确备份恢复提示；磁盘满 (`SQLITE_FULL`) 映射为 HTTP 507 友好提示。

## 10. 项目目录结构（开源软件分发内容）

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
│   └── tests/                   # pytest 测试集（随开源分发，可独立运行）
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
│   ├── docs/screenshots/        # 原生 README 与项目 README 引用的原生截图
│   └── Translex.xcodeproj/      # Xcode 工程（也可用 scripts/build_app.sh 直接构建）
├── scripts/                     # start.sh、stop.sh、doctor.py、instance_query.py、dev.mjs、build_cjk_fast_font.py
├── docs/                        # 使用手册、架构说明、安装指南、第三方许可证与 README 配图
├── start.sh / stop.sh           # 转发到 scripts/ 的启动壳脚本
├── start.command / stop.command # macOS 双击启动/停止脚本
└── package.json                 # 根目录快捷命令
```

> 注：历史旧浏览器 E2E 脚本与宣传素材不在本开源软件目录结构内。
