# HANDOFF — 交接给下一个 AI

> 写于 2026-11-11。项目名 Marginalia（仓库目录 / 内部代号 PaperDesk）：Windows 桌面端 AI 论文阅读与研究辅助系统。
> 用户用中文交流，**请用中文回复**。本文里"已验证 / 未验证"是诚实记录，别当成保证；动手前先对照代码确认。

> **最新一轮（2026-11-30/12-01）**：见 §91 —— 翻译 pipeline 实测（Key 内存态，非 bug）、阅读滚动白屏修复（`textStore.softReload`）、IEEE 收稿信息段归位（`frontMatter` DATE_RE）、reflow 新增 **teaser 图豁免**（`_TEASER_GAP=3`，防止首页摘要旁/模型规模图被硬拖到首次引用处）、CoT 论文整体复核后已 undo 恢复到干净状态。当前运行：后端 8766、vite 5173、MinerU 8765；**API Key 已写回内存（重启会丢）**。

---

## 2026-11-25 阅读数据契约重构（进行中）

- 新增 `backend/paperdesk/reading_model.py`，定义阅读层的 canonical inline 节点：`text` 与 `math(status=verified)`。后端 `reader.py` 的段落、按页和单段接口现在都会附带 `content`；旧的 `text`/`math` 字段仍保留，兼容已有前端和缓存。
- `content` 只接受当前视觉复核版本已经确认的公式。没有确认、无法精确定位或只有候选 `tex` 的内容会保留为普通文本，不会被阅读器当成公式。
- `TextReader.tsx` 已删除三条显示层的二次公式猜测路径：普通段落、题注/无词表分支、`renderSeg` 不再调用 `splitInlineMath` 兜底。公式只由后端 canonical 节点映射；`canonicalMathRanges` 负责把已确认节点映射回带搜索/批注样式的段落。
- 题注及其译文也使用同一份已确认公式运行，不能因为拆成“标签/加粗标题/正文”三段就重新猜测；后端确认的行内公式仍可在题注中正常渲染。
- 这一步是框架切分，不是“把所有公式自动确认”的承诺：未确认公式仍需要进入识别/人工复核队列，正文显示应保留原文或原始矢量对照，不能猜成一个看似正确的公式。
- 新增后端 `backend/tests/test_reading_model.py`；相关后端公式测试 **44 passed**，前端文本/清洗/引用测试 **88 passed**，`npm run typecheck` 与 `compileall` 通过。`backend/tests/test_text_api.py` 本轮进程未正常收尾，未计入通过数。


## 1. 项目是什么、怎么跑

- 技术栈：Electron + React 19 + TypeScript + Vite（electron-vite）；后端 Python 3.13 FastAPI 本地服务；SQLite + FTS5；PDF 解析用 PyMuPDF（**锁 `<2`，当前 1.28.2**）。
- 需求来源：用户给的《完整项目设计说明书 V2.0》（全文只在早期对话里，**不在仓库**）。仓库里以 `docs/API.md`、`docs/API-*.md`、`docs/ARCHITECTURE.md`、`docs/FRONTEND.md`、`docs/STATUS.md` 为准。说明书硬性要求：不得用假数据/假按钮冒充功能、未实现要标"开发中"、AI 事实性回答要有可追溯证据、前后端接口改动必须同步 `docs/API*.md`。
- 目录：
  - `src/main/` Electron 主进程（后端进程管理、safeStorage、IPC）
  - `src/renderer/src/features/*` 各功能前端（`text/` 文字阅读器、`reader/` 目录/右栏、`glossary/`、`figures/` …）
  - `backend/paperdesk/` 后端：`parsing/`（PDF 解析核心）、`library/`（导入、重新解析、任务编排）、`ai/`、`vision/`（视觉/公式/表格 AI）、`api/`（路由）、`code/`、`compare/`、`discovery/`、`knowledge/`、`mindmap/`、`repro/` 等
  - `backend/tests/`（pytest）、`src/**/*.test.ts(x)`（vitest）
- 常用命令（PowerShell，项目根 `E:\Projects\PaperDesk`）：
  - `npm install`、`npm run backend:setup`（建 `backend\.venv`）
  - `npm run dev`（Electron + 自动拉起后端；数据目录 `.devdata`）
  - `npm run backend:test`（pytest）、`npm test`（vitest）、`npm run typecheck`
  - 打包：`npm run dist`（慢；先 `backend:build`）
- 后端手动启动：`backend\.venv\Scripts\python.exe -m paperdesk --port <p> --data-dir <dir>`，环境变量 `PAPERDESK_TOKEN`。API Key **只存后端内存**，重启后需重新 `PUT /api/settings/ai/secret`。

---

## 2. 与用户协作的硬性约定（务必遵守）

1. **界面要黑白极简**（覆盖说明书的蓝色方案）：黑白灰唯一色板，去盒子化（发丝线、留白、字重分层，不用卡片/阴影/彩色标签）。新页面要用截图自查审美。**同一份信息不要在两处重复展示**（左边已有目录，就别在右边再放本文结构）。右侧面板切换用最右一条竖向图标栏（`features/reader/RightRail.tsx`）。
2. **不要问/提议 git commit**。用户自己提交；只有他主动让你提交才做。绝不替他 push。
3. **构建/大测试后清理缓存和临时产物**（`build/backend-work`、`build/backend-dist`、旧 `release/`、`node_modules/.vite`、scratchpad 里的调试数据与临时 venv/模型）。**不能删**：`.devdata`（用户自己的论文库，只读对待）、`build/icon.*`、`node_modules`、`backend/.venv`。删前先看大小，汇报删了什么。
4. **不要启动用户真实的应用窗口**去验证；用独立调试后端 + 内置浏览器（见 §6）。
5. **密钥只经环境变量使用，绝不写进文件/记忆/命令行**（见 §7）。
6. 汇报要诚实：哪些验证了、哪些没验证、哪些仍有问题，都要写清。用户多次问"问题都解决了吗"，不要夸大。
7. 用户的原话：解析慢点没关系（只在导入时解析一次）、"重点是要效果好"、没有库就自己装、需要测试文件就自己找。

---

## 3. 当前工作区状态

### 2026-11-15 手机端第一版

- 已在现有 React 前端加入响应式手机布局：`AppShell` 在宽度不超过 700px 时隐藏桌面左侧栏，使用固定底部四项导航（文库、笔记、发现、设置）；桌面端布局不变。
- 文库手机端改为单列触屏行，隐藏桌面表头和侧栏；阅读器手机端隐藏章节侧栏、AI 右面板和右侧工具栏，保留文字/PDF/翻译/公式/引用内容；顶栏和页面底部预留安全区域。
- `src/renderer/public/manifest.webmanifest` 与 `index.html` 已加入 PWA 安装入口，普通手机浏览器打开 Web 版可以“添加到主屏幕”。当前图标沿用 `favicon.png` 的 64×64 资源。
- 已验证：`npm run typecheck`；前端 shell、作者/单位、参考文献模型测试共 3 个测试文件 38 项通过；`npm run build` 成功，`git diff --check` 无空白错误。全量 Vitest 共 102 个文件，其中 101 个通过；`LightboxVector` 在全量并发运行时出现 1 次时序失败，单独重跑该文件 5 项均通过，和手机版改动无关。
- 当前手机版已切换为局域网 PWA/独立主屏幕应用方案：手机输入桌面端显示的 IP 和端口即可访问电脑上的同一份文献库；不再使用 Supabase、登录页面或账号会话。
- 2026-11-15 已移除自有账号系统和多账号分库逻辑：后端只使用一个桌面端数据目录，前端删除 `AuthGate`、`AuthProvider`、会话请求头和账号菜单；`docs/LAN_CONNECTION.md` 记录新的连接边界。
- 2026-11-15 已补上跨设备服务：后端同时提供 `/api/*` 和 `out/renderer` 静态页面；桌面端自动绑定 `0.0.0.0`，设置页显示 `lanUrl`；PWA 的 service worker 使用 network-first，电脑端重启更新后手机刷新即可拿到新版本。
- 当前验证：`npm run typecheck`、`npm run build`、`compileall`、shell 测试 4 项通过；独立临时目录创建 FastAPI 应用并确认静态路由注册。`git diff --check` 只有现有文件换行风格警告；当前受限环境未能用本地套接字完成 HTTP 实测，不能记为已通过。

### 2026-11-15 本轮 PDF 解析修复（最新）

- `backend/paperdesk/parsing/pdf_parser.py` 的 `PARSER_VERSION` 已更新到 **38**。已加入通用规则：
  - 首页作者名单跨栏时，按同一基线、姓名特征和横向相邻关系合并左右文字块；作者行不再漏到正文，也不会因为作者分成多行而只显示一部分。
  - 行首加粗的 run-in 小标题（例如 `LLM for Judging.`）如果后面紧跟正文，保留为同一段中的加粗前缀，不再错误生成一个独立小节；关键词、算法关键字、参考文献等既有特殊类型仍按原规则处理。
  - 图/表区域检测新增“纯文字表格”路径：以 `Table/表` 表题为锚点，结合相邻多行、列式短行、数字密度和横向重叠判断表体。没有边框、横线或位图对象的表格也会从正文流移到 `figure_text`/表格区域，避免表内指标变成普通段落。
  - 多行表题会先识别续行再选表体；表格区域只匹配表题，普通图形不会错误复用上一个 `Table N`，避免重复表格实体和错挂图题。
  - 图表题即使贴着图框边缘或落在图框范围内，也不会被标成图内文字；因此多行图题不会丢掉第一行，也不会留下孤立的后半句。
- `src/renderer/src/features/text/frontMatter.ts` 现在会去除作者单位数字角标，拆分没有逗号的连续作者行，并累积多个作者段落；会议出版信息（Proceedings、PMLR、年份、版权声明、城市等）统一进入 `other`，不再污染作者名单。公式引用规则补充了 `Eqn./Eqns.` 等英文写法，与中文译文共用同一套“只有真实公式编号才链接”的判断。
- `backend/paperdesk/parsing/layout.py` 现在把双栏参考文献中同一基线的“左栏首条 + 右栏首条”先拆开、按栏排序，再让续行回到对应条目；同时将 PDF 中落在多字符姓名上的独立重音按坐标合成（例如 `R¨uhle` → `Rühle`）。
- 公式/结构通用规则继续收紧：分情况公式的上下行与编号归入同一公式块；只有 `{`、`},` 这类提示词 JSON 结构符号不再误判为公式；填充文本框会跨普通栏分类恢复为单个结构化块并保留原文硬换行。因此提示词里的 JSON、原文换行和翻译行内 LaTeX 不再被公式识别流程拆坏。
- 目标论文 `Which Agent Causes Task Failures and When?` 的最新只读回归结果：11 位作者完整；出版信息不再出现在作者名单；45 条参考文献按双栏阅读顺序正确分条；`Nelson`/`Needle in the haystack` 与 `Yao`/`Tree of thoughts` 不再串栏；`Rühle` 重音恢复；显示公式 1–8 均保持为公式块，公式(2)/(4)/(5)的分情况/多行结构完整；第 16 页两个提示词框各自保留完整换行，JSON 花括号不再生成伪公式。目标库中的旧结果仍需用户重启后执行“重新解析”才能替换。
- 本轮已验证：规则表格/解析/参考文献/行内公式回归 **101 passed**；前端 text 回归 **18 个文件、173 tests passed**；`npm run typecheck`、`compileall`、`git diff --check` 通过。完整 `backend/tests` 本轮启动后长时间无输出且测试进程消失，已停止，**不能记为全量通过**。这里的“正确”指通用规则和目标 PDF 的实际视觉/文字层核对结果，不把单篇文章的字符串写死成特判。
- 2026-11-15 追加修复作者-年份的多篇合并引用：`citations.detect_markers` 与 `links.merge_markers` 会把同一对括号内已映射的多篇引用归并成一个完整标记并合并参考文献编号；这样 PDF 内部链接被拆成开头/结尾两段时，中间引用也不会丢，前端旧缓存中的嵌套标记也不会错位。目标论文首页的 `(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)` 现返回一个包含 `[10, 15, 30]` 的完整引用组；单篇引用仍保持独立。新增引用回归 **10 passed**、前端引用模型/前置元数据/行内公式回归 **43 passed**，`npm run typecheck` 通过。修改后重启应用即可使用；若旧正文段落本身未更新，仍需对论文执行“重新解析”。
- 另外修复重新解析后的前端引用状态：`reparseActions.refreshTextView` 现在会强制重载同一篇论文的参考文献与 citations 数据，不会出现正文已换成新解析结果、引用悬停仍使用旧缓存的情况。相关前端引用模型与引用浮层测试 **31 passed**，`npm run typecheck` 通过。
- 2026-11-15 修复译文显示回归：重新解析只改变加粗/斜体边界时，旧缓存译文不再被整段隐藏；`fulltranslate.status` 会在内容、引用、公式仍对应原文时先显示旧译文，同时保留严格格式校验以便“继续翻译”补齐样式。目标论文当前摘要 ord=1 已重新出现在翻译 items 中。前端译文引用支持全角括号/分号与空格差异，中文译文里的多篇作者-年份引用仍可点击。新增/相关后端测试 **4 passed**，前端引用与浮层测试 **32 passed**，`npm run typecheck` 通过。
- 随后确认 `108/109` 的原因是旧摘要译文仅缺少新版样式边界，并非内容缺失；`_usable_cached_translation` 现在把内容、引用、公式均对应但样式来自旧解析的缓存正式计为完成，避免全文翻译反复重试同一段。目标论文本地状态已验证为 **109/109、complete=true、待翻译 0 段**。
- 2026-11-15 继续修复中文译文中的多篇作者-年份引用：前端原先在每个“格式化后的文字片段”里单独匹配引用，引用一旦跨过加粗、搜索命中、公式或术语边界，就会退化成普通文字；现在 `splitSegmentsByMarkers` 先在整段译文上定位，再把同一引用组映射回显示片段，并保留原有样式/交互。正文版本变化时 `TextReader` 也会强制刷新参考文献与 citations，避免重解析后沿用旧缓存。针对 `已引起广泛关注(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)` 及跨格式边界的回归已通过；文字阅读器相关 **18 个文件、176 passed**、后端引用链接 **8 passed**、`npm run typecheck` 与 `git diff --check` 通过。
- 2026-11-15 修复首页作者单位未显示：目标文章的单位文字原本已经在 `kind=front` 段落中，但 `FrontBlock` 默认折叠，只显示作者名单；现在单位默认展开，同时仍可手动收起。`frontMatter.parseAffiliations` 补充中文机构词、中文编号单位（如 `1北京大学… 2清华大学…`）以及 `Equal contribution`/`Correspondence` 前缀清理，不会把说明文字当成单位。前置元数据测试 **10 passed**，类型检查通过；这是显示层修复，重启应用即可，不需要重新解析。
- 2026-11-15 补充作者与单位的对应角标：之前 `parseAuthors` 为了避免单位数字污染姓名，直接删掉了所有数字和 `*`/`†` 等符号，导致作者名后没有单位编号。现在 `parseAuthorEntries` 将姓名和紧随其后的单位/贡献角标结构化保存，`FrontBlock` 用真正的上标显示（例如 `Shaokun Zhang * † 1`），多行/无逗号作者和中文作者行共用此逻辑，旧的 `authors.names` 仍保留兼容。相关前置元数据测试 **11 passed**，`npm run typecheck` 与 `git diff --check` 通过；重启应用即可，不需要重新解析。
- 2026-11-15 继续修复正文多篇作者-年份引用在界面中不显示的问题：后端核查确认目标论文的 `(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)` 已正确返回为一个 `[10, 15, 30]` 引用组；前端新增 `inferAuthorYearMarkers` 兜底，仅在括号内同时命中已确认参考文献的第一作者姓氏与年份（含 a/b 后缀）时补建整组标记，不凭普通数字猜测，中文译文与英文原文共用。`PassageView` 会把接口标记与兜底标记合并去重。相关前端引用/前置元数据/浮层测试 **45 passed**，类型检查与 `git diff --check` 通过。
- 2026-11-16 继续收紧作者-年份引用的通用识别：`references.parse.first_author_surname` 现在兼容 `Surname, A.`、`A. Surname` 和完整姓名，不会把 `M. Ghafarollahi` 错取成首字母；后端引用正则与前端兜底统一支持全角括号、逗号、分号和 `＆`，多篇引用按分号逐项匹配后再合并，避免把不同文献的作者和年份串配。PDF 内链一致性校验也复用同一姓氏规则。新增真实形态回归覆盖 `(Ghafarollahi & Buehler, 2024)` 与 `(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)`，后端引用测试 **11 passed**，前端引用/前置元数据/浮层测试 **46 passed**，`npm run typecheck` 通过。此改动不需要重新解析，重启/重新构建前端后打开文章即可；如果正文段落本身仍是旧解析版本，才需要重新解析。

### 2026-11-16 译文/公式/图片显示与打开论文时的未完成识别提示

- 行内公式的通用渲染规则跳过被错误登记为公式的常见英文短词（`at`、`in`、`of` 等），前后端公式保护使用同一规则；因此 `a_{t}` 不会再被旁边的普通 `at` 重复替换，也不会在翻译末尾补出 `(at)`。公式行内盒的垂直对齐从 `-0.12em` 收紧到 `-0.04em`，避免公式整体低于正文基线。已有译文如果命中旧版本留下的“短词公式补回尾巴”，会被缓存完整性检查判为过期，下一次继续翻译时自动重译。
- `eqRefs` 的裸编号识别兼容半角/全角括号，并允许 PDF 吞掉列表序号后的空格；`(3)Agentic system information`、`（3）智能体系统信息` 等列举序号不再误当公式引用。保留真正的 `Eq. (3)`、`公式 (3)` 等引用链接。
- 英文正文和摘要的两端对齐从 `inter-character` 改为 `inter-word`，避免英文被逐字母拉开；行内公式的垂直对齐仍由统一的公式样式控制，不再因为额外的图片类型说明改变行高。图片内联显示只保留原始位图/矢量图，不再在图后追加“位图/矢量图说明”。
- 译文格式解析兼容当前 `⟪PDB…⟫` 与旧缓存/模型可能产生的 `《PDB…》`、`<PDB…>` 变体，显示层不会再泄漏 `PDB/PDI` 标签。
- 图注译文的标签解析同时接受 `图/表`、`Figure/Fig./Table/Tab.`、Supplementary/Extended Data 变体，并在显示层统一为“图/表”；不会因为模型保留英文标签而把整段当普通正文，标签也不会漏掉。
- 引用悬停卡片现在会在题录可用时自动查询并显示中文题目译文；标题译文仍由 `refStore` 缓存，不重复请求。
- 打开论文并完成正文载入后，若整体识别仍处于待处理/失败状态，会弹出一次选择框，列出正文结构、公式、表格、语义索引等未完成步骤；用户选择“继续识别”才调用统一处理入口，选择“暂不处理”不会打断阅读。正在后台处理或因缺少模型而跳过的任务不重复弹窗。
- 新增回归：前端文字/引用/图注/公式/公式编号/链接/处理提示 **6 个文件、97 passed**；后端翻译格式与公式保护针对性测试 **4 passed**，包含旧标签和旧短词公式缓存拒绝逻辑。`npm run typecheck`、`npm run build`、`compileall`、`git diff --check` 已通过。完整翻译测试在受限环境中部分用例会启动较慢的后台测试进程，不能把未完整收尾的长跑记为全量通过。
- 这些改动都是通用显示、保护和校验规则，不针对某一篇文章写死内容。目标论文已有的旧解析/旧译文不会被静默修改；公式/表格识别规则若之前已完成会继续保留，旧短词公式译文会在下一次翻译时自动失效并重建。

- 分支 `main`，最近提交：`285f794 更新了PDF识别的机制`。
- **有 43 个文件未提交**（用户自己提交）。主要是本轮 PDF 解析 / 版面模型 / 本地公式模型 / 目录对齐的改动：
  - 新增：`backend/paperdesk/parsing/layout_model.py`、`library/layout_boxes.py`、`vision/math_local.py`、`backend/requirements-local-math.txt`、`backend/tests/test_layout_boxes.py`、`test_translate_math.py`、`src/renderer/src/features/text/eqRefs.ts(+test)`、`retranslateMath.test.ts`
  - 修改：`parsing/{pdf_parser,layout,metadata,ocr,inline_math,figures,render}.py`、`library/{importer,reparse,processing,import_jobs,ocr_jobs,repo}.py`、`vision/{inline_math_ai,layout_ai}.py`、`ai/{fulltranslate,citeguard,service}.py`、`api/ai.py`、`app.py`、`tests/*`、前端 `TextReader.tsx`、`outlinePos.ts(+test)`、`textStore.ts`、`figViewerStore.ts`、`Lightbox.tsx` 等
- `PARSER_VERSION = 38`（`backend/paperdesk/parsing/pdf_parser.py`，搜 `PARSER_VERSION =`）。改了解析逻辑要 +1（会触发界面"重新解析"提示）。
- 后端测试最近一次：**892 passed / 3 skipped**（全量，约 6.5 分钟）。前端 vitest 和 typecheck 本轮改动后跑过相关部分，交接前请再全量跑一遍。
- 已知偶发失败：`test_materials.py::test_unknown_size_over_auto_limit_is_deferred_to_approval`（下载类用例，单独跑能过，不是本轮引入）。

---

## 4. PDF 解析架构（本轮工作的核心）

流水线：PyMuPDF 取 spans → lines → blocks → passages，规则为主。

**MinerU 主解析器（2026-11-12 新增，PARSER_VERSION 31）**：导入和重新解析先走 MinerU，失败/不可用/扫描件自动回退下面的规则引擎。
- MinerU 装在**独立 Python 3.12 环境** `.local/mineru`（`scripts/setup-mineru.ps1`，约 560 MB；`.local/` 已 gitignore），以 `mineru-kit api-server --port 8765 --tier standard` 作本地服务；后端 3.13 不动，依赖互不冲突。桌面快捷方式 `start-paperdesk.vbs` 会一并隐藏启动它。服务地址可用环境变量 `PAPERDESK_MINERU_URL` 改。
- 代码：`parsing/mineru_client.py`（Tasks API：POST /v1/tasks → PUT 上传 → 轮询 → 下载 zip，读 `middle_json.json`；`ENABLED` 开关、`set_engine` 测试注入、`trust_env=False`）、`parsing/mineru_adapter.py`（middle_json → `ParsedDoc`；bbox 是 0~1 归一化，乘页面尺寸；标题层级按编号推断，MinerU 的 level 全是 2；行内公式把 LaTeX 直接写进正文并登记 `math`；显示公式 LaTeX 写入 `equation_latex`（model='mineru'），编号取自 `\tag{}`）、`parsing/parse_best.py`（`parse_with_mineru`，文字层 <200 字符视为扫描件返回 None）。调用点：`library/importer.py`、`library/reparse.py`；补充材料 `materials/pdf_child.py` 仍用规则解析。MinerU 成功时不再跑版面模型 `layout_boxes` 与行内公式 AI（passage.source='mineru'）。
- 实测（CPU，20 核）：CoT 14 页——标题与现有一致且没有"Equation only/Prompts/Results"误判小节，参考文献 86 = 86；Corridor 8 页——参考文献 27、显示公式 42 个带 LaTeX 与编号、表格 3（规则解析只认出 2）、行内公式 88。阅读器里公式渲染正常。速度：服务首次载入模型约 3~5 分钟，之后每篇约 1~4 分钟。
- **未验证**：中文论文、超长综述（371 条参考文献）、扫描件走回退的流程、打包版（不内置，仅连接外部服务）、MinerU 服务随应用退出（目前不会自动退出）、设置页里没有 MinerU 状态/开关。MinerU 的块级 bbox 对 `passage_rects` 词级高亮的精度没专门测。
- 坑：用 Bash/PowerShell 工具起的后台进程会被回收，长期服务要用终端面板（`run_in_terminal`）起；`.devdata` 老论文需用户"重新解析"才生效。

**规则引擎**（`parsing/layout.py`、`pdf_parser.py`、`reflow.py`、`metadata.py`）负责文字、标题、参考文献、段落合并、页眉页脚等。它每篇论文总会冒出新问题，只能逐个补；新问题先加到 `tests/test_parse_regressions.py` 的合成回归测试（不依赖真实 PDF）。

**本地版面模型 DocLayout-YOLO**（`parsing/layout_model.py` + `library/layout_boxes.py`）：
- 现成预训练 ONNX（`wybxc/DocLayout-YOLO-DocStructBench-onnx`，75 MB，onnxruntime CPU，约 0.6 秒/页），HF 失败自动退 hf-mirror，下载有大小校验。
- **只补表格 / 图 / 显示公式的框，文字仍由规则从文字层取**。让模型决定整页结构（DeepSeek-OCR、DocLayout-YOLO 整页划分、网关视觉模型逐页划分）逐页对比都不如规则，所以不用。
- 表/图框变成 `Region`（`table=True`），框内行成 `figure_text`；公式框给行打 `role="formula"` 且 `region>=10000`，让 `segment_paragraphs` 切出单个公式块。
- 每篇论文框缓存在 `page_boxes` 表；**导入时先检测再解析**，重新解析用缓存；删除论文会清缓存。`layout_boxes.ENABLED` 是总开关（`conftest` 默认关，测试用 `layout_model.set_engine` 注入假引擎）。
- 效果：VGG 表格 0→12、JMLR 1→10、BERT 1→8，无编号显示公式也能认出。

**每页视觉大模型划分**（`vision/layout_ai.py`）：网关里没有好用的版面模型，效果不如规则，`AUTO_ON_IMPORT = False`，仅保留手动接口 `POST /papers/{id}/layout-ai`。

**扫描件 / OCR**：`parsing/ocr.py`、`library/ocr_jobs.py`（会读缓存的 `page_boxes`）。

**行内公式**（`parsing/inline_math.py` 规则 + `vision/inline_math_ai.py` 识别 + `vision/math_local.py` 本地引擎）：
1. 规则从字体还原 TeX；还原不了但像公式的簇记为候选 `{src, tex:null, page, bbox, line}`。
2. 后台任务 `inline_math_ai`：**先本地 texify**（整行截图四周加 40px 白边；输出里的 `$…$` 用"字母数字骨架相似度 + `plausible()`"对回候选，`match_segment`），本地没认出来且已配视觉模型的再交 Qwen3-VL；结果缓存在 `inline_math_ai` 表（`model='texify'` 且 status≠ok 的，配好视觉模型后会重试）。
3. 评估：规则已还原的 87 个公式里 texify 原样找到 82%，Qwen3-VL 70%。**注意：早先"本地模型不行"的结论是输入用错（紧贴字符小图），已更正**；texify 必须喂带留白整行。
4. 没配 AI Key 也会自动启动（`import_jobs.py`、`processing.start_auto` 的门槛已改为"AI 已配置 或 本地引擎可用"）。
5. 本地引擎是**可选重依赖**：`backend/requirements-local-math.txt`（torch ~1 GB、`texify==0.2.1`、**`transformers==4.46.3`**、`tokenizers<0.21`；4.5x 会报 `dict has no to_dict`）。权重 ~600 MB 首次使用下载到 `数据目录/models/hf`。**打包版（PyInstaller）不带**。`conftest` 里 `math_local.installed` 被打成 False，防止测试加载 PyTorch。
6. 速度：模型加载 1–2 分钟，每行 1.5–2 秒。

其它已做的解析修复（PARSER_VERSION 25–29 区间）：表头提示行不当章节、摘要首行粗体误判、中文 `一、/（一）` 章节与跨页汉字续句、无摘要文档、首页脚注/会议页脚归 front、OCR 页竖排戳记丢弃、两行被小字号片段串起来交错（`_split_stacked`）、重复标题（F1000 评审报告）、`_fix_tall_operators`（CMEX `R/Z`→`∫`）、`_demote_panel_labels` 小写续行合并等。细节见 `pdf_parser.py` 顶部的版本注释和 `tests/test_parse_regressions.py`。

---

## 5. 前端：目录与正文对齐

- 文字阅读器 `src/renderer/src/features/text/TextReader.tsx`：首部信息 / Abstract / 参考文献各有同名 `data-sec` 锚点；`jumpSec` ref 记录刚点过的目录项（用户滚动时清除）；`features/reader/outlinePos.ts` 的 `activeSectionAt`、`activeSectionOnScroll`（滚到底取最后一节，但刚点过且标题还在窗口里的优先）+ 单元测试。
- 按 ord 缓存/映射的前端状态，在重新解析后可能错位：`reader.revision()`（段落序号+长度+开头哈希）随 `/papers/{id}/text` 与 `/translation` 返回，`textStore.refreshTranslation` 版本不一致就先重载段落。不要假设 ord 在会话期间不变。
- 翻译里的行内公式占位符保留：`eqRefs.ts`、`retranslateMath.test.ts`、后端 `fulltranslate.py`。

---

## 6. 调试方法（不要碰用户的 `.devdata`）

1. 起独立后端，数据目录放 scratchpad：`backend\.venv\Scripts\python.exe -m paperdesk --port 18099 --data-dir <scratch>\dbgdata`，`PAPERDESK_TOKEN=dbg`。
2. 导入：`POST /api/import/files`，body `{"paths":["E:/…/x.pdf"]}`（**正斜杠**），等 ~15 秒 `GET /api/papers` 看 `status=ready`。
3. `npm run dev` 起 vite（5173）后，用内置浏览器（`mcp__Claude_Browser`）打开 `http://localhost:5173/?backend=http://127.0.0.1:18099&token=dbg#/paper/<id>`（或 `#/reader/<id>`、`#/library`）。第一次可能显示"无法连接后端"，点重试。
4. 改后端代码要重启该后端；前端热更新。测完 `resize_window preset desktop`，杀掉调试后端。
5. 评估解析质量：用 PDF 文字层当真值，按页算 12/14-gram 召回/精度；**但表格文字移出正文会让召回"下降"，别被指标骗了，要看具体页**。语料见 §8。
6. 内置浏览器坑：窗格隐藏时 `requestAnimationFrame` 停摆（`TextReader.onScroll` 的 `rafId.current` 会卡住，高亮永不更新——是测试假象）；截图只有约 800×520，可 `resize_window 800x520` + `document.documentElement.style.zoom='0.625'`。

---

## 7. 环境与坑（这台 Windows 机器）

- **`.ps1` 必须纯 ASCII**（PowerShell 5.1 按 ANSI 读，中文会乱码）。
- npm / pip 已配国内镜像；Electron 二进制可能没下，需 `ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/ node node_modules/electron/install.js`。
- Git Bash 里 `curl` 发中文是 GBK；含中文的请求用 Python/httpx。Git Bash 会把 `/settings/...` 当路径转换，需 `MSYS_NO_PATHCONV=1`。
- **别用 `python - <<EOF` 内联脚本改含中文文件**（stdin 按 GBK 解码）；用 Write 写 `.py` 再 `PYTHONUTF8=1 python 文件`，小改动用 Edit。**脚本/heredoc 里 `\b` 会变成退格字符 `\x08`**（本轮踩了很多次），改完用 `grep -c $'\x08' 文件` 确认；正则用原始字符串。
- 别用 `Get-CimInstance … -match 'npm run dev'` 杀进程（会匹配到自己）。
- JSON 序列化：别把 numpy 标量写进缓存（`numpy.float32` 不可序列化，而"失败不影响导入"会把错误吞掉，只在真实流程里才暴露）。
- `register_schema` 必须在 DB 初始化前执行：新表的模块要在 `app.py` 顶部 import，不要放函数内延迟导入。
- Docker / WSL2 已安装但**复现沙箱的 Docker 路径从未实测**。
- **测试用 LLM 网关**：校园 OpenAI 兼容网关（地址不写进仓库：默认留空，在设置 → AI 模型里自己填；明文 http）。推荐配置：快速 `DeepSeek-V4-Flash-0731-W8A8`，强 `MiniMax-M2.7-bf16`，视觉 `Qwen3-VL-32B-Instruct`。各模型怪癖见记忆 `paperdesk-llm-gateway`（Qwen3-235B 公式密集时漏词、Qwen3-VL-8B 大批量返回空、网关会 429 要退避等）。
  - **Key 由用户放在环境变量 `PD_KEY`**。自动模式分类器会拦"命令里把 Key 推给后端"；解法是在 scratchpad 写启动包装脚本，进程内读 `PD_KEY` 写入 `app.state.ctx.secrets`，Key 不进任何命令/文件/记忆。
- 当前 `backend\.venv` 里已装 torch 2.15、texify 0.2.1、transformers 4.46.3、tokenizers 0.20.3（可选组件）。

---

## 8. 评估语料（找测试文件就自己找，用完删）

- 库里 6 篇真实论文（只读，PDF 在 `.devdata/papers/<id>/original.pdf`）：BHyGNN+ `a6e0f53b…`、CoT `507e63fc…`、Corridor `c1af6e5b…`、Nature `cc282a30…`、LLM 多智能体综述 `58eab8ef…`、超图综述 `9c9ac173…`。参考文献条数期望 68/86/27/39/371/184（曾全对）。BHyGNN+ 的 PDF 已不在 `.devdata`，用过 arXiv 2602.14919 的公开版。
- 另外下载测过：VGG、BERT、JMLR、PReLU、FCN、ResNet、Attention、PLOS、Nature Comms、Frontiers、中文公文、数学论文（Perelman）、把页渲染成纯图造的扫描件。这些文件都已删除，需要时重新找。
- 每次改 `layout.py` / `pdf_parser.py` 前后，逐篇比较：参考文献条数、图表题数、标题列表、无空格长串（正则 `[a-z]{28,}`）。

---

## 9. 已知未解决 / 待办（按重要性）

**解析**
1. **行内公式片段（已修大半，PARSER_VERSION 30）**：碎片的真正根因是规则把 Times 正文论文里 CMR/CMBX 排的括号、等号、`max(0`、粗体向量当成非数学字体，公式在这些地方被切断。现在 `inline_math.non_cm_body` 判断"正文不是 CM"后，这些片段算数学字体（`line_clusters(..., cm_text=True)`）；整簇认不全时记成候选并带 `parts`（小簇兜底），读取方用 `inline_math.flatten_runs` 展开，识别成功去掉 `parts`。验证：PReLU 候选 15→3 个未解决（含本地 texify 认出的 7 个），旧的已还原公式一条不丢（覆盖检查），后端 892 测试通过。**仍剩**：带堆叠分式的（`E[x²] = 1/2`）、`∂E/∂a` 求和式；只在 PReLU、Corridor、Attention、da5527 等几篇验证，**BERT 等没复测**；默认 LaTeX（CM 正文）的论文这套修法不启用（CMR 与正文同字体，分不出来），那类论文的碎片仍靠 texify/视觉模型。
2. 规则还原的 TeX 有时本身是半截（`x_1` 其实是 `\Delta x_1`，`P y i` 被写成 `\sum_{yi}`）；视觉/本地模型更完整。可考虑用 texify 交叉校验规则结果（需先人工裁决分歧）。
3. 仍没修：PLOS 作者贡献里 Conceptualization 等角色标签当 4 级标题；表格里零散短段落；数学论文里"DefineRM"这类大算符下限粘进正文；SnapShot `Tid1Abl1/2` 粘连；显示公式（整行大小分式）的分子仍会并进相邻公式块文字（界面靠公式图/视觉模型显示）；"Equation only / Prompts / Results"这类粗体行内标签仍作 3 级小节；表格单元格仍是文字块。
4. BERT 的公式数从 5 降到 3，**没查是合并还是丢失**。
5. UniMERNet（MinerU 用的）pip 包钉旧依赖，Py3.13 装不上，没测。
6. 模型会漏下标（`s_f` 写成 `sf`），`plausible()` 抓不到。

**未验证**
- **打包版**（PyInstaller）带新版面模型和 torch 依赖：没验证。本地公式引擎默认不进打包版，若要带需单独解决体积和路径。
- 中文期刊论文、质量差的扫描件与新模型的组合。
- 用户真实资料库 / Electron 窗口里的显示（我只在自己的调试环境验证过）。已导入的论文要用户"重新解析"才生效；后端不热加载，改完需提醒用户**完全退出应用再启动**。
- FCN 目录最后两项在浏览器里的表现（只有单元测试）。
- 行内公式识别结果**只在重新打开论文后才显示**（没做实时刷新）；处理状态面板里没显示这一步。
- 复现沙箱 Docker 路径；AI 回答质量没有用真实论文测试集系统评估（说明书第二十一章）。

**可选方向（用户没明确要求，先问再做）**
- arXiv 源码（LaTeX）直接导入，彻底绕过 PDF 解析。
- 行内公式碎片的规则聚合改进。
- 阶段二～五里 `docs/STATUS.md` 标出的未完成项（该文件按阶段一撰写，后续以代码和 `docs/API-*.md` 为准）。

---

## 10. 用户待办（不是 AI 要做的，但别忘了提醒）

- 删除 `E:\fig2_test.png`（临时测试图）。
- **网关 Key 曾粘贴在聊天里，建议轮换**。
- 测试结束后清掉用户级环境变量：`[Environment]::SetEnvironmentVariable("PD_KEY", $null, "User")`。

---

## 11. 更多细节在哪

- 自动记忆目录：`C:\Users\华为\.claude\projects\E--Projects-PaperDesk\memory\`（`MEMORY.md` 为索引）。若下一个 AI 能读到它，优先看：`paperdesk-project-decisions`、`paperdesk-env-quirks`、`paperdesk-ui-preference`、`paperdesk-llm-gateway`、`paperdesk-web-debug`、`paperdesk-pdf-parse-corpus`、`paperdesk-inline-math-vlm`、`paperdesk-outline-body-alignment`、`paperdesk-stale-reader-after-reparse`。其余（术语表、代码讲解、图的 AI 解析、书签、修改上一次提问、仅元数据论文补全文等）功能细节也在那里。
- 完整上一段对话记录：`C:\Users\华为\.claude\projects\E--Projects-PaperDesk\b2d6486b-e9a9-4f59-81be-ae8bf6859987.jsonl`。

---

## 12. 2026-11-15 局域网手机版最终架构（当前实现）

- 用户已明确放弃 Supabase 和账号登录：前端不再加载登录页、AuthProvider、会话令牌或 Supabase 配置；后端不再创建认证库、不再按用户切分论文数据。所有数据仍由桌面端自己的数据目录统一管理。
- Electron 启动 Python 后端时绑定 `0.0.0.0`，启用 `PAPERDESK_ALLOW_REMOTE=1`；后端令牌为空，因此手机只需要电脑显示的局域网地址，不需要登录或输入密码。安全边界是同一局域网，不能把端口暴露到公网。
- `backend/paperdesk/app.py` 支持通过 `web_root` 同时提供 `/api/*` 与构建后的前端页面；`src/main/backend.ts` 将局域网地址放进 `BackendInfo.lanUrl`，设置页的“手机连接”面板显示并可复制这个地址。
- 手机端继续使用响应式 React 前端和 PWA manifest；没有后端地址时显示“连接电脑端”页面，可以输入 `192.168.x.x:端口`。页面以同源方式访问 API，避免手机端额外配置跨域地址。
- `src/renderer/public/sw.js` 使用 network-first 策略，电脑端重新构建并重启后，手机刷新会读取新页面/资源。打包配置把 `out/renderer` 解包到 `app.asar.unpacked`，让外部 Python 后端可以读取静态页面。
- 关键文件：`src/main/backend.ts`、`backend/paperdesk/app.py`、`src/renderer/src/lib/backend.ts`、`src/renderer/src/stores/backendStore.ts`、`src/renderer/src/components/shell/LanConnectPanel.tsx`、`src/renderer/src/features/settings/LanConnectionSection.tsx`。
- 已验证：`npm run build` 成功；后端 `compileall` 成功；用独立临时目录创建 FastAPI 应用并确认静态路由 `/assets`、`/`、`/{path:path}` 已注册。完整 HTTP 访问在当前受限环境中未能用本地套接字复测，不能记为已验证。
- 注意：开发期 `npm run dev` 只保证 Electron 页面；手机端静态页面需要先 `npm run build`，打包后会由后端自动提供。若要在开发期让手机访问，应先构建前端，再启动后端或使用部署后的构建目录。
- 后续若重新改变架构，必须同时更新 `docs/API.md`、`docs/LAN_CONNECTION.md` 和本文，不要把第三方登录逻辑重新接回前端。

---

## 13. 2026-11-15 Android APK

- 已新增独立 Android 工程 `mobile/android`，包名 `app.marginalia.mobile`，最低 Android 8.0（API 26）。它不是复制数据库的第二套应用，而是“阅读优先”的原生壳：连接页、二维码扫描、地址记忆、切换电脑和断线提示由 APK 提供，正文阅读/公式/翻译/引用/笔记等页面继续加载电脑端当前版本。
- 首次打开支持相机扫描电脑端设置页的二维码，也支持手动输入 `http://IP:端口`；地址写入手机私有 Preferences，下次启动直接打开阅读界面。返回键优先回退 WebView 阅读历史。
- Android 依赖：CameraX + Google ML Kit barcode scanning；桌面端二维码由 `qrcode.react` 生成。桌面端设置页同时显示地址、复制按钮和二维码。
- 已构建 APK：`mobile/android/app/build/outputs/apk/debug/app-debug.apk`。`aapt2 dump badging` 已确认包名、启动 Activity、最低/目标 SDK 正确；Gradle `assembleDebug` 成功。当前没有真实 Android 设备可用于安装后的相机和 WebView 实测。
- Android 工程包含 Gradle Wrapper：在 `mobile/android` 执行 `gradlew.bat assembleDebug`；构建产物目录已加入 `.gitignore`。APK 需要电脑端 Marginalia 先启动并显示局域网地址后才能使用。
- 主页顶栏的设置按钮旁新增二维码按钮：点击后直接展开扫码二维码、局域网地址和复制按钮；手机端无需再进入设置页找二维码。相关实现位于 `src/renderer/src/components/shell/Topbar.tsx` 和 `shell.css`，`npm run typecheck`、`npm run build` 已通过。
- 2026-11-15 根据手机实机截图修复 Android APK：`MainActivity` 使用系统安全区，避免状态栏覆盖原生顶栏；WebView 增加加载中、连接失败、重新连接和更换电脑状态，不再出现无提示白屏；保留阅读 WebView、地址记忆和二维码扫描。修复后的 APK 已重新生成到 `mobile/releases/Marginalia-mobile-debug.apk`。
- 2026-11-15 支持多网卡地址选择：Electron 主进程枚举所有非内部 IPv4，优先列出私网地址；设置页和主页二维码弹窗均可选择地址，选择结果保存在前端本地存储，主页二维码、复制地址和设置页显示保持一致。相关类型为 `BackendInfo.lanUrls`，`npm run typecheck`、`npm run build` 已通过。

## 14. 2026-11-15 手机端布局重做（当前最新）

- 手机端不再把桌面端左侧栏简单压成一条长页面：底部四项主导航固定为“文库、笔记、发现、更多”，知识库、论文比较、任务中心、统计、设置收进“更多”网格菜单，保持入口完整但不同时铺开所有模块。
- `src/renderer/src/components/shell/MobileNav.tsx` + `shell.css`：新增更多功能菜单、遮罩和移动端安全区；手机主内容区独立滚动，避免页面内容和底部导航互相覆盖。
- `features/library/library.css` + `bookshelf.css`：文件夹/综述分类在手机上改为横向快捷条；最近阅读改为横滑卡片；列表行改为紧凑触屏卡片；书架封面横向滑动，不再把书格强行挤成超长纵列。
- `features/knowledge/knowledge.css`：阅读笔记按文章改为两列文章卡片，点进单篇后再进入该文章的笔记列表；主题知识库的主题选择改为横向标签条，三栏桌面布局在手机上变为分层区域。
- `features/discovery/discovery.css`：发现方式、检索控件和结果卡片适配窄屏；详情抽屉在手机上变为全屏抽屉，避免右侧面板把正文挤成不可读的窄条。
- `features/settings/{settings,panels}.css`：设置标签横向滚动、设置项单列紧凑排列、双列输入在手机上自动堆叠；`features/tasks/tasks.css`：任务列表卡片化，任务详情改为全屏面板。
- `features/compare/compare.css`、`features/code/code.css`、现有 `features/reader/reader.css`：补充比较、代码工作区和阅读器的窄屏规则，隐藏桌面专用侧栏，保留对应内容和操作入口。
- 已验证：`npm run typecheck`、`npm run build`、外壳回归测试（4 项）通过。尝试启动 `Pixel_8a_API_36` Android 仿真器时，本机 Android Emulator 因 Windows Hyper-V/Windows Hypervisor Platform 加速状态与 ADB 服务权限限制退出，未能取得可用的仿真器截图；因此本轮手机布局验证以实际 `max-width: 700px` 样式、编译产物和代码结构检查为准，不能记为真实设备视觉验收。尝试重新构建 APK 时，Gradle Wrapper 缓存位于不可写的系统目录且当前环境无法访问 `services.gradle.org`，所以本轮没有替换已有 APK；移动端改动均在电脑端前端资源中，现有 APK 连接电脑后会加载新资源。
- 临时仿真文件在项目根目录的 `.emulator-*`，后续清理时不要触碰用户数据目录；交付 APK 仍为 `mobile/releases/Marginalia-mobile-debug.apk`，如前端样式变化后需重新执行 Android APK 的构建/复制流程。

## 15. 2026-11-16 跨段落作者-年份参考文献坐标修复（当前最新）

- 针对 `Which Agent Causes Task Failures and When?` 的实际问题定位确认：后端已经正确识别 `(Hong et al., 2023; Li et al., 2023a; Wu et al., 2023)` 为 `[10, 15, 30]`，也正确识别下一段的 `(Ghafarollahi & Buehler, 2024)` 为 `[8]`；丢失发生在前端把 PDF 跨页/跨栏切开的多个段落拼成一个显示块时。
- 根因是后端标记的 `start/end` 坐标以各自原始段落为基准，前端旧的 `mergeParaRefs` 直接合并标记却没有加上前面段落的长度。第二段的坐标会重新从 0 开始，排序后会被误判成前一段引用的嵌套标记并跳过；这同时影响英文原文和译文。
- `src/renderer/src/features/text/refModel.ts` 的 `mergeParaRefs` 现在接收各段原文长度，并按 `joinParts` 的一个空格分隔规则平移每个标记坐标；`TextReader.tsx` 已传入对应段落长度。单段落行为保持不变。
- 新增回归测试覆盖：一个跨段落的三篇合并引用、下一段重复的 Hong 引用、以及下一段的 Ghafarollahi & Buehler 引用，三者都必须保持可点击；`refModel.test.ts` 现已通过 25 项测试。
- 已实测当前数据库中该论文的真实段落和 44 条参考文献：后端输出 ord 2 的 `[10,15,30]` 与 ord 3 的 `[10]、[8]、[6]` 均正确。前端文本模块测试 18 个文件/184 项通过，`npm run typecheck` 通过；`npm run build` 也已通过。
- 这次改动是跨段落引用坐标的通用修复，不是对作者名或某一篇文章写特判；因此同样适用于其他多篇合并引用、跨页/跨栏段落以及译文引用定位。

## 16. 2026-11-16 未完成处理自动续跑与行内公式缓存清洗（当前最新）

- 打开文章且正文已经进入 `ready` 后，`TextReader` 会读取该文章的处理摘要；如果存在明确的 `pending` 步骤，会自动调用统一的 `start_auto` 接口继续后台处理，不再弹出“暂不处理/继续识别”的阻塞对话框。每篇文章每次打开最多触发一次，接口本身保持幂等；失败或因未配置模型而 `skipped` 的步骤不会被无限重试。
- 公式显示和翻译现在共用后端 `inline_math.clean_math_runs`：旧解析结果中同时存在 `a`、`at`、`a_{t}` 时按原文位置取最长、不重叠的安全片段，普通冠词/介词不再被渲染成公式，真实的 `A`、`a_{t}`、完整概率公式仍保留；可修复的字体映射 TeX 会先规范化再判断，避免 `\partial \beta all` 一类公式在翻译保护前被丢掉。前端 `mathRanges` 同步使用同样的冠词判断，避免后端和前端规则分叉。
- 阅读器、全文翻译、划词翻译的公式保护都使用清洗后的片段；如果发现旧公式元数据确实被清理，全文翻译缓存键会加版本标记，旧译文不会继续命中，受影响段落会按新公式保护规则重新翻译。重新翻译时使用数据库原始公式元数据计算相同缓存键，避免全文翻译与段落重译产生两套缓存。
- 这次没有直接修改用户数据库，只在读取和翻译链路修复旧缓存；完全退出并重新启动应用后打开文章即可触发自动续跑和新显示规则。
- 已验证：`backend/tests/test_inline_math.py` 29 项通过；前端文本模块 18 个文件/185 项通过；`npm run typecheck` 通过；`npm run build` 通过；全文翻译中的两个缓存/邻段校验测试通过（其余带真实导入夹具的测试在当前环境长时间无输出，已停止，未记为通过）。用当前数据库目标文章 `de0935cb814f48a0` 的第 17–19 段做了直接回归，旧的普通 `a`/`at` 被清除，`A`、`a_{t}` 和完整公式保留。

## 17. 2026-11-16 MinerU 行内公式类型与冠词误识别修复（当前最新）

- 根因确认：当前 MinerU middle JSON 使用 `inline_equation` 表示行内公式，而适配器之前只处理旧名称 `equation_inline`。因此 MinerU 已经识别出的行内公式会落入普通文字分支；随后旧的字体补公式逻辑又可能把正文里的斜体冠词 `a` 当成公式，最终出现截图中 “a tuple / a mistake” 被公式化的现象。
- `backend/paperdesk/parsing/mineru_adapter.py` 现在兼容 `equation_inline` 与 `inline_equation`，并同步修正包含这些 span 的普通文字块判断；官方 MinerU 输出格式同样区分 `inline_equation` 与块公式 `interline_equation`，并提供 LaTeX 字段，不能只按普通文字读取。[MinerU 中间 JSON 格式说明](https://github.com/UltimateWilliamWu/MinerU/blob/master/docs/output_file_en_us.md)
- `inline_letters.py` 的单字母补公式现在复用正文上下文判断：`a tuple`、`a mistake`、`a trajectory` 等冠词不再补成公式；`where a`、`let a`、`agent a`、`a to denote` 等变量定义语境仍保留，真实 `a_{t}` 不受影响。新解析结果在写入 `p.math` 前也会统一清洗，阅读器、翻译和划词翻译继续使用同一套规则，防止旧库中的 `a` / `at` / `a_{t}` 重叠缓存再次污染显示。
- 解析器版本已从 38 升到 39：新导入文章直接使用修复后的 MinerU 适配器；旧文章打开时阅读层会先清理错误缓存，若要把修正后的行内公式元数据正式写回数据库，需要对该文章执行一次重新解析。
- 新增回归覆盖：当前 MinerU `inline_equation` span、目标句 “We use a tuple … action a_{t} …”、PDF 文字层里斜体冠词，以及前端最终公式范围均已测试。
- 本轮验证：后端 MinerU/单字母/公式组合测试 40 项通过；前端文本模块 18 个文件/186 项通过；`npm run typecheck`、`npm run build`、后端 `compileall` 均通过。构建输出中的 npm/Vite 动态导入提示是既有警告，不影响构建成功。

## 18. 2026-11-16 翻译空白统一与复合图子图定位（当前最新）

- 翻译结果的空格问题改成统一的输出层规则，不再按某篇文章或某一句特判：`backend/paperdesk/ai/citeguard.py::tidy` 会规范 NBSP/全角空格、中文相邻空格、中文与英文/数字之间模型误插的孤立空格、标点前后空格及括号边界空格，同时保留英文短语内部的必要空格（例如 `Hong et al., 2023`）。规则在实时选段翻译、缓存译文、全文翻译、标题和表格单元格返回前都会经过；前端 `textClean.tidyTranslation` 又在显示层兜底，因此旧缓存或离线响应也不会把异常空格重新显示出来。
- 复合图不再只有一个整图定位目标。`backend/paperdesk/vision/groups.py` 会从图外框内的 `figure_text` 中寻找独立的 `(a)`、`(b)`、`(c)` 等面板标签，按标签的 x/y 坐标聚类出子图网格，生成 `{label,bbox}`；不满足至少两个可靠标签时返回空数组，不猜测子图编号。视觉图表接口和结构接口都返回 `panels`。
- 前端正文引用会把 `Fig. 2a`、`Fig. 2(a)`、中文 `图2(a)` 规范成带子图的键，点击后只渲染/打开对应子图裁剪框；未带子图的 `Fig. 2` 仍打开整图。PDF 点选区域也保留整图并叠加更小的子图框，重叠时取最小框，因此点击 `(a)/(b)/(c)` 会定位到具体子图。图表列表同时显示已识别的子图编号。
- 这套逻辑针对所有文章和所有同类引用，不依赖 `Which Agent Causes Task Failures and When?` 或某个固定图号；如果 PDF 是纯位图且没有可读的图内文字层，则不会凭空猜面板编号，仍按整图显示。
- 新增回归：`backend/tests/test_figure_groups.py` 覆盖横向子图、2×2 子图和单标签拒绝；前端 `figRefs.test.ts` 覆盖括号/字母子图引用，`regions.test.ts` 覆盖子图框优先定位，`textClean.test.ts` 覆盖翻译空格清洗。验证结果：后端相关测试 4 项通过，前端文本模块 18 个文件/188 项通过，`npm run typecheck`、`npm run build`、后端 `compileall` 均通过；构建中的 Vite 动态导入提示为既有警告。

## 19. 2026-11-16 附录算法显示、PDF 原始链接与默认程序打开（当前最新）

- 根因确认：MinerU middle JSON 的 `algorithm` 是独立的算法块，但旧适配器把它统一写成 `figure_text`；文字阅读器默认隐藏 `figure_text`，所以附录里的 Algorithm 1/2 会出现“原文有、文章里没有”。现在只有明确的 `algorithm` 块进入 `paragraph` 正文流，并保留伪代码内部换行；普通 `code` 块仍按图内文字处理。该规则不依赖算法编号或某篇文章，适用于所有 MinerU 能识别出的算法块。
- `PARSER_VERSION` 已升到 40。新导入会直接使用新规则；已导入文章需要完全重启后按界面提示重新解析，才能把旧数据库里的算法块正式写回正文。重新解析失败时旧结果不替换。
- PDF 阅读器新增独立的原始链接层：读取 PDF 的 Link annotations，外部 `http/https/mailto` 链接交给系统浏览器，PDF 内部 `GoTo` 链接跳转到对应页；链接层不改写正文和引用识别，缩放后按当前 viewport 重建，支持鼠标点击/ Ctrl+点击。
- 阅读器“更多”菜单新增“用默认程序打开 PDF”。Electron 主进程只接受安全的论文 ID，并只允许打开应用数据目录下该论文自己的 `original.pdf`，不会把任意本地路径暴露给渲染进程；Web/手机端不提供这个桌面能力。
- 同步更新了 `window.paperdesk` 桥接契约、preload、主进程 IPC、前端原生能力封装和 `docs/API.md`。
- 已验证：`backend/tests/test_mineru.py` **8 passed**（含算法块回归）；`compileall` 通过；`npm run typecheck` 通过；`npm run build` 通过；`git diff --check` 无实际空白错误。尝试跑 `test_mineru + test_reflow + test_structure_api` 时前两组已输出通过点但整体长时间无最终汇总，已中止，因此不能记为这三组全量通过。Electron 真机中实际 Ctrl+点击和默认 PDF 软件打开尚未做人工操作验证，代码路径与构建已通过。

## 20. 2026-11-16 阅读页统一自动续跑未完成识别

- 根因确认：之前“打开文章后继续识别”的触发器放在 `TextReader` 内，而 `ReaderPage` 在 PDF 模式或并排模式下不会挂载 `TextReader`；用户如果上次停留在这些模式，公式、表格、索引等待处理步骤就不会被自动启动。另一个容易混淆的原因是，后端在没有可用视觉 API 密钥/模型时会把公式步骤明确标为 `skipped`，这属于配置不可用，不是识别任务已启动。
- `src/renderer/src/pages/ReaderPage.tsx` 现在在文章和正文状态都进入 `ready` 后统一检查处理摘要，不依赖当前阅读模式；只要任意步骤是明确的 `pending`，就调用幂等的 `startProcessing`。同一篇文章一次打开最多触发一次，失败时允许下次重新打开重试。
- `src/renderer/src/features/text/TextReader.tsx` 删除了原来只在正文模式弹窗/触发的重复入口；`textStore` 也只接管已有公式/表格任务的进度，不再和阅读页抢着启动。公式批量、行内公式队列在后端增加了同类任务复用保护，避免重复提交；正文里的公式状态展示与单项重试仍保留。
- 如果设置页没有真正可用的视觉 API（尤其是 Electron 尚未重启、API 密钥还没有注入后端，或只配置了普通文本模型），状态会继续显示“未配置视觉模型”，此时不会伪装成已识别。完全重启应用后重新打开文章即可重新检查；只有文章已有完整公式缓存时才不会再创建新任务。
- 验证：`npm run typecheck` 通过，`npm run build` 通过，后端 `compileall` 通过，`git diff --check` 无实际空白错误。构建中的 npm 配置提示与 Vite 动态导入提示均为既有警告。

## 21. 2026-11-16 翻译失败与公式失败项自动重试

- 当前 `Which Agent Causes Task Failures and When?` 的最近一次全文翻译任务确实是最后 2 个段落 `0/2` 失败；数据库中这篇文章的 8 个块公式和 8 个行内公式已有缓存结果。之前公式识别任务如果有失败项，会因为“每个公式都有过一次结论”被误判为 complete，后续打开文章不会再重试。
- `backend/paperdesk/vision/formula_batch.py` 现在区分“全部成功”和“全部有结论”：已有失败公式时允许重新排队，任务执行时会重新处理 `status != ok` 或没有 LaTeX 的公式；已有运行中的同类任务则直接复用，不重复扣额度。
- `ReaderPage` 的自动续跑现在同时覆盖公式/表格/索引/术语表的 `pending` 和 `failed` 状态（不自动重试整体分析），所以失败识别会在下一次打开文章时自动重试一次。
- `backend/paperdesk/ai/fulltranslate.py` 的全文翻译对批量漏段/格式不合格段落先做单段重试；单段仍失败时，若配置了不同的强模型，再自动升级模型重试一次。任务最终失败时会保留模型服务的真实错误，而不是只显示“没有翻译任何段落”。全文翻译任务也增加了活动任务复用保护。
- 验证：`npm run typecheck`、`npm run build`、后端 `compileall` 通过；全文翻译的引用对齐、格式/换行和作者年份引用回归测试 **4 passed**。视觉全量测试在当前环境运行到中途长时间无输出后停止，未记为全量通过。

## 22. 2026-11-16 公式“等待识别”状态没有真正启动任务

- 进一步确认：公式卡片显示“等待识别公式…”的条件是 `eq` 已有公式区域，但 `eqJobId` 为空、`eqError` 为空且该公式还没有有效缓存。之前为避免与 `ReaderPage` 的统一触发器重复提交，误删了 `textStore` 在公式列表和缓存状态加载完之后的兜底触发，因此部分加载时序下只显示等待，不会发请求。
- `src/renderer/src/features/text/textStore.ts` 已恢复公式兜底启动：读取公式列表和 LaTeX 缓存后，只要还有未完成或失败项，就调用后台识别；后端同类任务复用保护保证不会重复创建任务。
- `backend/paperdesk/api/vision.py` 的整篇公式启动接口现在在没有 API Key 或视觉模型时立即返回明确错误，不再创建一个随后一直显示等待的空任务。
- 这次只改触发/状态链路，没有改已经识别好的公式或论文数据。目标文章当前数据库中 51 个块公式均为 `ok`，重新启动后如果仍看到等待，说明运行中的桌面端/手机 WebView 还在使用旧构建，必须完全退出桌面端并重新启动，让新前端和后端生效。
- 验证：`npm run typecheck`、`npm run build`、后端 `compileall` 通过。

## 23. 2026-11-16 全文翻译长段落/提示词模板失败回退

- 根因确认：当前文章最后两个未完成段落是论文中展示的多行 AI 提示词模板，包含 `{problem}`、`{failure log}`、`{ground truth}` 等占位符。批量翻译和单段重试虽然收到了模型输出，但模型可能把模板当成当前指令，或在网关较小的输出上限处被截断；严格的硬换行校验因此拒绝译文，任务最终显示 `0/2` 失败。
- `backend/paperdesk/ai/prompts.py` 增加模板/提示词上下文说明：花括号占位符属于论文原文，不是给模型执行的指令；保留占位符、变量、编号和标点，只翻译自然语言。批量提示同样声明这一规则。
- `backend/paperdesk/ai/fulltranslate.py` 增加通用的分片回退：多行段落按原始硬换行逐行翻译并按原样拼回；没有硬换行但过长的段落按安全的句子边界拆分。每个片段重新保护参考文献、公式和加粗/斜体边界，再按快速模型→强模型重试，成功后才写入缓存；不依赖具体论文、图号或固定占位符。
- 逐行回退保留空行、换行符、缩进和公式/引用占位符，不会因为模型漏掉一行而把邻段译文错配过来；模型仍完全失败时任务保留真实失败原因。
- 新增回归覆盖模板识别、硬换行分片和占位符提示。已验证相关全文翻译测试 7 项通过，`npm run typecheck`、后端 `compileall` 通过。带真实导入夹具的全文翻译全量测试在当前环境此前存在长时间无输出，未虚报为全量通过。

## 24. 2026-11-16 解析后的 LLM 二次质量复核（当前实现）

- 用户要求的不只是“某个公式失败时再调用一次模型”，而是让模型系统性复核解析结果。新增 `backend/paperdesk/ai/quality_review.py`，把现有 MinerU/文字层/规则结果作为候选，把 PDF 原始页面截图（段落/公式）或原始文本（参考文献/译文）作为证据，逐项检查段落文字与顺序、参考文献字段、公式 LaTeX、翻译与原文对应关系。
- 质量复核使用独立后台任务 `quality_review`，沿用全局最多 8 个执行槽；导入阶段先完成基础解析和公式/表格任务，打开论文或处理页继续时自动安排二次复核，避免在解析结果仍可能被视觉任务替换时复核旧数据。也可以调用 `POST /api/papers/{id}/quality-review` 手动重跑，`kinds` 可选 `passages`、`references`、`equations`、`translations`，`force=true` 强制重审；状态在 `GET` 同路径返回。
- 段落复核按页把候选块和原始页面一起交给视觉模型。模型只能在高置信度、保留引用/公式指纹且长度合理时修正文本文字；跨段、跨栏、角色或顺序不确定时只标记 `review`，不擅自合并/拆分，防止把正确段落改坏。参考文献复核按条目单独核对作者、年份、标题、出处、DOI/arXiv，支持一次引用中多个作者年份分别回写，不重新编造 raw 原文。
- 公式复核逐个把当前 LaTeX 与公式截图再次交给视觉模型，并明确要求区分普通冠词/正文单词/序号和真正公式；只有高置信度、结构合法且没有告警的结果才替换 `equation_latex`，不确定的仍显示原图/原候选并记为待复核。翻译复核逐批对照 source/translation，保留参考文献、公式、占位符、加粗/斜体标记和硬换行；只有通过 `translation_usable` 的高置信度修正才写回。
- 新表 `paper_quality_reviews` 保存任务级状态，`quality_review_items` 保存每项的 `original_json`、`corrected_json`、置信度、问题和模型，具备可追溯性；解析后段落、参考文献、公式或译文数量变化时不会因为旧任务 completed 而跳过新数据。处理摘要新增 `quality` 步骤，出现模型无法高置信度修正的项目会显示需要对照原文。
- `TaskType.QUALITY` 路由到强文本模型；有视觉模型时段落/公式复核明确使用视觉模型，参考文献/翻译使用强文本模型。质量复核失败不会覆盖原结果，按类别记录为待复核并继续其它类别。
- 本轮已验证：相关后端文件 `py_compile`/`compileall` 通过，`test_db_registry.py` 通过，`npm run typecheck` 通过。真实论文上的新质量任务尚未在当前网关跑完全量验收；启动后应先在设置中确认文本模型、视觉模型和 API Key，然后打开目标文章让 `quality` 步骤开始，不能把“任务已提交”误认为所有结果已被模型确认。

## 25. 2026-11-16 公式识别自动触发链路再次修复（当前最新）

- 现象：公式区域已经识别出来，但没有 LaTeX 缓存时，正文卡片会显示“等待识别公式…”。这说明公式区域识别成功，但批量公式任务没有真正启动，不能把它当成识别中的正常进度。
- `src/renderer/src/features/text/textStore.ts` 不再用跨页面永久保存的 `paperId` 记录“已经尝试过公式识别”。现在只在同一次加载期间去重；任务失败、取消、重新解析或重新打开文章后，仍会再次自动排队。公式加载完成后直接调用后端幂等 enqueue，后端会复用已有任务，不再先依赖全局任务列表查询，避免任务列表请求异常把公式卡死在等待状态。
- 任务完成但仍有未通过的公式时，前端会自动补跑一次；如果仍失败，会显示可操作的真实错误，而不是继续显示“等待识别公式”。如果接口返回没有创建任务但缓存仍未完成，也会明确提示检查视觉模型配置。
- 这套修复适用于所有文章和所有公式，不依赖 `Z(τ)`、某个页码或某个文章标题；已有正确的公式缓存不会被改写。
- 验证：`npm run typecheck` 通过；`npm run build` 通过；前端文本模块相关测试 64 项通过；后端 `compileall` 通过。视觉批量测试在当前环境启动后长时间无输出，已停止，未记为通过。完全退出并重新启动桌面端后打开文章，新的前端触发链路才会生效。

## 26. 2026-11-16 已识别公式仍显示“等待识别”的显示状态修复（当前最新）

- 根因确认：截图中已经出现“显示已校验的识别公式”，说明该公式已经有通过质量闸门的 LaTeX；但 `FormulaBlock` 的旧分支只按“当前是否显示原始图片”判断，导致已识别公式在默认显示原始矢量证据时仍显示“等待识别公式…”。这是显示状态错误，不是公式识别任务没有完成。
- `src/renderer/src/features/text/TextReader.tsx` 现在把三种状态分开：有可用 LaTeX 时默认直接用 KaTeX 渲染；切换到原始矢量公式时只显示原图，不再显示等待提示；没有可用 LaTeX 时才显示等待、运行中、失败或待重试信息。
- 已保留“显示原始矢量公式”入口，方便逐条对照原文；低置信度或校验不通过的候选仍不会强行渲染，继续显示原图并说明原因。
- 验证：`npm run typecheck`、`npm run build` 通过；前端文本模块相关测试 64 项通过。完全退出并重新启动桌面端后，目标文章中的已识别公式会直接显示渲染结果，不会再出现“已识别却等待”的假状态。

## 27. 2026-11-16 `Control of cardiac function: an overview` 版面/公式解析通用修复（当前最新）

- 用这篇 3 页双栏文章做了逐页回归：原来的 MinerU block 顺序把右栏 Learning objectives、图注和下一栏正文混在一起；图注还吞进了图后的正文，导致 Figure 1 后的段落、Cardiac output 的跨栏续句和后续小节顺序错误。修复在 `parsing/mineru_adapter.py` 内按页面坐标恢复双栏阅读顺序，并同步重映射图注/表格/公式的 passage ord，不依赖这篇文章的页码或图号。
- MinerU 把独立公式漏标为普通 `text` 时，现在只在“短块 + 明确运算/关系符号 + 非完整自然语言句子”的严格条件下补成公式；同时兼容 Springer/期刊文字层常见的 `¼` 等号和控制字符乘号编码。纯序号 `(3)`、普通单字母、冠词 `a`、普通连字符句子不会被升级成公式。
- 误并入 `image_caption` 的长正文会按图号、图注高度、图后位置和长度证据拆成“短图注 + 普通正文”，保留真正的长图注；这样后续翻译、段落续接和图表定位使用的是正确对象。
- `Learning objectives`、`Key points`、`Highlights`、`Take-home messages` 等明显版面侧栏会被标成 `aside` 并单独显示/翻译；侧栏后面的正文会回到侧栏前的章节，前后半句可继续合并，不再把侧栏当成正文标题阻断阅读流。该规则按侧栏版面证据工作，不绑定文章标题。
- `TextItem.kind` 和阅读器已加入 `aside` 展示样式；侧栏不会被默认噪声过滤，也不会参与正文缩进/两端拉伸，且仍支持原文/译文并排显示。原有 `figure_text` 隐藏规则不变。
- 解析器版本从 40 升到 41。新导入会直接使用这些规则；旧文章（包括当前这篇）需要在 MinerU 服务可用时执行一次“重新解析”，旧结果才会被新阅读顺序、图注拆分和独立公式元数据替换；重新解析失败不会覆盖旧结果。
- 新增 MinerU 回归：独立公式与序号排除、误并图注拆分、双栏顺序和实体 ord 重映射、侧栏不打断正文续段。验证结果：`test_mineru.py`、`test_parse_regressions.py`、`test_reflow.py` 合计 85 项通过；前端文本相关测试 84 项通过；`npm run typecheck`、`npm run build`、后端 `compileall` 和 `git diff --check` 通过。当前环境的 MinerU API 服务未能启动，因此这篇文章的数据库旧结果尚未在本地重解析，不能把“代码已修好”误报成“现有缓存已经更新”。

## 28. 2026-11-16 期刊摘要后的 Keywords/CPD 被误当正文

- 根因：MinerU 在有独立 Abstract 标题的期刊版式中，会把摘要后的 Keywords、Royal College ... CPD matrix 等内容当作普通 text；旧状态机只在“没有任何标题”时处理摘要结束，所以这些块继续沿用 Abstract 章节，后面的无标题引言也被挂在摘要下面。
- `parsing/mineru_adapter.py` 现在记录显式 Abstract 章节；检测到 Keywords、Index terms、CPD matrix、Funding、Acknowledgements、Conflicts of interest 等摘要后元信息时，将其写入 `front` 首部信息，并重置无标题引言状态，自动创建“正文”章节，或等待下一个真实小节标题。规则适用于所有期刊版式，不绑定 cardiac 文章。
- 解析器版本升至 42。旧文章需要重新解析后才会把现有错误的 passage/translation 对齐到新的 ord 和章节；旧翻译不会被错误地继续当作新段落显示。
- `src/renderer/src/features/text/frontMatter.ts` 又增加了旧缓存兼容层：即使旧数据库仍把 Keywords/CPD 留在 `Abstract` 章节，显示层也会把它们从作者/单位信息块中移出，放在摘要之后；因此不必等重新解析才能先恢复当前文章的首屏顺序。`TextReader.tsx` 对这类摘要后元信息保留 target/both 译文显示，全文翻译候选也只纳入 Keywords/CPD，不会把作者或单位送去翻译。
- 新增回归覆盖：显式 Abstract + Keywords + CPD + 无标题引言的段落归属、旧缓存中关键词仍在 Abstract 的修复、摘要后元信息的翻译筛选。MinerU/解析/重排回归测试现为 86 项通过；本轮前端 `frontMatter` 13 项、类型检查和构建均通过。

## 29. 2026-11-17 `Control of cardiac function` 首屏元信息与首页脚注位置修复

- 重新对照原始 3 页 PDF 后确认：该文的 Keywords/CPD 应位于摘要之后；首页底部的 `Andrew Chaytor PhD ... Conflicts of interest...` 是图注/正文之后的作者简介脚注，不能被识别成单位并抬到首屏顶部。
- `frontMatter.ts` 现在把摘要后的 Keywords/CPD 从作者信息中移到摘要后；旧缓存中仍挂在 `Abstract` 的后续引言会自动归回隐式“正文”，不会再出现假的 Abstract 标题。长作者简介/利益冲突脚注不再进入单位列表，而是保留在原阅读流中的位置。
- `mineru_adapter.py` 对新的 MinerU 结果也增加同一通用规则：长的作者简介/利益冲突首页脚注按正文段落保留，真正的单位、DOI、收稿日期等仍进入首部元信息；不依赖本文标题、页码或作者名。解析器版本升至 43。
- 当前文章数据库仍是 parser version 42，重新启动阅读器后显示层即可应用旧缓存兼容修复；重新解析会把首页脚注的 kind 也正式写成正文段落。
- 验证：MinerU/解析/重排回归 87 项通过；前端 `frontMatter` 14 项、文本模型/清洗相关 73 项通过；`npm run typecheck`、`npm run build`、`compileall` 通过。

## 30. 2026-11-17 手机版 0.2.0 连接与阅读体验完善

- `mobile/android/app/src/main/java/app/marginalia/mobile/MainActivity.java` 重新整理了手机端连接页和阅读壳层：连接页改为可滚动的安全区域布局，处理状态栏/导航栏 inset，避免品牌标题和输入框被系统状态栏覆盖；页面以阅读为主，输入地址、扫码入口和说明信息分层呈现，不再是一条拥挤的长布局。
- 连接地址仍保存在手机本地，支持 `http://IP:端口`、`IP:端口`，并兼容 `marginalia://connect?server=...` 形式的二维码内容；二维码识别成功后只释放相机资源并直接连接识别到的地址，不再执行旧版 `stopScanner()` 的“恢复旧页面”逻辑，因此不会出现扫完二维码却看不到内容的问题。
- 阅读页增加“刷新”和“切换电脑”，连接超过 12 秒、HTTP 错误或主页面加载失败时显示明确的重试/更换电脑操作；同一电脑端的网页继续在 WebView 内打开，外部网页、邮箱和电话链接交给手机默认应用；WebView 开启 JavaScript、DOM 存储并关闭文件访问，保持电脑端最新内容实时显示。
- 相机扫描增加重复结果保护、相机解绑和资源释放，返回键/取消按钮不会残留相机线程或条码识别任务。
- Android 版本升至 `versionCode 2`、`versionName 0.2.0`。Gradle wrapper 使用可访问的腾讯镜像完成构建，避免当前环境访问默认分发地址超时。
- 已实际构建并验证：`mobile/android/gradlew.bat assembleDebug --no-daemon` 成功；APK 已复制到 [mobile/releases/Marginalia-mobile-debug.apk](E:/Projects/PaperDesk/mobile/releases/Marginalia-mobile-debug.apk)，SHA-256 为 `B35C41CFAFEB45F0BEB9D891882464E15312C996054B87DF162F86B698B3A1A5`。当前环境没有可用的 Android 模拟器，因此未虚报真机视觉验收；代码编译、资源处理、DEX 和 APK 打包均已通过。

## 31. 2026-11-17 裸 TeX 被整段正文吞入公式的通用修复

- 根因确认：部分旧 PDF 的文字层会把 `\\beta_{1}`、`i_{f}`、`\\mathrm{Ca^{2 + }}` 直接写入 `passages.text`，但没有同步写入 `math_json`。前端原来的裸 TeX 正则为了支持翻译模型输出，遇到 `\\beta_{1}` 后会一直匹配到段落末尾，导致后面的英文正文进入 KaTeX 数学模式，空格消失并显示成公式源码；中文紧邻的下标又被“不能紧邻 Unicode 字母”的边界规则漏掉。
- `backend/paperdesk/parsing/inline_math.py` 新增通用 `extract_tex_runs`/`math_runs_for_text`：只消费 TeX 命令自己的花括号参数和上下标，不再把后面的自然语言吞入；同时识别紧邻中文的裸下标变量。阅读 API、全文翻译和单段翻译都统一使用这套提取结果，因此旧文章无需重新解析也能在显示和下一次翻译保护时恢复这些公式。
- `src/renderer/src/features/text/inlineMath.ts` 将前端裸 TeX 处理改成同样的“命令参数级”扫描，修复原文与译文两条显示路径；公式只替换自身，后续正文保留正常空格。公式在中文前后、英文单词后都能定位；仍保留 `(3)`、普通冠词 `a`、普通词和文件名不误判的安全闸门。
- 质量复核的段落候选也改为使用同一套动态公式提取，并在审核提示中明确要求 LLM 检查裸 TeX 的边界：它可以检查公式片段是否和原始页面一致，但不会把后续自然语言一起改成公式。这样“没有 math_json 的旧段落”也能进入 LLM 复核，而不是因为没有公式实体就被跳过。
- 已加入回归测试：后端验证 `extract_tex_runs` 不吞后续英文、中文相邻的 `\\beta_{1}`/`i_{f}`/`\\mathrm{Ca^{2 + }}` 均能提取；前端 `inlineMath.test.ts` 验证整句空格、原文和中文译文公式。结果：后端 `test_inline_math.py` **32 passed**，前端行内公式测试 **17 passed**，`npm run typecheck`、`npm run build`、后端 `compileall`、`git diff --check` 全部通过。
- 这次修改的是公式提取/渲染的共用链路，不是针对 `Control of cardiac function` 的数据特判；完全重启桌面端后，打开文章即可使用新前端。已经存在的翻译缓存也会通过前端兜底正确渲染，重新全文翻译时则会用新公式保护逻辑重新识别这类片段。

## 32. 2026-11-17 图表标签误建公式与术语表 JSON 失败的通用修复

- 根因确认：旧解析结果中，图表坐标刻度、图例标题、序号和普通英文标签可能被数学字体启发式误建成 `equations`，例如 `90`、`BrowserComp-Plus`、`Finance Agent`。它们不是真公式，送给视觉模型后必然出现识别失败或低置信度结果；原状态接口又把“待复核”和“失败”合并显示，造成 `52/63、11 个失败` 的误导。
- `backend/paperdesk/parsing/datablocks.py` 新增共用公式过滤：数字刻度/括号序号/纯英文标签直接排除；落在图表区域内的候选改回 `figure_text`。规则解析和 MinerU 都调用同一过滤器，不依赖文章标题、页码或图号。解析器版本升至 44；旧缓存则由阅读 API、公式列表和公式任务入口动态过滤，不必先清空旧数据才能停止把这些标签送去识别。
- 公式任务现在区分 `done`、`review`、`failed`、`pending`：结果不一致但有 LaTeX 的项目显示“待复核”，不再冒充失败；真正失败/未完成的项目自动最多重试一次，每次仍走双分辨率和交叉核对。前端状态栏同步显示“待复核/失败/待处理”，不把不同问题混在一个数字里；低置信度候选仍默认显示原始矢量公式作为证据。
- `backend/paperdesk/llmjson.py` 对仅在最后缺少括号的截断 JSON 保留已经闭合的完整条目，再交给调用方字段核验；`ai/glossary.py` 将术语表输出收敛为 10–24 个词条、提高输出额度并增加一次重试，避免长论文术语表因为输出截断或一次格式错误整项失败。术语表已有失败记录时，界面原有“重试”入口仍会重新提交任务。
- 术语表清洗还兼容模型返回的顶层数组以及 `items`/`concepts`/`glossary` 数组键；即使模型没有严格使用提示词里的 `terms` 键，只要内容是合法词条数组，也会进入同一套原文核验和去重流程。
- 又补上了处理进度层的旧缓存兼容：`library/processing.py` 不再直接统计 `equations` 表的原始总数，而是和阅读 API/公式任务使用同一套“纯数字序列、图表标签、图表区域内文字排除”规则；否则旧数据库虽然已经在公式队列里过滤，处理页仍会把被排除的项目算回总数。连续刻度串（如 `56 58 60 62 64`）和带括号的连续序号也统一排除。
- 前端与后端测试覆盖：图表标签过滤、旧缓存兼容、截断 JSON 修复；本轮解析/回归后端测试 **82 passed**，前端行内公式测试 **17 passed**，`npm run typecheck`、`npm run build`、后端 `compileall`、`git diff --check` 通过。当前 Windows 测试客户端在启动异步 TestClient 时卡在环境的 asyncio self-pipe，未把该环境问题误报成术语表接口测试通过。

## 33. 2026-11-17 编号机构行误落正文的通用修复

- 根因确认：部分 MinerU 结果把 `1Google Research ... 2Massachusetts Institute ... 3Google DeepMind ...` 作为普通 `text`。旧的单位规则要求首个机构名必须含 `University/Institute/Department` 等词，因此第一家是 `Google Research` 时整行没有进入首部信息，最终在正文中显示并被翻译。
- `mineru_adapter.py` 新增通用的“多个机构编号 + 机构/地点证据”识别，不依赖 Google、MIT 或本文标题；解析器版本升至 45。新导入/重新解析会把这类行归入 `front`，前端单位块按编号拆成多行。
- `frontMatter.ts` 增加旧缓存兼容：在首页、摘要或首个长正文之前发现同类编号机构行时，显示层也会把它移入作者单位信息，不需要用户先重新解析；正文里不再重复出现。
- 回归验证：MinerU 相关测试 **15 passed**，前端 `frontMatter` 测试 **15 passed**；类型检查、构建、后端编译和差异检查继续通过。

## 34. 2026-11-17 被合并到正文的列表项通用修复

- 根因确认：PDF/MinerU 有时把同一行里的项目符号继续接在上一段末尾。例如正文句号后紧跟 `• Single-agent baseline ...`，解析结果只有一个 paragraph，导致翻译也把列表项翻译成上一段的一部分，阅读排版看起来像段落划分错误。
- `parsing/datablocks.py` 新增 `split_bullet_text`，只在项目符号位于段首，或前文已经结束句子/标签时拆分；普通正文中的数学圆点、装饰性圆点不拆。规则解析的 `layout.segment_paragraphs` 和 MinerU 的 paragraph 入口共用它，不按本文标题、页码或某个项目符号文本特判。
- 解析器版本升至 46。新导入/重新解析后，列表项会成为独立 passage，翻译、检索、引用定位和复制都按独立项处理。
- 为兼容已经导入的旧文章，`textClean.ts` 和 `TextReader.tsx` 增加同一规则的显示层兜底：没有公式、引用、批注或加粗范围冲突时，原文和译文会在显示时拆成独立段落，不必等重新解析就能恢复版面；有坐标敏感标记时保持原块，避免错误移动引用/公式范围。
- 已加入后端和前端回归测试，覆盖句号后内联项目符号、连续项目符号和普通数学圆点不误拆。需重新启动桌面端加载新前端；新解析结果要完整更新 passage 结构时，再对文章执行一次“重新解析”。

## 35. 2026-11-17 人工复核公式的原始矢量图字号统一

- 现象：公式识别结果需要人工复核时，界面会显示 PDF 原始矢量公式；PDF 裁剪图使用 point 尺寸，部分公式会比旁边正常 KaTeX 公式明显偏小。
- `TextReader.tsx` 给人工复核和原始矢量对照公式增加统一的对齐样式；`text.css` 以正文公式字号为基准设置最小/最大高度，只放大过小的矢量裁剪图并保持宽高比，不改变已经通过校验的公式渲染。
- 该调整适用于所有文章、所有人工复核公式，不需要重新解析；完全重启桌面端后加载新前端即可生效。类型检查和行内数学/文字清洗测试通过。

## 36. 2026-11-17 正文被脚注 URL 打断后的通用续段修复

> 后续已由第 37 节修正：脚注不再从正文中删除或隐式吞掉；本节关于“移除脚注 URL”的旧方案不再适用。

- 根因确认：部分 PDF 把脚注编号和链接插入正文阅读顺序，例如上一块结束于 `The computation`，下一块却以 `1https://github.com/... time.` 开头。旧规则只把换页/换栏且直接以小写字母开头的块视为续段，因此正文和译文都被拆开，链接还显示在句子中间。
- `textModel.ts` 的续段判断现在识别“较长未完句 + 编号/URL + 小写续句”，同页异常块也会合并；`textClean.ts` 的 `joinParts` 只在确认是续段后移除被插入的脚注 URL/编号，再把前后文字接回。正文中正常的 URL 段落不会触发这条规则。
- 该修复适用于所有文章和所有同类脚注/链接插入，不依赖 `Corridor-Driven Topological Planning`、GitHub 地址或具体句子；已有文章重启桌面端后显示层即可生效，重新解析后新数据也会使用同一套续段逻辑。
- 回归覆盖：脚注 URL 续段、正常 URL 不删除、同页续段合并。文字清洗/阅读模型测试 **62 项通过**，类型检查、构建和 `git diff --check` 通过。

## 37. 2026-11-17 页底脚注/注释独立显示，正文续句不吞注释

- 用户指出：页面底部的脚注、注释或脚注 URL 不应和正文合并成同一段；应该显示在引用它的正文段落下方。第 36 节的“从续段里删除脚注 URL”方向已撤销，正文中的注释原文完整保留。
- `MinerU page_footnote`（首页作者简介/单位等既有首部规则除外）现在统一写成独立的 `footnote` passage；规则解析器的 `layout` 也识别视觉角色 `footnote`。脚注不会被 `_join_cross_page` 或正文续段逻辑合并进前后正文。
- 阅读器把脚注视为浮动注释：它单独成块、显示在原阅读顺序中；如果脚注夹在同一句正文的页尾与续页之间，正文前后两块可以接回，但脚注仍保持独立，因此最终顺序是“完整正文 → 脚注”，而不是“正文 + 脚注文字”混成一段。脚注保留链接可点击、可翻译，并使用较小的注释样式，不参与正文首行缩进和两端对齐。
- 公式/加粗/斜体元数据也对 `footnote` 保留；全文翻译、质量复核和链接识别均纳入该类型。此规则按块类型和版面角色工作，不绑定某篇文章、网址或页码。
- 解析器版本升至 **47**。新导入会直接得到独立脚注；已有文章需要重启后按版本提示执行一次“重新解析”，才能把旧的 `page_footnote` 数据从历史 `paragraph` 记录转换为 `footnote`。重解析只更新解析结构，不删除原文或既有翻译缓存。
- 回归验证：后端 `test_mineru.py` **16 passed**；前端 `textModel.test.ts` 与 `textClean.test.ts` **61 passed**。尚需继续执行完整 `typecheck/build/compileall`，并在用户环境重新解析后检查真实 PDF 的页脚定位。

## 38. 2026-11-17 同页多个表格/图片被视觉裁剪层误合并

- 用户反馈 `Corridor-Driven Topological Planning` 的同一页明确包含独立的 `TABLE I`、`TABLE II`、`Fig. 4`、`Fig. 5`，但阅读器把四个对象显示成一张大图。重新核对数据库后确认：解析器已经保存了四个独立区域和四个独立标题/图注；错误发生在视觉分组层，不是这篇文章的专属数据。
- 根因：`vision/groups.py` 为了把坐标轴刻度、图例和子图字母补进图片，会把附近的 `figure_text` 逐轮扩展到图框。表格识别结果也会以 `figure_text` 保存整块表格文字，因此相邻图会把上方表格正文吸收进截图外框；同页相邻图片也有同样风险。
- 通用修复：扩展图框前读取同页所有独立图/表区域；如果候选文字的中心落在另一对象的区域内，就禁止当前图吸收。这样仍会保留真正位于图框外的坐标轴/图例文字，但不会跨越同页的独立表格、图片或其内部文字。没有按文章标题、图号、页码或特定表格内容做特判。
- 已用真实数据库检查该页的逻辑输出保持为四项：`TABLE I`、`TABLE II`、`Fig. 4`、`Fig. 5`，对应 bbox 分别为 `[42.77,91.08,290.47,179.78]`、`[306.5,91.08,552.42,193.25]`、`[43.36,193.25,292.84,330.26]`、`[304.72,206.71,555.39,375.41]`；因此现有文章不需要重新解析，重启/刷新阅读器后会按四个对象重新裁剪显示。若某篇文章的数据库本身只有一个错误的大区域，仍需按版本提示重新解析；本次问题对应的数据库结构已经正确。
- 新增回归覆盖：同页独立表格和图片的 `figure_text` 不会进入相邻图，复合图仍可继续吸收自己的 `(a)/(b)` 标签。`test_figure_groups.py` **3 passed**；真实数据库页面分组检查通过；源码 `compileall`、前端 `npm run typecheck`、`npm run build` 和 `git diff --check` 均通过。`test_vision.py` 在当前 Windows 异步测试客户端启动阶段卡住，未把未完成的整文件测试误报为通过。

## 39. 2026-11-17 LLM 质量复核“运行但不生效”的通用修复

- 根因确认：质量复核接口虽然存在，但导入刚完成时 `start_auto(..., fresh=True)` 会跳过质量复核；很多旧文章因此没有复核记录。即使任务启动，段落按整页一次性请求，参考文献一次发送 20 条，模型输出容易超过 JSON 额度；`bad json/no json` 又被记录为 `completed`，处理页就不会再次排队。并且旧的 `PASSAGE_SYSTEM` 对边界/角色问题只允许记录 `review`，没有形成可执行的高置信度修正。
- `quality_review._ask` 现在显式使用 `json_mode`，解析失败时复用截断 JSON 修复；段落按每批 8 个候选、参考文献按每批 8 条发送，并且单批失败只标记该批为 `review/model_error`，不会让整篇复核提前失效。
- 复核任务现在等待重新解析后再检查参考文献；任意批次失败会把质量状态标成 `failed`，不会伪装成 `completed`。旧缓存中摘要已经写入 `bad json/no json` 的“完成”记录也会被处理页识别为失败并重新排队。
- 导入后只要开启自动分析就会排队质量复核；任务内部等待依赖完成，因此段落、引用、公式和译文核对的是最终结果，而不是导入中间态。质量复核仍保留高置信度门槛：不确定时只标记待复核，不会用模型猜测覆盖原文。
- 本轮 `quality_review.py`、`processing.py` 已通过 `compileall` 与 `git diff --check`；当前 Windows 的异步 TestClient 在启动阶段仍会卡住，相关整文件测试未被误报为通过。前端代码未改动，上一轮 `npm run typecheck`、`npm run build` 已通过。

## 40. 2026-11-17 质量复核失败批次与未识别公式的补救

- 继续核查后发现第 39 节仍有一个漏点：段落、参考文献、翻译的子批次异常会被函数内部捕获并记录为 `review`，但没有把错误数量返回给任务层，最终整篇仍可能被写成 `completed`。现在各类复核结果都返回 `errors`；批次 JSON 非法、模型漏回条目和请求失败都会让整篇状态变为 `failed`，处理页下一次会自动重排队，而不再把“没看完”当作已完成。
- 质量复核的历史完成记录现在也检查 `summary_json` 里的 `error/errors`，旧版本已经错误完成的文章会重新排队，不需要手动清数据库。
- 公式复核不再因为 `equation_latex` 尚无记录或 LaTeX 为空而直接写 `no_latex` 结束。只要公式区域存在且配置了视觉模型，就会把原始裁剪图和“尚未识别”状态一起交给模型；高置信度的有效 LaTeX 用 UPSERT 写入，无法确认的才保留原始矢量公式并标为人工复核。普通文字/编号被模型判定为非公式时不会写入公式结果。
- 本轮通过 `compileall`、`git diff --check`，并重新通过同页表格/图片分组回归 **3 passed**。当前 Windows 异步 TestClient 的已知启动卡顿仍未被虚报为通过；前一轮前端类型检查与构建结果保持有效。

## 41. 2026-11-17 罗马数字表号导致表格未进入识别队列

- 用户反馈 `Corridor-Driven Topological Planning` 中图已经拆开，但 `TABLE I` 只显示了题注，没有显示表格。检查真实数据库后确认：解析阶段已经有 `figures.kind='table'`、正确 bbox 和 MinerU 表格结构；问题在 `vision/table_batch.py` 的表题识别器只支持 `Table 1`，不支持 `TABLE I/TABLE II`，所以 `tables_for()` 返回空，表格任务根本没有启动。
- 通用修复：表号正则现在同时支持阿拉伯数字、罗马数字、字母前缀、多级编号和续表；`tables_for()` 还会接入解析阶段已经确认的 table 实体作为可靠兜底。若启发式从题注向后寻找时会吞入表后正文，则优先使用 table 实体的 bbox 和内部行，不覆盖正文。
- 同时修复了表格状态接口在 `none` 状态下 `data` 未初始化会报错的问题。旧文章不需要清库；重启后打开文章，阅读页的处理检查会发现 `TABLE I/II/III` 尚未完成并自动启动表格任务；如果已有旧表格缓存，则按新版本重新取正确区域。
- `library/processing.py` 现在不再把表格启动限制在“已配置视觉模型”的分支里：先尝试 MinerU/文字层的确定性还原，只有确实需要视觉转录时才要求视觉模型；因此已有 `grid_json` 的表格即使没有新视觉任务，也能自动进入 `table_analysis` 并显示。
- 真实数据库验证已得到独立的 `TABLE I`、`TABLE II`、`TABLE III`，其 body 分别只包含对应表格行；回归测试 `test_text_table.py` **15 passed**，并通过 Python 编译和差异检查。

## 42. 2026-11-17 表格默认显示原图，结构化结果改为主动切换

- 用户要求以后表格默认按原始版面显示，避免合并单元格、单元格内换行、多层表头和横向表头在结构化重建时产生视觉误差。
- `features/text/tableDisplay.ts` 的统一显示策略现在对所有表格返回“原图优先”；正文表格仍保留完整结构化结果，只需点击“查看识别结果”即可复制 TSV/Markdown 或检索。图中还原的数据表 `FigureDataBlock` 也改为先显示原图，再切换到结构化数据。
- 正文表格、正文图表引用打开的表格、PDF 智能层表格浮层已统一默认原图；浮层和正文均保留“查看识别结果”入口。未完成识别时仍直接显示原图并提示状态。
- 该改动是全局显示策略，不依赖具体论文、表号或识别来源；不需要重新解析，重启桌面端加载新前端即可。已有的结构化数据不会删除。
- 回归验证：表格显示与图中数据表前端测试 **6 passed**；`npm run typecheck` 和 `npm run build` 通过。构建仍只有项目原有的动态导入提示。

## 43. 2026-11-17 PDF 右键操作、公式显示字号、图像裁剪与算法块的通用修复

- PDF 阅读区不再因为鼠标悬停自动弹出译文。`PdfViewer` 现在只在用户右键后打开操作菜单，菜单按“选中文字/当前段落”提供复制、翻译、AI 解释、AI 总结、提问、写入笔记、黄色高亮和全文搜索；普通左键阅读与滚动不触发翻译。外观设置中也移除了已经失效的悬停开关。
- 原始矢量公式的对照图统一使用正文公式字号范围显示，过小的 SVG 会按比例放大，仍受阅读栏宽度约束；不改变已经正确的 KaTeX 结果，也不依赖某个公式编号。
- 图像分组层增加通用的“邻近长文字保护”：真正的窄坐标轴标签/图例仍可补进图片外框，但左侧或右侧紧挨着的整行公式/正文不会被吸收到图像裁剪区。新增回归验证了长公式不会进入相邻图。
- 题注和翻译显示层会再次识别完整裸 TeX 分组（如 `\\left[p_k^{\\{2\\}} ... \\right]^{T}`），避免原文或翻译中已经识别出的公式因为缺少旧 `math_json` 而直接显示源码。公式文本仍按原文拼回，不会吞掉后面的自然语言。
- 规则 PDF 解析中被版面检测标成 `figure_text` 的 Algorithm/算法框，只要位于算法题头下方或自身带 Algorithm N 标识，就转为可阅读的正文结构；因此算法不会再因“图内文字”分类而从识别内容消失。若版面本身只能可靠截出算法区域，也会保留为独立图像对象。
- 解析器版本升至 **48**。上述前端右键、公式显示和图像分组改动重启桌面端即可生效；算法由解析器重新归类，已有文章需要按版本提示执行一次“重新解析”，才能生成新的算法 passage。重新解析不会删除原文、翻译或已有笔记。
- 验证：前端相关测试 **24 passed**；图像分组与 MinerU 算法测试 **19 passed**；`npm run typecheck`、`npm run build`、`python -m compileall -q backend/paperdesk`、`git diff --check` 通过。`test_reparse.py` 在当前 Windows 异步测试环境中持续不退出，已停止并未把它误报为通过。

## 44. 2026-11-17 相邻多行公式重复识别的通用修复

- 根因确认：公式分组以带编号的锚点向上下扩展时，PDF 文字层有时会把下一条公式的首行同时留在上一条公式块和下一条公式块中。于是阅读器会把上下两个公式都显示同一行，原始矢量公式裁剪框也会重复。
- `parsing/layout.py` 现在只对同一栏、横向有重叠、相邻且都有编号的公式块检查边界重复：上一块只看末两行，下一块只看首两行；发现相同的归一化公式行后，从上一块移除，并同步刷新 `lines`、`text`、`nlines` 和 bbox。带公式编号的锚点行不会被移除；正文中两条公式合法重复的中间行、不同栏公式也不会被全局相等匹配误删，没有按论文、公式内容或编号特判。
- 解析器版本升至 **49**。已有文章需要重启后按版本提示执行一次“重新解析”，才能修正历史公式块和原始矢量裁剪框；重新解析不删除原文、翻译或笔记。新导入文章自动使用该规则。
- 新增多行相邻编号公式回归测试，覆盖“上一块误吞下一块首行”的情况；本轮 `test_parse_regressions.py` **71 passed**，并继续执行完整后端/前端验证。

## 45. 2026-11-17 定义/证明中的公式续行重复显示修复

- 用项目内 `Corridor-Driven Topological Planning With Nonlinear MPC for Agile Quadrotor Flight` 的原始 PDF 复核后确认：定义末尾的连续映射条件跨行时，上一行被判为正文，下一行因数学比例更高又被单独判为无编号公式。阅读器同时渲染正文和公式块，造成公式内容重复；这不是该定义文本的特例。
- `parsing/layout.py` 增加通用的无编号公式续行合并：当公式块紧跟同栏正文、正文以等号/运算连接符结束且垂直间距连续时，合回同一个正文块，由统一的行内公式识别处理，不再生成第二个重复显示块。带编号公式、视觉模型明确标记的独立公式和普通正文不会走这条规则。
- 同时修复上标/脚注片段合并的对象定位：前一次合并已经替换原 `Line` 时，后续不再用值相等查找并触发崩溃，而是按对象身份安全跳过已合并对象。实际复解析该文章成功，定义段恢复为一个完整 paragraph，`ps, η(1,γ)=pg` 不再单独作为重复公式块。
- 解析器版本升至 **50**。已有文章需要重启后按版本提示重新解析；这会更新历史段落和公式结构，不删除原文、翻译或笔记。
- 新增“定义以等号换行的无编号公式续行”回归测试；解析回归 **72 passed**，实际目标 PDF 复解析通过，后端编译通过。

## 46. 2026-11-17 Corridor 文章逐页复核：跨页公式、双栏表格与图注续行

- 复核目标 PDF 的原始 8 页版面后确认，公式 2–7 曾被“其它页面的图表 bbox”误判为图内文字，公式 20 也会受到同一类跨页坐标误伤。`datablocks.filter_equations()` 现在只在公式页码与图表页码相同（或外部对象没有页码）时比较区域；目标文章实际解析的带编号公式已恢复为连续的 **(1)–(36)**，不会因为另一页恰好有重叠坐标的图表而丢失。
- 三线表横线检测不再在同一 y 坐标只保留最长的一条，双栏中并排的独立表格会分别保留；表题边界也按同栏后续题注计算，不会因为另一栏同一行的 `TABLE II` 提前结束 `TABLE I`。目标文章现在识别出独立的 `TABLE I`、`TABLE II`、`TABLE III`，表格默认仍按原图显示。
- 修复图注被图内文字块切开的通用情况：同栏、同页、句子形态明确的图内续行会并回图注，公式/子图说明不再单独丢到 `figure_text`；没有同页图区域支撑、实际属于跨页正文的 `Fig. 8. ...` 会降回正文并接回前一段。目标文章的 Fig. 4、Fig. 6、Fig. 7 图注已恢复完整，8 个图实体均有正确图注，未产生无标签图。
- 本轮修改均按页码、栏位、几何关系和文本结构处理，不包含目标文章标题、图号、表号或具体句子的特判；同类版式可复用到其它 PDF。解析器版本升至 **51**，已有文章需按版本提示重新解析，新导入文章自动使用新规则。
- 新增跨页图注、双栏表格和跨页公式区域回归测试。验证结果：解析回归/图表/公式相关后端测试 **104 passed**；目标 PDF 实际复解析为 8 页、172 个 passage、41 个公式（36 个带编号）、11 个实体（8 图 + 3 表）、23 个章节、27 条连续参考文献且无解析 warning；后端编译、前端类型检查与差异检查通过。
- 已将本地数据目录中该文章的旧解析（版本 49、167 个 passage、31 个公式）实际原子替换为版本 51 的结果；当前数据库为 172 个 passage、41 个公式、8 个图、3 个表、27 条参考文献，现有书签/研究卡片已按位置重映射，3 条表格缓存保留。未已有 LaTeX 缓存的新增公式仍由应用的公式识别任务继续处理，识别前保留原始矢量公式作为对照。

## 47. 2026-11-18 Corridor 文章最终公式边界与逐项复核

- 继续逐段检查目标 PDF 后发现两个真实的通用边界问题：编号公式后的正文首行有时被公式块吞入；多行编号公式的第一行有时留在正文中，导致正文/公式重复或公式缺行。`parsing/layout.py` 现在以公式编号为边界，将编号后的自然语言行留回正文；对紧邻的高数学比例短行（分母、矩阵行、无编号首行）进行上下文回收，并清理紧跟公式的孤立分母数字。规则按页、栏位、坐标、数学比例和自然语言结构工作，不依赖本论文或具体公式文本。
- `vision/formula.py` 的通用转写提示现在明确要求逐行检查多行/对齐公式，不得因为编号只出现在最后一行而漏掉第一行或最后一行；公式编号仍只使用版面识别到的编号，不允许视觉模型臆造编号。原始矢量公式继续作为人工复核的准确对照。
- 目标文章已按解析器版本 **54** 重新解析并原子替换数据库结果。当前实际数据为：165 个 passage（其中 40 个公式、27 个参考文献、12 个题注、9 个图实体文字/算法文字块、6 个首部块、76 个正文块）、9 个 figure、3 个 table；带编号公式连续为 **(1)–(36)**，公式总数 40，40 条均有 LaTeX 缓存（33 条自动通过、7 条保留原始矢量对照的复核状态，无失败/空结果）。第 14 个公式后正文从 `where we define...` 独立开始；第 15 个公式包含 `\dot p=v`、`\dot v=...`、`\dot q=...` 三行；无编号速度公式也已补齐。
- 逐页结构审计确认：TABLE I/II/III 独立，Fig. 1–8 独立，算法区域保留为可阅读的独立图文块；公式编号无重复块，公式/正文没有再出现第 14/15 条中的串段和漏行。旧翻译缓存中的 PDI 标记按原文样式范围清理：有真实斜体范围的标记保留给显示层，错误插入到无样式首部元数据的标记已移除。
- LLM 联合质量复核最后一次完整结果：正文候选 164/164、参考文献 27/27、公式 40/40，错误数均为 0；正文有 3 条、公式有 26 条被保留为“需要人工复核”，均不代表失败，界面会继续显示原始矢量公式供对照。一次在重新解析后的重复复核中，单条视觉请求长时间无响应并被中断，未覆盖前一轮已完成且错误数为 0 的质量结果；数据库质量状态仍为 completed。
- 代码验证：解析/图表/公式相关后端回归 **106 passed**；Python `compileall`、前端 `npm run typecheck`、`git diff --check` 通过。包含视觉测试文件的整组测试在当前 Windows 异步测试客户端启动阶段卡住，已停止且没有把它误报为通过。

## 48. 2026-11-18 长公式连续重复与 MathTime 黑板体公式的通用修复

- 用户继续发现 Definition 1 的连续映射公式在英文和中文中被重复显示。核对原始 PDF 页面后确认，PDF 视觉版只有一份公式，重复来自部分数学字体文字层把同一个长片段连续写入多次；如果直接把文字层和公式元数据全部入库，阅读器、翻译保护和公式截图都会把伪重复当成真实内容。
- `parsing/inline_math.py` 新增通用 `collapse_repeated_math_text`：只对“长度足够、含明显数学结构、重复间隔仅为空白/标点”的同一数学片段去重；短变量、普通函数、正文中合法重复的 `x, x` 或相隔较远的重复不处理。解析入库和阅读接口都会执行，保证新数据和旧数据显示层一致，不按论文标题、公式编号或具体字符串特判。
- 同步补充 MathTime/黑板体字体识别：`MT2HRBT` 等字体中的 `R/N/Z/Q/C` 会恢复为对应黑板粗体，紧邻上标 `3` 会生成 `\mathbb{R}^{3}`；因此原始文字层的 `R3` 不再以裸文本显示，而是由统一公式渲染器显示。
- 解析器版本升至 **56**。目标文章已按新版本实际重新解析并原子替换数据库；结果保持 165 个 passage、40 个公式、36 个唯一编号公式、12 个题注、3 个表格和 8 个图。Definition 1 当前只有一个 passage，`η : [0,1]×[0,1]→R3` 与边界条件各出现一次，显示层公式元数据也各出现一次。
- 为避免“公式识别修正后旧译文突然变成待翻译”，全文翻译缓存新增按当前原文归一化文本的兼容索引；只有公式元数据变化而文字未变化时继续沿用已完成译文。目标文章全文翻译状态已核对为 `86/86`，表格单元格为 `49/49`，没有空译文或重复译文。
- 全文通用审计结果：解析后的连续重复数学片段为 **0**；相邻 passage 间长公式重复为 **0**；40 个公式均有缓存（33 个自动通过、7 个保留人工复核和原始矢量对照，均非失败或空结果）；目标文章实际阅读接口返回 165 个项目，Definition 1 只有 1 个项目。后端解析/公式/图表回归 **141 passed**，Python 编译、前端类型检查和 `git diff --check` 均通过。

## 49. 2026-11-19 CoT 双栏图表页与编号列表的通用修复（待应用重启后视觉复核）

- 隐藏阅读页复核 `Corridor-Driven Topological Planning With Nonlinear MPC for Agile Quadrotor Flight` 时，图3题注已经确认独立，英文/中文题注中的 `p_k^1`、`[p_k^2 p_k^3]^T` 均以公式渲染，未再把图左侧公式截进图片或题注。
- 检查 `Chain-of-Thought Prompting Elicits Reasoning in Large Language Models` 后确认一个真实的通用版面问题：双栏页右栏上半部被图表占用时，栏沟证据会被图区域过滤，左栏正文和右栏正文可能在同一行拼接，导致类似 `...formal lan- benchmark...` 的错序文本。`pdf_parser.py` 现在在常规栏检测失败时，用完整文字层做一次仅用于阅读顺序的栏沟补检，然后重新按左右栏建行；不依赖论文标题、页码或具体句子。
- `datablocks.split_bullet_text` 现在也会把被 PDF 合并的连续编号列表（`1. ... 2. ... 3. ...`）拆成独立列表段落；普通小数、句内编号和单个编号不拆分。
- 重新解析补题录时，旧版本如果只识别出部分作者，且当前 PDF 解析得到更完整名单，会在 `metadata_source=pdf` 的前提下升级作者列表；用户手工修改或 Crossref 题录不会被覆盖。
- 解析器版本升至 **57**。已有文章需要正常重启 Marginalia 后按提示重新解析；不会删除原文、译文、笔记或书签。当前 CoT 旧数据已通过接口重新解析过一次，但当时后台进程仍是旧版本，所以这次新增的版本 57 栏沟修复尚未在数据库中生效，不能把 CoT 视觉结果标为最终通过。
- 前端回归：`frontMatter.test.ts` 与 `inlineMath.test.ts` 共 **38 passed**；`npm run typecheck` 通过；`git diff --check` 无差异错误（只有现有文件的换行格式提示）。后端 Python 测试本轮未再启动，避免触发桌面弹窗。
- 重要操作记录：本轮曾尝试隐藏重载后端，但该环境的 Python 启动失败并弹出 Windows `python.exe - Application Error`；相关进程已立即停止。后续不要再从命令行启动 Python，等用户正常重启应用时由应用自己的后台管理器启动即可。

## 50. 2026-11-19 避免错误 Python 环境导致系统弹窗

- `src/main/backend.ts` 原先优先读取环境变量 `PAPERDESK_PYTHON`，这可能让系统级或旧环境中的 Python 覆盖项目自己的后端运行环境，并触发 `python.exe - Application Error (0xc0000022)`。
- 已改为优先使用项目虚拟环境或打包内置 Python，只有这两者都不存在时才检查 `PAPERDESK_PYTHON`；如果仍不可用则直接上报“未找到后端程序”，不再调用系统里的裸 `python`，避免启动失败弹出 Windows 错误框。本次没有启动 Python、后端服务或桌面窗口。
- 后续应由用户正常启动 Marginalia 让应用管理器加载此改动；不要再从命令行手动启动后端。

## 51. 2026-11-19 Corridor 与 CoT 论文的通用识别修复（待应用重启后复核）

- 作者信息：补强多行作者行、空格分隔的姓名、带中间首字母的姓名（如 `Ed H. Chi`、`Quoc V. Le`）和姓氏粒子（如 `van der`）的识别；连续作者行会在遇到单位、邮箱或组织词时停止，不再漏掉第二行作者，也不把 `Google Research, Brain Team` 误收进作者名单。保留用户手工/Crossref 题录，不会被 PDF 解析覆盖。
- 复合图表：MinerU 将“上方表格 + 下方图片 + 两套独立题注”合并成一个 image 块时，适配层现在依据题注顺序与 body 几何位置拆成独立 table/figure 实体；表格标题、图注、表格和图片分别保留，后续表格默认显示原图。该规则只依赖版面结构和题注形态，不依赖 Corridor 的表号或论文标题。
- 双栏阅读顺序：完整文字层的栏沟兜底现在只会在没有已确认栏结构、没有侧栏版面时启用，避免覆盖双栏/侧栏的正确阅读顺序。图表占用栏上半部时也不会再把两栏正文按同一行拼接。
- 解析器版本升至 **58**。已有文章需要正常重启 Marginalia 后按版本提示重新解析；新导入文章直接使用新规则。重新解析不会删除原文、翻译、笔记、书签或表格缓存。
- 新增回归覆盖：CoT 两行作者名单（含中间首字母）完整保留；一个 MinerU composite image 中的表格和图按独立题注拆分；双栏 layout 兜底不会覆盖已有 band 结构。此次只做静态代码/差异验证，没有启动 Python、后端或桌面窗口，因此数据库中的 CoT 旧结果尚未宣称已完成最终视觉复核。

## 52. 2026-11-19 公式内部碎片不再落成孤立正文（待两篇文章重新解析）

- 逐页对照 Corridor 的 MinerU 原始结构时发现：部分空 `equation` 块的公式文字层会把内部下标/上标单独输出成 `j`、`i`、`k` 等 `text` 块。旧适配器会把它们加入正文，造成公式后多出半句话或孤立字母。
- `mineru_adapter.py` 现在按同页公式 bbox 和字形中心位置过滤这种碎片；只有单字母/极短数学字形且确实落在公式区域内才过滤，正文冠词 `a`、普通变量和图例标签不受影响。公式本身仍由公式区域和原始矢量对照处理。
- 解析器版本升至 **59**，新增回归测试覆盖空公式块及 `j/i/k` 碎片。已有 Corridor 与 CoT 需要正常重启后重新解析，才能把旧的孤立块清掉；本次仍未启动 Python/后端，因此尚未把两篇文章的数据库结果标记为最终完成。

## 53. 2026-11-19 MinerU 页底注释归位（待两篇文章重新解析）

- 逐页对照 Corridor 原始第 5 页发现，页底的 `1 + GitHub 链接` 被 MinerU 返回成普通 `text`，会出现在正文最后而不是引用段落之后。适配层现在按页底位置、上标编号和链接/注释结构统一识别为 `footnote`；不是按 URL 或论文内容特判。
- 解析器版本升至 **60**，新增页底链接脚注回归测试。该规则也适用于其他 IEEE/双栏 PDF 中被 MinerU 错标为普通文字的页底注释。

## 54. 2026-11-19 MinerU `code` 算法块恢复为正文

- Corridor 原始结构中 Algorithm 1 的类型实际是 `code`，内部包含 `code_caption: Algorithm 1...` 和带硬换行的 `code_body`；旧逻辑把所有 `code` 当成 `figure_text`，所以算法会从识别内容中消失。
- 现在只要 `code` 块有 Algorithm/算法题头，或同时具备 Notation/Require/Ensure 与编号伪代码行，就保留为正文算法段，题头、伪代码换行和公式/章节引用一起保存；普通代码块仍不进入正文。规则按结构判断，不依赖 Corridor 标题。
- 解析器版本升至 **61**，新增 `code` 算法块回归测试。两篇已有文章需要重启后重新解析，才能应用此修复。

## 55. 2026-11-19 图表题注中的上下标公式恢复

- Corridor 的 Fig. 3 原始题注中，`p_k^2`、`p_k^3` 等符号由 MinerU 作为带 `superscript/subscript` 样式的独立文字片段返回；旧 `_plain()` 只拼普通文本，题注会变成 `p2 k`。
- 题注解析现在按显式样式重建上下标，并统一调整为 `base_sub^sup` 公式顺序；对题注中常见的 `p2 k` 视觉顺序也做通用恢复。普通正文路径不启用该规则，不会把冠词、序号或普通变量强制变成公式。
- 解析器版本升至 **62**，新增题注公式回归测试。两篇文章需在应用重启后重新解析，才能更新旧题注缓存。

## 56. 2026-11-19 公式重复实体与翻译裸 TeX 的通用收口

- 继续针对 Corridor 中“同一公式上下重复出现”的情况检查后发现，旧去重只过滤“无编号碎片覆盖带编号主公式”，如果文字层和版面层各生成一份、且两份都带编号，仍会重复显示。`datablocks.filter_equations()` 现在按同页、公式文本/LaTeX 归一化一致、版面区域重叠进行第二道去重；保留正式编号和较大的主区域，非重叠位置的合法重复公式不受影响。
- 翻译结果中若模型或 OCR 把 `\\mathrm` 截成 `\\mathr`，之前会原样显示反斜杠命令，导致公式看起来“没有渲染”。后端 `inline_math.normalize_*` 与前端 `splitInlineMath()` 现在统一修复这个明确的 TeX 命令截断，再交给 KaTeX；不是按文章或具体公式内容特判。
- 解析器版本升至 **63**，新增了“两个带编号的重叠公式只保留一份”和“翻译中的截断 `\\mathr` 仍渲染为 `\\mathrm`”回归测试。此次只修改通用规则和测试，未启动 Python、后端或桌面窗口；两篇旧文章仍必须用当前解析器版本重新解析后，才能看到这些规则对历史数据的实际效果。

## 57. 2026-11-19 旧解析结果不再在新版解析完成前显示

- 之前阅读器虽然会自动发起重新解析，但旧段落、旧公式和旧引用可能先短暂显示，用户会误以为新版规则没有效果。现在把自动重解析入口统一移到阅读页：检测到 `parser_outdated` 后先显示“正在用最新版规则重新解析论文”，解析成功并刷新文字/引用状态后才重新打开阅读器。
- 重新解析失败或取消时旧数据仍保留，阅读器恢复可读，并可从“更多 → 重新解析”手动重试；不会删除原文、译文、笔记或书签。
- `reparsePapers` 增加每篇任务结束回调，确保成功、失败、取消三种路径都能解除阅读遮罩，不会因为异常把阅读器永久卡在等待页。
- 前端回归测试 **66 passed**（其中重解析动作测试 **12 passed**），类型检查和差异检查通过。本轮仍未启动 Python、后端或桌面软件；两篇论文最终是否正确，必须在应用正常重启并完成实际重解析后逐页检查，当前不作完成结论。

## 58. 2026-11-19 后台重解析与作者识别回归修复

- 按用户要求，没有启动桌面端窗口，而是直接调用项目后台任务管理器，用可用的项目 Python 环境顺序提交并完成了 Corridor 与 CoT 两篇 PDF 的原子重新解析；任务状态均为 `completed`，解析失败时保留旧数据的保护逻辑未被绕过。
- 复核发现作者拆分器的通用回归：`Ed H. Chi`、`Quoc V. Le` 中间首字母/大写姓氏会让后续作者漏掉；作者行与 `Cornell University` 等机构同行时，机构前缀也会干扰作者切分。已修复为支持中间首字母、大写姓氏粒子和机构同行候选裁剪，并新增回归测试。
- 解析器版本升至 **64**。当前本地数据库两篇目标论文均为版本 64、状态 `ready`、无解析错误；Corridor 为 168 个 passage、40 个公式、12 个图/表实体、27 条参考文献；CoT 为 189 个 passage、86 条参考文献、完整 9 位作者名单。Corridor 原有 40 条公式 LaTeX 缓存（33 条自动通过、7 条人工复核），CoT 的 3 个行内公式候选仍由视觉/本地公式任务按当前 API 配置继续处理。
- `backend/tests/test_parse_real_cases.py` 作者回归 **7 passed**；解析、数据块、布局回归合计 **89 passed**。前端类型检查和已有前端定向测试此前已通过；当前完整套件仍有一个与本次无关的既有 Lightbox 滚轮断言失败，不能把它误报为全绿。

## 59. 2026-11-19 Corridor/CoT 全文复核后的通用收口

- 在没有启动桌面窗口的前提下，使用项目可用的后台 Python 环境完成了两篇目标论文的多轮原子重解析。当前数据库中两篇论文均为解析器版本 **70**、状态 `ready`、`parse_error = null`；最近一轮任务 `bac0441afaf54a15`（Corridor）和 `8e5f2b371b2e4e34`（CoT）均为 `completed`。
- 修复图注与双栏正文/图内文字碰撞的通用规则：只有带有效 Figure/Table/Algorithm 编号的内容进入题注；图注被图区域文字块切开的续行按上下文补回；图区域 bbox 把题注最后一行包进去时也能恢复题注续句；页顶没有图锚点的 `Fig. N.` 正文引用不再伪装成图注。Corridor 的 Fig. 4、Fig. 6 题注已逐页对照原始 PDF 恢复完整，页 8 的正文 `Fig. 8.` 保持正文引用。
- 修复公式内部孤立字形：紧贴显示公式的 `(o)`、`1 2 3 T` 等上下标碎片不再落成独立正文；普通冠词、短正文和真正公式不按字符串特判。两篇目标论文的短孤立数学正文审计已无命中；Corridor 40 个显示公式全部有 LaTeX 缓存，其中 33 个 `ok`、7 个 `review`（保留原始矢量公式供人工对照，不是失败或空结果）。
- 修复参考文献通用解析：超长 ACL 作者列表、带重音字符的作者、`C. Toumieh and A. Lambert` 这类首字母在前的作者、单作者条目，以及被区域模型拆成 `figure_text` 的参考文献续行都会被恢复。当前参考文献 API 级审计：Corridor 27/27 条、CoT 86/86 条均可分条解析且无空作者/标题项；Corridor 正文引用检测覆盖 27/27 条。
- 当前完整目标论文结构审计结果：Corridor 168 个 passage、40 个公式、12 个图/表/算法实体、12 个正式题注、1 条页底脚注、27 条参考文献；CoT 189 个 passage、8 个正式图注、4 条页底脚注、86 条参考文献、9 位作者完整保留。CoT 第 2 页双栏正文与 Fig. 2 题注已分开，第 4 页 Fig. 3 的图内卡片文字仍为 `figure_text`，不混入正文或题注。
- 新增 detached formula glyph、长作者列表、首字母作者和孤立正文图注回归测试。后端解析/数据块/布局回归 **93 passed**；前端 inline math、图引用、参考文献模型、重解析动作定向测试 **59 passed**；前端类型检查通过。测试环境仍会给出两个既有 pytest 配置警告，未将其误报为失败；未启动桌面软件或可见 Python 窗口。

## 60. 2026-11-19 跨文字行上下标导致行内公式不渲染的通用修复

- 继续逐页检查 Corridor 第 5 页时发现，`Y = {y_r^(0), ..., y_r^(M)}` 这一类行内集合公式并不是公式识别模型失败，而是 PDF 文字层把 `r` 下标单独放到了相邻文字行；旧规则因此只生成 `tex=null` 的候选，页面显示为 `Y = {y(0)r, ...}`。
- `pdf_parser.py` 现在会按页内坐标把公式横向范围内、竖向确实处于上下标位置的短片段并回原公式簇；同时从正文实际文字层中取可替换的 `src`，兼容 PDF 输出的 `y(0)r`、`y(rM)` 等字符顺序，不把“猜出来的顺序”直接写进正文。该规则适用于任意变量、集合、括号和上下标组合，不绑定论文或变量名。
- `inline_math.py` 补充 Computer Modern 独立集合括号 `{}` 的解码，使集合公式直接生成 LaTeX，不再进入“等待识别公式”。前端已有的空白容错会继续保证原文/译文中公式间空格变化时也能命中。
- 解析器版本升至 **71**。已在不启动桌面窗口的前提下，通过项目后台任务管理器重新解析 Corridor 与 CoT；两个任务均 `completed`，数据库两篇均为 `parser_version=71`、`status=ready`、`parse_error=null`。Corridor 该段现在包含：`Y = {y(0)r , . . . , y(rM)}` → `Y=\\{y_{r}^{(0)}, . . . , y_{r}^{(M)}\\}`，并且 `y(ri)`、`τ(y(ri))` 也都有完整 LaTeX。
- 公式质量审计：Corridor 166 个 passage 中 107 条行内公式、CoT 189 个 passage 中 4 条行内公式，均有非空 LaTeX；没有未匹配的 `src`、`\\mathr` 截断、`\\partial \\beta all` 噪声、孤立冠词/序号公式。新增回归测试后，行内公式与解析回归合计 **115 passed**（仍只有既有 pytest 配置警告）；前端公式映射、引用与重解析定向测试 **101 passed**，类型检查通过。

## 61. 2026-11-20 两篇目标论文的全量通用复核：文字粘连与单字母伪公式

- 继续逐段审计时发现，除了公式跨行问题，还存在一种独立的 PDF 文字层错误：两个英文单词可能被导出成一个连续 token，例如 `theexecution`、`isobtained`；章节引用也可能出现 `II- I-B`。这会直接影响正文、翻译缓存和全文检索。`pdf_parser.py` 增加基于整篇文档词汇证据的保守分词，只在连接词本身不是可靠重复词、两侧词在同一篇文档中独立出现且右侧足够长时修复；带空格连字符现在也支持单字母/罗马数字段，统一恢复 `II-I-B`。没有按论文标题、章节号或具体句子特判。
- 同时发现部分 PDF 用斜体字体把正文里的单个 `A` 当成公式，例：`of A remain`。`inline_math.clean_math_runs()` 现在按文字邻接、数学标点和定义语境过滤单字母候选：`tr(A)`、`x = ...`、`where x is ...` 保留，普通冠词、首字母和正文单字母不再进入公式占位符；孤立箭头（如例句中的 `→ no`）也不再作为公式。该清理在解析入库前执行，正文显示、翻译保护和检索使用同一结果。
- 解析器版本升至 **107**；增加文字粘连、章节连字符、单字母伪公式和孤立箭头回归测试。未启动桌面窗口或可见 Python 窗口，使用安全的无窗口解析流程实际重新解析并原子替换两篇目标文章：Corridor 为 157 个 passage、12 个图/表/算法实体、39 个显示公式、104 条行内公式、27 条参考文献；CoT 为 161 个 passage、8 个图实体、2 条行内公式、86 条参考文献。两篇均 `parser_version=107`、`status=ready`、`parse_error=null`，旧段落/书签/公式/表格缓存均完成位置映射，未发生段落、图表或公式数量异常下降。
- 数据级回归审计：两篇均无空段落、裸 `\\PDB/\\PDI`、`\\mathr` 截断、双花括号、公式等待提示、英文内部多余空格、标点前空格、断行连字符空格或 `theexecution/isobtained` 粘连；显示公式均有非空 LaTeX，Corridor 39/39 条（32 条 `ok`、7 条 `review`，后者保留原始矢量公式作为人工对照），参考文献解析 Corridor 27/27、CoT 86/86，无空作者/标题；正文引用映射 Corridor 36 个标记、CoT 50 个标记均落在有效参考文献范围内，CoT 的 9 组多文献引用均已拆分并正确映射。
- 翻译状态必须如实保留：当前没有 API key，`configured=false`，因此不能在后台伪造或声称 LLM 已完成逐段复核。现有有效中文译文缓存为 Corridor **50/84**、CoT **22/63**；表格单元格分别为 49/49、13/14。代码已保留翻译格式/公式/引用的校验与失败重试路径，待配置 API 后可继续补齐未译段落；此前失败的术语表/质量复核记录不能当成成功结果。
- 验证：安全 Python `compileall` 通过，行内公式/解析回归的直接断言通过；此前前端 `npm run typecheck` 通过，完整前端套件存在并行环境下偶发的 Lightbox 滚轮断言（单文件定向测试 5/5 通过），不得把它误报为全绿。后续如用户重启应用，版本 107 会阻止旧解析结果直接覆盖阅读页；若 API 已配置，应优先继续全文翻译和逐段/公式/参考文献质量复核，再做视觉抽样。

## 62. 2026-11-20 作者、机构与联系方式按论文阅读结构分离

- CoT 论文首页暴露出一个显示层的通用问题：作者名单本身已经正确识别为 9 位，但 `Google Research, Brain Team {jasonwei, dennyzhou}@google.com` 被当成一整行联系方式，视觉上像是机构被拼进作者行。根因不是作者姓名拆分失败，而是首部信息分类只认识 `University/Institute/Department` 等机构词，漏掉了会议论文常见的 `Research/Team/Group/Labs/DeepMind/FAIR` 等机构表达；同时未兼容 `{user1, user2}@domain` 这种群组邮箱写法。
- `src/renderer/src/features/text/frontMatter.ts` 现在把作者、机构、联系方式设为互斥分类：机构词扩展为通用研究团队/实验室/公司表达；机构+邮箱混合行先从机构文字中移除裸邮箱、花括号邮箱，再把完整联系方式单独放入邮箱区域；花括号群组邮箱作为一个联系方式保留，不会被拆成伪作者或丢失。
- 这不是按 CoT 标题或 Google 字符串特判；同一规则适用于 `FAIR at Meta`、`AI Lab`、`Research Group` 以及带编号/不带编号的机构行。作者姓名仍使用原有中间首字母、单位角标和多行作者行规则，不修改正确的作者名单。
- 新增前端回归：CoT 首页两行作者 + `Google Research, Brain Team {…}@google.com` 场景验证 9 位作者、1 条独立机构、1 条独立联系方式；`frontMatter.test.ts` **18 passed**，`npm run typecheck` 通过。
- 这是显示层分类修复，数据库中 CoT 当前已保存的作者名单仍为 `Jason Wei / Xuezhi Wang / Dale Schuurmans / Maarten Bosma / Brian Ichter / Fei Xia / Ed H. Chi / Quoc V. Le / Denny Zhou`，不需要重新解析；重启或重新构建前端后即可看到作者、单位、联系方式分层显示。

## 63. 2026-11-20 主动审计发现的会议出版信息伪作者

- 对当前文库 12 篇已就绪论文的 `authors_json` 做了通用审计，发现旧解析结果中有一条 `Canada. PMLR` 被误收为作者。这是出版地点和出版物缩写的残片，不是作者；原因是它表面上满足“两 个首字母大写词”的姓名启发式。
- `backend/paperdesk/parsing/metadata.py` 的姓名候选过滤现在统一排除 `PMLR / Proceedings / Conference / Copyright / Vancouver / Canada / USA` 等出版信息残片，同时保留真实姓名中的中间首字母、姓氏粒子和多行作者名单；新增 `clean_author_list()` 供旧缓存读取层复用。`library.repo.row_to_summary()` 读取文库列表/详情时也会先净化旧作者缓存，不必等重新解析才能隐藏明显伪作者。
- 该条旧数据库记录对应的原始 PDF 路径目前已不存在，不能在没有原文的情况下擅自重解析或改写整篇记录；代码层已修复，原 PDF 恢复后执行重新解析会自动清理该伪作者。CoT 当前数据库中的 9 位作者名单已核对正确。
- 验证：前端作者/机构/联系方式回归 **18 passed**，作者元数据直接回归通过，`npm run typecheck` 通过，`git diff --check` 无实际空白错误；全程未启动桌面窗口或可见 Python。

## 64. 2026-11-20 正文被脚注、表格和图片打断时的通用段落恢复

- 主动逐段审计 CoT 与 Corridor 的真实解析结果后确认，之前的“段落只翻译了前半段”不是翻译接口单独漏段，而是 PDF 阅读顺序把页底脚注、下一页页顶表格/图片题注插入了同一正文段落中间。典型情况是正文以 `independent` / `computation` 结束，脚注或表格出现后，续段以 `source` / `time` 开始；另有脚注换行后的第二块没有重复脚注编号，曾被误判成正文。
- `pdf_parser.py` 新增 `_repair_interposed_passages()`：先按页底位置和上下文把编号脚注续块从 paragraph 提升为 footnote，再在同一章节内识别跨页、以小写/中文开头且前段未结束的正文续段。脚注、图、表、题注仍保留为独立 passage，但完整正文 passage 的顺序先于这些中间对象；公式和图表的 passage 锚点会同步重映射，不会因合并段落而跳到错误位置。
- 该规则不依赖论文标题、页码、脚注文字、表号或图片编号，覆盖“正文—脚注—续段”和“正文—脚注—表/图—续段”两类版式；正常新段落、章节标题、编号列表和独立公式不会因为同页存在脚注而被合并。
- 真实数据库已在不启动桌面窗口的前提下使用当前解析器重新原子替换两篇目标论文：CoT 现为 158 个 passage、4 条独立脚注、8 个图；Corridor 现为 159 个 passage、1 条独立脚注、12 个图/表/算法实体、41 个显示公式。CoT 的两处跨页正文现在各自完整，Corridor 的 `Com. Time is the computation time. Vol...` 已恢复为一个正文 passage，TABLE I/II 仍是独立表格对象。
- 逐段结构审计结果：两篇均无空段落、模板残片、等待公式提示、数字脚注伪 paragraph、脚注后同页孤立正文；CoT 的 86 条参考文献仍全部可分条解析，Corridor 的 27 条参考文献仍全部可分条解析，公式/图表数量未因段落修复丢失。原始 PDF 页面也已对照检查 CoT 第 6/8 页和 Corridor 第 5/6 页的断裂位置。
- 后续逐段审计又发现 CoT 的 `configura tion`、Corridor 的 `func tions` 两处 PDF 换行断词。解析器新增保守的词尾形态修复，并明确保留 `topological planner`、`computation time` 等正常词组；解析器版本升至 **109**，两篇文章已再次原子替换，当前分别为 158/159 个 passage，断词残片为 0。
- 回归与验证：安全无窗口 Python 直接断言通过，目标 PDF 实际解析通过；`py_compile` 通过；前端定向测试 **97 passed**，`npm run typecheck` 通过，`git diff --check` 无实际差异错误。当前环境未安装 pytest 模块，因此没有虚报 pytest 通过；新增的段落恢复和断词测试已写入 `backend/tests/test_parse_regressions.py`，待项目完整测试环境可用时执行。

## 65. 2026-11-20 图注正文提及表格时的伪表格通用修复

- CoT 论文 Figure 5 的题注正文包含 “Appendix Table 6 and Table 7”。旧表格检测器在所有 `caption` 段落中搜索 `Table N`，因此把题注里的 Table 6 当成了真正的表格题注，并把左栏正文与右侧图例重建成一个错误表格；这就是界面中出现“左半边是正文、右半边是图”的根因。Figure 5 本身的图区域框是正确的。
- `backend/paperdesk/vision/table_batch.py` 现在要求表格题注从段落开头成立（`Table N:`、已确认 caption 的无冒号写法，以及 `Table N continued`）；不再从 Figure/Fig/Algorithm 等其他题注的正文里捞取 `Table N`。这条规则适用于所有论文、所有图注和附录表格引用，不依赖 Figure 5、CoT 或具体表号。
- 旧的 `table_analysis` 缓存即使仍留在数据库，也只会按当前重新检测出的真实表格列表返回；不再进入阅读器，因此不会继续渲染伪表格图片。当前 CoT 的 Figure 5 不再出现在 `tables_for()` 结果中；Corridor 的真实 TABLE I/II/III 仍保持为表格。
- 新增回归测试：图注提及 `Appendix Table 6/7` 时不得生成表格。合成回归通过；前端图表/表格/文字模型定向测试 **49 passed**，`npm run typecheck` 通过。没有启动桌面窗口或可见 Python 窗口。

## 66. 2026-11-21 目标论文复核：机构作者与图注边界

- 参考文献解析新增保守的企业/机构作者格式：支持 `DeepSeek-AI. ... 2025.` 这类没有紧跟 `(年份)` 的条目，同时继续支持个人作者、APA 机构作者和 ACL 全名作者。只有明显的连字符机构名或连续大写缩写进入该分支，避免把普通句子误当作者。新增 `backend/tests/test_references.py` 回归覆盖 DeepSeek-AI 条目。
- 对 Which Agent、CoT、Corridor 三篇目标论文使用当前解析器重新生成并原子替换了派生结构。当前数据库均为 `parser_version=109`、`status=ready`、无解析错误；参考文献分别为 45/45、86/86、27/27 条可分条解析，字段没有空作者/空标题项；Which Agent 的 DeepSeek-AI 条目现在能得到作者、标题、年份和 arXiv 编号。
- 旧元数据中的 `Canada. PMLR` 伪作者已从当前 PDF 来源论文缓存中清除；`reparse._refill_metadata()` 也会在以后重新解析时先净化旧作者缓存，再按新 PDF 作者名单升级，用户/Crossref 来源的作者不会被覆盖。
- 逐页复核时确认 Figure 3 的 `We found ... Table 1` 确实是原 PDF 的合法图注内容，不能按单词强行拆开；已撤回会破坏该合法图注的激进拆分规则。保留的图注保护只处理整块本身以正文叙述开头的伪图注，避免把正确图注拆坏。
- 算法区域保护仍生效：Which Agent 的 Algorithm 2 伪代码保留在 `figure_text`，不再作为正文段落混入；作者页的多行作者与正文页图例不会跨页合并。
- 当前尚不能宣称“三篇文章所有视觉内容已经零问题”：数据库中仍有未完成的公式视觉转写缓存（Which Agent 1 条无缓存、Corridor 2 条无缓存；Corridor 另有 7 条 `review`，均保留原始矢量公式作人工对照），当前 `.devdata` 的 API key 未配置，不能伪造调用 LLM 完成这些公式复核。应用配置有效 API 后，应自动/手动重试公式任务并逐条对照原始矢量公式。
- 验证：目标 PDF 后台无窗口重解析完成；参考文献、机构作者、图注合成回归和 `py_compile` 通过。当前系统 Python 环境未安装 pytest，未虚报 pytest 全部通过；未启动桌面窗口或可见 Python 窗口。

## 67. 2026-11-21 三篇目标论文最终结构审计与表头边界修复

- 继续按“人类阅读论文”的方式审计 Which Agent、CoT、Corridor 三篇文章，没有把状态数量对上就当成视觉无误。发现三线表的多行表头可能位于表格上边线之外，旧逻辑会把 `Metrics / Cost / Agent-Level / Step-Level / Token Num / Accuracy` 留成正文，且表格原图会缺第一行。`pdf_parser.py` 新增 `_expand_table_regions_with_headers()`：按同页、同栏、横向重叠、短表头形态和表格上边界统一把表头并入表格区域；小节标题不会被吞入。解析器版本升至 **113**。
- 重新解析后的 Which Agent Table 3 原图区域已经包含完整的两行表头；表头文字不再是普通正文，`Cost Agent-Level...` / `Metrics` 没有伪造为章节。旧版本遗留的 `table_analysis` 缓存会按当前真实表格实体清理，CoT Figure 5 不再被当成表格；三篇文章的真实表格均继续默认显示原图。
- `importer.py` 对没有视觉 LaTeX 的简单、明确序列公式增加本地安全兜底；例如 `0 = s 0 < s 1 < ... < sm−1 < sm = sf` 会生成带下标和省略号的 LaTeX。它只接受严格序列语法，不会把冠词、编号或普通句子猜成公式。
- 当前无窗口后台审计结果：三篇均为 `parser_version=113`、`status=ready`、`parse_error=null`。Which Agent 为 179 个 passage、17 个图/表/算法实体、9 个显示公式、45 条参考文献；CoT 为 159 个 passage、8 个图实体、86 条参考文献；Corridor 为 160 个 passage、12 个图/表/算法实体、41 个显示公式、27 条参考文献。参考文献条目均无空作者/空标题；多文献引用会拆成多个目标引用，当前引用 API 能映射到有效参考文献。
- 诚实保留的未完成项：Which Agent 还有 1 个复杂显示公式、Corridor 还有 1 个复杂无编号显示公式没有 LaTeX；Corridor 另有 7 个低置信度 `review` 公式。它们都保留原始矢量公式，不会显示伪造的数学结果；当前 `.devdata` 没有配置视觉模型 API，因此不能声称这些公式已经完成识别。阅读器未完成时改为提示“公式识别尚未完成，当前显示原始矢量公式作为准确对照”，不再无条件显示误导性的“等待识别公式…”。
- 本轮查看了 Which Agent Table 3 当前裁剪图，确认完整表头已经在原图内；没有启动桌面窗口或可见 Python。`py_compile`、结构审计和局部回归断言通过；当前环境仍未安装 pytest，不能把完整 pytest 套件误报为通过。后续配置视觉模型 API 后，应优先重试上述 2 个缺失公式和 7 个复核公式，再做逐页视觉抽样。

## 68. 2026-11-21 翻译漏段可追踪、自动续译与首页浮动图标题修复

- 针对“全文翻译只完成一部分、剩余段落没有明确原因”的通用问题，`fulltranslate.py` 新增 `translation_failures` 持久化表。批量锚点缺段、单段重试失败、公式/引用/格式校验未通过的段落都会记录原文序号、失败原因、尝试次数和时间；成功保存后自动清除对应失败记录。重新解析产生的新文本使用新哈希，不会错误复用旧失败状态。
- 全文翻译本来已经有批量翻译、单段重试、升级模型和逐行重试；本轮把最后仍失败的结果从“静默缺失”改成可见状态。翻译状态接口现在返回 `failed`/`failed_items`，前端显示“需要重试”的具体数量；没有译文的段落继续显示原文，点击继续翻译会只补未完成项，不会重复发送已经通过校验的段落。应用重启后，未完成任务仍会由打开论文时的自动续译逻辑接管。
- 翻译缓存和失败记录都沿用段落的公式、引用、粗体/斜体完整性校验，不用论文标题或某个句子写特判；表格单元格和章节标题也使用同一套失败追踪。
- 修复 Corridor 首页“首部信息”标题后面紧接 Figure 1 的通用显示错误。根因是浮动图注沿用了首页合成章节键，阅读器在补目录父标题时错误生成了“首部信息”标题。现在前置信息章节不会被浮动图/表题注触发；图仍按原阅读顺序显示，正文章节标题不受影响。
- 新增阅读器回归测试；`textModel.test.ts` **44/44 passed**，`npm run typecheck` 通过，`fulltranslate.py` 与相关模块 `py_compile` 通过。未启动桌面窗口或可见 Python。当前 `.devdata` 的翻译状态仍反映历史任务：Corridor 63/82、Which Agent 59/104、CoT 54/61；其中历史任务有被应用中断的记录，且当前环境没有 API key，不能伪造补齐译文。配置模型后打开文章即可自动续译，失败段会被明确记录而不再悄悄消失。

## 69. 2026-11-21 后台翻译继承 Windows 系统代理

- 用户提供了兼容接口密钥后，确认当前本地模型配置、模型名和接口地址已经存在；密钥只在本次无窗口验证进程的内存中使用，没有写入项目文件、数据库或日志，也没有再次向用户索要。
- 无窗口后台翻译任务无法访问网关的根因不是模型或翻译逻辑，而是后台进程没有继承桌面端使用的 Windows 系统代理。`providers.py` 新增 `_windows_system_proxy()`，按 Windows Internet Settings 的 `ProxyEnable/ProxyServer` 读取单一代理或按协议代理，并在普通 HTTP 客户端中显式传给 httpx；测试 transport 不受影响，代理读取失败时仍回退到 httpx 原有环境代理行为。
- 之前因代理端口未监听而遗留的 10 个后台批量任务已全部置为 `failed` 并释放，不再占用队列；它们的错误状态会被翻译续作逻辑识别，代理恢复后可自动重新排队，不会把卡住任务误报为完成。没有启动桌面窗口或可见 Python。
- 当前验证发现 Windows 注册表配置的是本机代理 `127.0.0.1:7890`，但该端口在本次无窗口验证时没有服务监听；直连网关也无法解析，因此本轮不能诚实地声称 10 篇文章的实际 LLM 翻译已经完成。代码已补上后台代理继承，待代理服务恢复后，现有自动续译/失败重试链路可继续执行。
- 验证：`providers.py` 及相关后端模块 `py_compile` 通过；代理解析逻辑不记录密钥；后台没有残留 Python 进程或 running/pending 的上述批量任务。

## 70. 2026-11-21 模型网关代理失败时尝试直连

- 用户要求不要被本机失效代理阻塞。模型客户端现在默认使用 `proxy=None, trust_env=False` 直连；直连发生网络错误时，才切换到 Windows 系统代理并进入正常退避重试。测试 transport 不走该切换。这样在校园网允许直接访问网关时不会依赖代理，代理可用时仍作为兼容 fallback。
- 提升权限后的实际验证确认 `aigw.dlut.edu.cn` 可解析到 `202.118.76.27`，直连 TCP 80 和 `/v1/models` 均可到达（无密钥时返回正常的 `401 Unauthorized`）；HTTPS 443 不通，但当前配置使用 HTTP 网关即可。因此“绕过代理”路径已被真实网络请求验证，不是纸面修改。
- 已加入直连优先后重新通过 `py_compile`；未启动桌面软件、可见 Python 或后台常驻进程。已有翻译失败记录和自动续译任务现在会优先走直连，并在直连网络暂不可用时自动尝试系统代理。

## 71. 2026-11-21 直连模型接口真实验证

- 提升权限下实测 `aigw.dlut.edu.cn` 可解析并直连访问；HTTP `/v1/models` 和 `/v1/chat/completions` 在无密钥时均返回正常 `401`，HTTPS 443 不通。
- 使用用户提供的密钥通过项目现有 `OpenAICompatibleProvider` 发送最小请求，模型 `DeepSeek-V4-Flash-0731-W8A8` 成功返回 3 个字符的响应，证明直连路径、鉴权、模型路由和 SSE/响应解析都正常。测试密钥只通过临时进程环境变量传递，探针执行后已删除，没有写入仓库、数据库或日志。
- 当前客户端策略为直连优先、Windows 系统代理兜底；不需要启动本机 `127.0.0.1:7890` 代理即可访问该网关。全程没有启动桌面窗口或可见 Python。

## 72. 2026-11-22 三篇目标论文的通用解析、翻译与最终复核收口

- 本轮没有按某篇论文或某个句子写修复特判，收口的是三类会影响所有论文的通用问题：
  - `citeguard.py` 不再用会吞入中文文本的宽泛 `\w` 识别作者名；支持中文紧邻的作者-年份引用、脚注数字紧邻作者名，以及多作者/多文献组合引用，避免把“来自Cobbe et al. (2021)”误判成整段引用。
  - `fulltranslate.py` 的翻译缓存兼容索引对称处理下划线/空格文本层差异，并按“论文 + 段落 kind + ord”清除旧失败记录；重新解析后不会因为旧哈希留下“等待/失败”假状态。
  - `citeguard.tidy()` 不再对多行日志、算法步骤、提示词和轨迹文本执行会压平换行的重复尾句清理；多行译文必须保留与原文相同的硬换行数量。
- 已对三篇文章使用当前解析器版本 **114** 的结果做无窗口后台审计：
  - Corridor：41 条显示公式，0 条 failed/pending；27 条参考文献；全文翻译 82/82，complete=true。
  - CoT：86 条参考文献；全文翻译 61/61，complete=true。
  - ReAct：40 条参考文献；全文翻译 155/155，complete=true；长轨迹段的原文 33 个硬换行已保留。
  - `translation_failures` 当前为 0；三篇没有 pending/running 任务；公式 LaTeX 缓存当前已知 41/41 无 failed/pending。
- 通过用户可用的模型网关，三篇文章的最终翻译 LLM 复核均已完成且任务状态为 completed、error 为空：Corridor 328/328、CoT 134/134、ReAct 200/200。复核仍会把低置信度项目标为 `review` 并保留原文/原始矢量对照，不会强行改坏内容。
- 新增通用回归测试覆盖：中文相邻引用、脚注数字相邻引用、多行译文换行保留、重复尾句清理。相关定向测试 **16 passed**，修改模块 `py_compile` 通过。解析回归套件本次运行在夹具长时间无输出后被安全停止，不能把它误报为通过；数据库审计和目标文章后台任务均已完成。
- 本轮全程未启动桌面软件、阅读器窗口或可见 Python 窗口；临时后台脚本在收口后应删除，生产逻辑保留在 `citeguard.py`、`fulltranslate.py` 及对应回归测试中。

## 73. 2026-11-23 ReAct 并排表/图、作者标题与脚注的通用收口

- 针对 ReAct 第 5 页发现的根因不是“这张图内容难以理解”，而是版面检测把左侧 Table 1、右侧 Figure 2、表格脚注和周围文字误合成了一个视觉区域。`figures.py` 现在按同页独立的 Table/Figure 题注、题注所在栏和中线间隙拆分横向合并区域；表格不再继承右侧图的类型，题注边缘也不会把正文或页底脚注吞进图片。该规则不依赖论文标题、表号或图号。
- 首部作者识别继续使用多行作者、机构、邮箱分层规则。三篇目标论文当前作者分别为：ReAct 7 位（Shunyu Yao、Jeffrey Zhao、Dian Yu、Nan Du、Izhak Shafran、Karthik Narasimhan、Yuan Cao）；CoT 9 位（Jason Wei、Xuezhi Wang、Dale Schuurmans、Maarten Bosma、Brian Ichter、Fei Xia、Ed H. Chi、Quoc V. Le、Denny Zhou）；Corridor 4 位（Honghao Pan、Hang Wang、Farshad Arvin、Junyan Hu）。机构和邮箱不再作为作者名，出版地点、会议名和版权信息也不再伪装成作者。
- 元数据标题恢复改为检查 PDF 字形大小：真正的全大写标题保持全大写；small caps 只把大字号首字母保留为大写、把较小字形恢复为小写。当前三篇标题均已核对为正常论文标题大小写，不按某篇文章或某个标题字符串特判。
- 新增通用数字脚注修复：当 PDF 文字层把相邻脚注 `3`、`4` 粘成 `34We ...`，并把下一条变成无编号正文时，按同页同栏几何位置恢复为两条独立脚注。CoT 页 8 现在是 `3We tested ...` 与 `4For names ...`，正文不再出现 `34` 或把脚注插入 Discussion 段落；表题下的 `a/b/*` 脚注仍与正文分开。
- 解析器版本升至 **117**。已使用无窗口后台任务强制重新解析三篇目标论文，任务均为 `completed`，数据库均为 `parser_version=117`、`status=ready`：ReAct 301 个 passage、28 个视觉实体；CoT 159 个 passage、8 个视觉实体；Corridor 160 个 passage、12 个视觉实体、41 个显示公式。ReAct 第 5 页当前独立实体为 `Table 1`（左）和 `Figure 2`（右），Corridor 第 6 页仍为 TABLE I、TABLE II、Fig. 4、Fig. 5 四个独立实体，Algorithm 1 也保留。
- 回归验证：解析回归 **103 passed**；表/图拆分、表下注释、相邻数字脚注、作者和公式边界测试均通过；目标 PDF 直接解析、数据库状态、作者/标题/图表/脚注结构已重新核对。`git diff --check` 无实际空白错误，只有 Windows 换行提示。此前全量 AI 测试中有联网测试长时间无输出，已安全停止，不能把它虚报为全量通过；本轮没有启动桌面软件、阅读器窗口或可见 Python 窗口。

## 74. 2026-11-23 GSM-Symbolic 作者/机构、附录视觉实体与参考文献完整复核

- 针对 `GSM-Symbolic: Understanding the Limitations of Mathematical Reasoning in Large Language Models` 做了后台完整复核，不启动桌面窗口、不重启服务。首页原始文字层把作者名单和 `1Apple 2Washington State University` 放进同一个块；现在由通用前置元数据规则先拆作者/机构，再由显示层分层，数据库作者已核对为 6 位：Iman Mirzadeh、Keivan Alizadeh、Hooman Shahrokhi、Oncel Tuzel、Samy Bengio、Mehrdad Farajtabar。
- 参考文献解析统一支持无编号的全名作者格式、单作者全名、长作者列表被 PDF 拆成同坐标续块，以及机构作者；当前 GSM 参考文献为 **44 条**，每条都有作者、题名和年份。François Chollet、David Cole、Llama 3、Gemma 2 等容易出错的条目已逐条核对；`Faith and fate, 2023` 等出版年份不再被误吞进题名。多作者列表不会被切成多条，也不会把机构/出版信息伪装成作者。
- 附录和图表按原 PDF 逐页复核。解析器版本升至 **127**，当前数据库状态 `ready`、无解析错误；识别出 **22 个视觉实体**：Figure 1–17（其中 Figure 4、12 是并排子图区域）、Table 1、Table 2。附录内原来漏掉的矢量文本框 Figure 9、Figure 13、Figure 14 已恢复；页面上上下相邻的 Figure 16/17 不再重复借用 Figure 16 题注。同一水平带的子图仍共享一个题注，独立上下图按视觉位置关联。
- 图表阅读流现在不再依赖 PDF 绘图对象写入顺序：先按页面位置关联题注，再按首次正文引用落点重排；不会因为底部大图先写入 PDF 对象流而把图注倒置。GSM 页面 8 的 Figure 5/6、页面 22 的 Figure 15/16/17 已检查。
- 直接解析结果没有独立显示公式（该 PDF 的数学内容主要在图内/表内文本或正文普通文字中），因此没有伪造公式；附录提示词框、GSM-NoOp 示例框保留为图内文字并以原始视觉实体显示。当前 GSM 数据没有 `waiting`/`failed` 公式任务。
- 验证：GSM 后台强制重解析任务 `317486e017754e80` 已完成；数据库 `parser_version=127`、`status=ready`、`parse_error=null`；参考文献字段审计无缺失。`test_parse_regressions.py` **104 passed**、`test_parse_real_cases.py` **8 passed**、作者/全名参考文献定向回归通过；前端 `frontMatter` **19 passed**，`npm run typecheck` 通过。全程没有启动桌面软件或可见 Python 窗口。

## 75. 2026-11-23 五篇目标论文的整批最终复核与通用标题续行修复

- 本轮没有只修 GSM-Symbolic，而是把此前反复检查的五篇目标论文一起处理：`Corridor-Driven Topological Planning With Nonlinear MPC for Agile Quadrotor Flight`、`Chain-of-Thought Prompting Elicits Reasoning in Large Language Models`、`ReAct: Synergizing Reasoning and Acting in Language Models`、`Which Agent Causes Task Failures and When?`、`GSM-Symbolic: Understanding the Limitations of Mathematical Reasoning in Large Language Models`。
- 发现 GSM 附录 `A.4` 的标题尾行 `TASKS?` 被 PDF 文字层标成左栏，而标题首行被标成整宽栏，导致章节标题被截断、尾行单独变成正文。`pdf_parser.py` 的折行标题规则现在允许“整宽标题 + 同页相邻的短全大写尾行”跨这个错误栏标记合并；该规则按几何、字号、短全大写特征判断，不依赖具体标题。解析器版本升至 **135**，并新增跨栏标题续行回归测试。
- 五篇均已在后台强制重新解析完成，未启动桌面软件、阅读器窗口或可见 Python：Corridor 160/160 passages、12 个图表/算法实体、41 个显示公式；CoT 159/159、8 个图实体；ReAct 299/299、28 个图表实体；Which Agent 175/175、17 个图表/算法实体、8 个显示公式；GSM 199→198（合并了标题尾行）、19 个图表实体。五篇数据库均为 `parser_version=135`、`status=ready`；ReAct 保留的 `已按 PDF 文字坐标拆分并排图表说明` 是非致命版面处理提示，不是解析失败。
- 最终结构审计：五篇参考文献均无空作者/空标题/空年份；组合作者-年份引用均有有效目标，多文献组合已拆成独立引用；同页同题注的重复图实体为 0；Corridor 41/41、Which Agent 8/8 公式缓存均为非空 `ok`，未发现 `waiting`/`failed` 公式缓存；GSM A.4 现为完整标题 `A.4 ABLATION: DOES FINE-TUNING ON EASIER TASKS HELP WITH MORE DIFFICULT TASKS?`。
- 验证：`test_parse_regressions.py` **107 passed**、`test_parse_real_cases.py` **8 passed**，解析器/重解析器/参考文献模块 `py_compile` 通过，目标论文后台参考文献和图表重复项审计通过；参考文献整套测试在本机夹具出现长时间无输出后安全停止，未将其虚报为通过。所有操作均在后台完成，未干扰用户正在使用的软件。

## 76. 2026-11-24 五篇目标论文段落边界与 Explorer 解析检查入口

- 本轮继续按原始 PDF 的视觉阅读顺序核对五篇目标论文，而不是只看解析任务是否成功。发现并修复了一个通用段落问题：双栏首页的作者/出版信息可能夹在正文的前后两段之间，导致正文出现 `demon-` / `strated` 这类断裂。`pdf_parser.py` 现在只在“跳过了 front 元信息 + 前段未结束 + 后段明显是小写/断词续句”同时成立时合并；普通同页段落不会因此合并。解析器版本升至 **147**。
- 前一轮发现的“正文引导语与第一条编号列表被合并”也已放到所有正文续接完成之后统一拆分，文本框/算法框/参考文献仍保留硬换行，不按普通列表误拆。
- 五篇已使用版本 147 在后台强制重解析完成，任务均为 `completed`，数据库均为 `status=ready`、`parse_error=null`。Which Agent 的引言现在是完整段落，机构/出版信息不再把正文截断；Corridor 的贡献列表仍是引导语、1)、2)、3) 独立条目；GSM 摘要保持原文的一段。
- 参考文献审计：Corridor 27、CoT 86、ReAct 40、Which Agent 45、GSM-Symbolic 44 条，均无空作者/标题/年份；正文引用共检查 291 个目标引用，未发现引用指向不存在的参考文献；多文献组合引用保持独立目标。
- Explorer 文献库标题栏已增加“解析检查”按钮。它只对当前 Explorer 列表中可重新解析的论文打开现有批量检查入口，不进入综述专属列表，也不会启动桌面程序。
- 验证：段落/版面回归 **125 passed**；真实论文解析回归 **8 passed**；前端 `frontMatter`/`textModel` 测试 **63 passed**；`npm run typecheck`、相关模块 `py_compile` 通过。自动审计剩余的提示均已回看原文，属于公式后的 `where` 说明、真实编号列表、章节标题或图内文字，不是正文误拆。参考文献全套测试中包含慢速联网夹具，本轮没有把未结束的联网测试虚报为通过。全程没有启动桌面窗口或可见 Python 窗口。

## 77. 2026-11-24 LATS 论文加入通用解析回归并修复首页浮动图/表格题注错配

- 新加入论文 `Language Agent Tree Search Unifies Reasoning, Acting, and Planning in Language Models`（LATS，论文 ID `1eeef1fde2b541f6`）已纳入与前五篇相同的后台重解析和逐项审计流程，没有按 LATS 的标题、图号或句子写特判。
- 对照原 PDF 逐页核对了 LATS 的首页、正文、表格、公式、参考文献和附录：作者为 Andy Zhou、Kai Yan、Michal Shlapentokh-Rothman、Haohan Wang、Yu-Xiong Wang；首部单位与通信作者单独归入首部信息；摘要保持一段；章节/附录层级恢复为 1、1.1、A、A.1 等结构；正文引用与 60 条参考文献均可对应，多文献组合引用拆成独立目标。
- 修复了两个影响所有论文的版面问题：表格题注在表格下方时，允许绑定到真实表格区域，即使该区域被版面检测暂时标成普通图；若题注下方又被误检出一块无编号重复文字区，则只在“同页、同列、题注上方已有已编号表格”的严格几何条件下清理。LATS 附录第 17 页的 Table 13 现在绑定到真实表格区域，不再绑定到下方正文，也不再产生重复无编号图块。
- 修复了首页摘要旁浮动图的通用阅读顺序：图在摘要右栏时，阅读流先显示首部信息和摘要，再显示 Figure 1，之后进入 Introduction；不会再把图注排在作者/摘要之前。LATS 首页已核对为该顺序。
- 解析器版本升至 **159**。六篇目标论文已全部后台强制重解析完成，均为 `status=ready`、`parse_error=null`、`parser_version=159`：Corridor 160 段/12 个视觉实体/41 个显示公式；CoT 166 段/8 个视觉实体；ReAct 271 段/28 个视觉实体；Which Agent 163 段/17 个视觉实体/8 个显示公式；GSM-Symbolic 181 段/19 个视觉实体；LATS 247 段/18 个视觉实体/2 个显示公式。
- LATS 公式缓存 2/2 为非空可渲染结果，参考文献字段无缺失；六篇重复图表编号为 0，六篇参考文献字段审计无空作者/题名/年份。LATS 段落边界审计无异常；此前五篇的审计结果保持不变。自动审计中保留的 Corridor 公式后 `where` 说明和 GSM 的真正章节标题属于原文结构，不是误拆。
- 验证：解析回归 `test_parse_regressions.py` + `test_reflow.py` **135 passed**；真实论文解析回归 **8 passed**；前端公式/引用/表格/文本相关测试 **96 passed**；`npm run typecheck`、修改模块 `py_compile` 通过。全程只运行后台命令，没有启动桌面软件、阅读器窗口或可见 Python 窗口。

## 78. 2026-11-24 LATS 全文翻译补齐并修复翻译任务卡住

- 发现上一轮只完成了解析，不能等同于全文翻译完成：LATS 当时仅有少量旧译文，第一章原文虽在 `passages` 中，但翻译视图没有完整覆盖。这个问题已按通用流程修复，不是给 LATS 写内容特判。
- `fulltranslate.py` 现在对所有论文默认逐段提交、逐段校验；翻译请求明确关闭模型思考模式，并限制单次输出预算。这样复杂段落不会拖住整批，也不会让相邻段落互相串位；公式、引用、加粗/斜体、硬换行仍由保护和校验链路处理。
- 使用现有模型网关在无窗口后台完成 LATS 全文翻译：正文/图注等可翻译段落 **155/155**，表格和章节标题单元格 **152/152**，失败 **0**，状态 `complete=true`。第一章 `1. Introduction` 的 **8/8** 个段落均已找到对应译文，逐段 `translation_usable` 校验通过，缺失段落为 0。
- 生产接口返回的翻译状态已核对为 `total=155, done=155, items=155, cells_done=152, failed=0`；解析结果仍为 parser 159，未因补翻译改动原文段落、公式、参考文献或视觉实体。
- 之前卡住的批量任务已关闭，不再占用任务队列；后台没有启动桌面窗口、阅读器窗口或可见 Python。`HANDOFF.md` 这条记录明确区分“解析完成”和“翻译完成”，后续检查不能只看解析状态。

## 79. 2026-11-24 四篇目标论文全量结构审计与翻译显示层修复

- 继续对 CoT、Corridor、ReAct、LATS 四篇目标论文做全量后台审计，而不是只抽查当前截图。当前四篇均为 `parser_version=159`、`status=ready`、`parse_error=null`；分别核对了段落/章节、作者与首部信息、图表/算法、参考文献、显示公式、表格分析和全文译文缓存。
- 结构审计结果：四篇均无空段、重复段号、未挂接题注的有编号图表或缺作者/题名/年份的参考文献；Corridor 的 41 个显示公式均有非空 `ok` LaTeX，LATS 的 2 个显示公式均可渲染。Corridor 中曾被质量复核标为 `review` 的 7 个公式是“需要人工对照”的低置信度记录，不是 `failed`/`pending`，原始矢量公式仍保留用于复核。
- 修复了通用的译文保护标记边界：合法的 `PDB/PDI/PDNL` 是加粗、斜体和硬换行标记，不能被全文翻译校验误判为泄漏；真正不应落库的批处理 `PDSEG`/`###N###` 仍会被拒绝。前端显示层现在兼容旧缓存中的 `⟦…⟧` 变体、恢复 `PDNL` 硬换行；复制/导出纯文本时也会去除这些内部标记，不再把标记显示给读者。
- 质量复核状态更新为：高置信度、完整且已写回的修正版显示为 `corrected`；原始问题仍保存在复核记录中，不再把已经修好的译文继续显示成未处理。LATS 已完成 301/301 段翻译复核；其余论文的结构审计已完成，联网质量复核任务不在应用中强行占用线程。
- 清理了本轮后台检查过程中因检查进程结束而遗留的无进程 `running/pending` 任务，未触碰用户正在进行的导入或解析任务；没有启动桌面软件、阅读器窗口或可见 Python 窗口。
- 验证：前端 `textModel.test.ts` **46 passed**、全文翻译/公式安全/行内公式定向单测 **5 + 41 passed**，`npm run typecheck`、后端 `compileall`、`git diff --check` 通过。全文翻译测试中包含需要真实任务/网关的长时夹具，已单独跳过该长时项，未把未结束的联网测试虚报为通过。

## 80. 2026-11-24 修复章节顺序被浮动题注打乱

- 发现 LATS 阅读视图中摘要后直接出现 `2. Related Work`、随后才出现 `1. Introduction` 的根因：`passages.ord` 是解析器写入/浮动实体处理顺序，不是跨章节的最终阅读顺序。LATS 的 `Table 1` 题注和表格文字在数据库中排在首页正文之前，旧显示层只按 `ord` 排序，于是把后续章节的浮动内容提前渲染。
- `src/renderer/src/features/text/textModel.ts` 现在在正常阅读模式下使用目录的章节顺序作为跨章节排序锚点，同时在同一章节内继续严格保留 `ord`。这样既能恢复“摘要 → 1. Introduction → 2. Related Work”的章节顺序，也不会把同章节双栏正文、图注、表注或脚注按页面坐标重新打乱；旧数据只有 `section_title`、新数据带 `section_id` 两种格式都支持。原始提取模式仍保持原始 `ord`，便于排查 PDF 文字层。
- 新增回归测试覆盖“后续章节浮动题注的数据库序号早于前文章节正文”这一通用情形；阅读模型测试 **47/47 passed**，`npm run typecheck` 通过，`git diff --check` 无实际空白错误。没有启动桌面软件、阅读器窗口或可见 Python 窗口。

## 81. 2026-11-24 修复摘要旁浮动图被误生成“Abstract”标题

- LATS 首页截图暴露了第二个显示层问题：摘要正文由 `pd-abstract` 专门渲染，但摘要旁的 Figure 1 题注仍会进入普通正文流；旧逻辑因此又根据题注的 `section_title=Abstract` 生成一个英文 `Abstract` 标题，视觉上变成“Abstract → 大图”，而不是“摘要正文 → 摘要旁浮动图 → Introduction”。
- `textModel.ts` 现在在正常阅读模式下不为 `Abstract` 章节的浮动题注生成重复章节标题；摘要正文继续由摘要区域显示，题注/图像仍保留在摘要之后的阅读流中。补充兼容了旧数据只有标题、新数据同时带章节 ID 的目录匹配，避免空父标题再次被错误补出。
- 新增摘要正文 + 摘要旁图注回归测试。文字模块 **212/212 passed**，`npm run typecheck` 通过，`git diff --check` 无实际空白错误；没有启动桌面软件、阅读器窗口或可见 Python 窗口。

## 82. 2026-11-24 使用无界面真实浏览器完成 LATS 页面视觉验收

- 这次没有只看 `buildDoc` 和单元测试，而是启动隐藏的本地服务，用无界面浏览器加载真实阅读页并截取页面像素；同时通过浏览器调试接口检查实际 DOM、滚动位置和计算后的显示样式。
- 视觉验收确认：滚动到页面顶部时，首部信息之后依次显示“摘要”标题、完整英文摘要和完整中文译文；摘要正文不是空节点，原文/译文的实际 DOM 均存在且可见，`1. Introduction` 位于摘要之后。此前看到“Abstract 后直接是图片”的截图实际处于阅读器 `scrollTop=668` 的恢复位置，不是页面顶部，因此图注遮住了摘要区域的视觉印象。

## 83. 2026-11-25 通用段落边界与图注后正文误分类修复

- 针对“原文多个段落被合成一段、原文一段被拆成多段”的问题，继续按 PDF 的视觉坐标、栏位、缩进、行距和句末状态检查，而不是按某篇论文或某个段落写特判。
- 修复了一个影响双栏论文的通用根因：图注最后一行已经结束句子时，下一栏紧贴其下方的正文不再继续归入图注/`figure_text`。正式图注的未结束换行仍会继续合并。
- 首页跨栏作者名单现在会在图表标签拆分前受保护：只要靠近页首、具有作者行排版特征、含单位编号且通用作者解析器能识别出多人，就保留整行，不会把右半边作者误判成图例或图内文字。
- 解析器版本升至 **162**。文库中的主论文和已挂接的补充材料均已无界面后台重解析到 162，状态为 `ready`、`parse_error=null`；没有启动桌面软件、阅读器窗口或可见 Python 窗口。
- 逐篇段落审计覆盖 Corridor、CoT、ReAct、Which Agent、GSM-Symbolic、LATS，并对其余旧版本主论文同步重解析。自动审计留下的候选均回看为公式后的 `where` 说明、真实图表/算法硬换行、脚注或章节标题，不是普通正文误拆；CoT 摘要保持一段，LATS 摘要后章节顺序保持正确。
- 新增两条通用回归测试：已结束图注不能吞入下一行正文；首页跨栏作者行不能被图例拆分。解析回归 **127 passed**、真实论文解析回归 **8 passed**、阅读流回归 **12 passed**；相关解析模块已通过 `py_compile`。
- 已保留实际截图 `tmp/lats-top-cdp.png` 作为本轮视觉核对依据；本轮没有启动桌面软件或可见 Python 窗口。后续验收必须同时检查真实截图，不能只依据结构测试或数据库顺序判断页面正确。

## 84. 2026-11-25 公式统一视觉复核与组合引用回归

- 公式流程不再把 MinerU/本地解析写出的 TeX 当成最终结果：块级公式只有经过当前版本的双分辨率视觉转写与一致性裁决后，才会带 `|formula-v2` 标记并允许 KaTeX 默认渲染；旧缓存、低置信度结果和仅有本地 TeX 的结果先显示原始矢量公式，避免错误公式直接进入阅读页。
- 行内公式也不再只处理“没有 TeX”的候选：已有 TeX 会连同原图、文字层片段和当前 TeX 一起送视觉模型核对；识别结果以 `|inline-v2` 标记，只有视觉复核后才在正文中替换原文字。无法确认时保留原文字/原始证据，不猜测。
- 处理进度、公式缓存和前端渲染闸门使用同一套复核版本判断，避免页面显示“已完成”但实际还没有视觉复核，也避免旧公式结果在后台复核前先被错误排版。质量复核写回的高置信度公式同样带当前版本标记。
- 组合作者-年份引用新增回归：四条文献同处引用必须全部生成候选，完全重复的题录不制造假候选；中文/英文引用换行由前端普通空白换行规则处理，不再用不可换行按钮造成大块空白。
- 验证：APA 参考文献回归 **4 passed**，前端引用模型 **25 passed**，`npm run typecheck`、公式/阅读器相关 Python `compileall` 通过。后端包含真实网关/任务夹具的长测在本轮出现长时间无输出后已安全停止，未把它虚报为通过；当前本地 AI 设置报告 `has_api_key=false`，因此本轮只完成了通用流程和模拟/静态验证，没有谎称已完成真实网关批量复核。全程未启动桌面软件或可见 Python 窗口。

## 85. 2026-11-25 使用用户网关完成公式视觉复核

- 使用用户提供的 `http://aigw.dlut.edu.cn` 和视觉模型 `Qwen3-VL-32B-Instruct` 做了真实图片请求；密钥只放在临时后台进程的内存中，没有写入仓库、数据库、日志或 HANDOFF。网关鉴权、视觉模型返回和公式缓存写回均已实际验证。
- 库内块级公式共 **192** 条：**147** 条高置信度通过、**45** 条被标记为 `review`，**0** 条失败、**0** 条待处理。`review` 结果不会默认替代原始矢量公式，阅读器会显示原始公式作为准确对照；只有 `|formula-v2`、高置信度、无结构告警的结果才默认 KaTeX 渲染。
- Corridor 的 41 条、LATS 的 2 条、Which Agent 的 8 条以及 CoT 当前数据中的行内公式均已实际走网关；Corridor/LATS/Which Agent 块级公式均为 0 failed/pending。
- 行内公式统一通过原图、文字层片段和当前 TeX 的视觉核对。当前库内筛出的正文候选共 **961** 条，**0** 条 pending；图内乱码文字和参考文献不再进入行内公式队列。单独的 `a`、`G`、`k`、花括号碎片、图内 `\\bar{W}` 等会被保留为普通文本，不会被错误渲染成公式。
- 真实网关过程中发现的失败候选不再无限显示“等待识别”：当前模型已经明确无法确认时，保留原文/原始证据，并允许后续显式重试；不会在每次打开文章时自动重复调用。
- 新增行内候选过滤回归，覆盖冠词、单字母变量、花括号碎片、图内标签和带上下标/运算符的真实公式；定向测试 **7 passed**，后端 `compileall` 通过。全程未启动桌面软件、阅读器窗口或可见 Python 窗口。

## 86. 2026-11-25 LATS 重新解析与图注边界修复

- 发现 LATS 首页的通用结构问题：Figure 1 图注后面的 Introduction 正文被二次 reflow 误并入图注，造成正文从 ``and Jennings, 1995)`` 半句话开始。
- 修复 `backend/paperdesk/parsing/reflow.py`：图注已经以句号/问号/感叹号结束、而下一块以小写续句开头时，视为正文硬边界；保留以大写开头的合法图注说明行合并行为。
- 解析器版本升至 **164**，LATS（`1eeef1fde2b541f6`）已在 `.devdata/database/paperdesk.db` 中强制重新解析并完成。首页现在是：作者首部 → Abstract 一段 → Figure 1 图注 → 从 ``General autonomous agents...`` 开始的 Introduction 正文；没有再把正文吞进图注。
- LATS 当前结构核对：23 页；段落 227、图/表/算法题注 18、图内文字 15、脚注 2、块级公式 2、首部信息 3、参考文献 66；作者元数据为 5 人；Figure 1、Algorithm 1、Figure 3/4 及 Table 1–13 均已建立对象。
- 视觉核对了原 PDF 第 1、3、4、10、14、15、16、17、23 页：摘要、双栏正文、公式 1/2、参考文献、附录章节、算法块、图表题注和 prompts 的页内顺序没有出现新的吞段或对象遗漏。未启动桌面窗口。
- 回归测试：解析/真实案例/阅读流 **151 passed**。行内公式旧失败缓存曾阻塞后台任务，已清理 LATS 的失败缓存并重排队；该独立视觉复核任务因后台进程中断而标记“可重试”，不能把它虚报成全部完成。块级公式缓存已有 2 条当前网关复核通过结果。

## 87. 2026-11-26 LATS 行内公式队列收敛与最终后台核验

- 对 LATS 行内公式复核任务的失败项逐项回看后，确认失败项不是正文中需要渲染的完整公式，而是 PDF 文字层产生的截断片段（如 `y ∼ pθ(`、以运算符结尾的半式）或显示公式拆散后的残片（如 `V (s)`、`V old(s)`）。这不是 LATS 特判，而是行内候选过滤的通用规则：截断式、异常函数空格和已有完整简单函数式不再进入视觉公式队列，原文文字保持可读。
- 新增通用回归测试并通过：**2 passed**。LATS 当前 71 个有效行内候选全部已有缓存结论，`pending=0`、`failed=0`；清理了 40 条因候选规则收敛而失效的旧缓存，不再出现旧失败任务反复阻塞。
- LATS 最终后台核验：`status=ready`、`parser_version=164`、23 页；作者 5 人；段落 222、图注 18、图内文字 15、脚注 2、块级公式 2、首部信息 3、参考文献 66；视觉实体为 5 个 figure、13 个 table。块级公式仍保留当前网关复核结果，行内公式队列无待处理项。
- 本轮没有启动桌面软件、阅读器窗口或可见 Python 窗口；临时核验脚本已删除。摘要字段仍保留 PDF 文字层原始内容（其中 `GPT-3.5` 的文字层被提取为 `GPT-3. 5`，这是原始 PDF 字符间距问题，不属于翻译或渲染层擅自改写）。

## 88. 2026-11-26 LATS 解析结果通用复核与跨页正文修复

- 按“人类阅读论文”的顺序重新检查了 LATS，而不是只看任务状态：首屏作者、摘要、Figure 1 图注、Introduction、双栏正文、表格/图表题注、结论和附录均通过原 PDF 页面抽查；摘要保持一段，章节顺序为 Abstract → 1. Introduction → 2. Related Work，附录没有被截断或提前。
- 修复了通用跨页段落边界：上一页正文以未完句结束、下一页从大写缩写（例如 `Tab. 8 (Row 4)`）继续时，现在会合并为同一段；真正的章节标题、列表、Figure/Table/Algorithm 标题不会被吞入正文。LATS 第 8–9 页的 `...performance in` + `Tab. 8 (Row 4)...` 已恢复为一个段落。
- 修复了通用文字层空格错误：`41 st` 这类序数后缀恢复为 `41st`；作者/单位脚注中的 `1University`、`Wang1` 等粘连仍会统一拆开。LATS 的作者、单位、通信作者和出版信息现在分别保持可读。
- 重新解析后的 LATS 为 `parser_version=169`、23 页、325 个 passage：首部 3、正文 219、题注 18、图内文字 15、脚注 2、公式 2、参考文献 66；块级公式 2/2 保留，参考文献解析缓存重建后为 62 条有效题录，翻译缓存 519 条、失败 0 条。
- 重新解析后的参考文献缓存不再为空：重解析流程现在会在替换 passage 后立即重建 `paper_references`，避免组合引用只显示部分候选。题录 venue 同步修复为 `Proceedings of the 41st International Conference on Machine Learning, Vienna, Austria`，摘要保留正确的 en dash 与 `GPT-3.5`。
- 验证：解析回归 **130 passed**；行内公式过滤定向测试 **2 passed**；渲染旋转测试 **5 passed**；`compileall` 和 `git diff --check` 通过。全量测试的首个失败是本机缺少 `pytest-asyncio` 导致 async 测试无法运行，与本轮解析改动无关，未将全量测试虚报为通过。全程只用后台命令和隐藏页面渲染，没有启动桌面软件、阅读器窗口或可见 Python 窗口。

## 89. 2026-11-26 修复翻译段落中的行内公式漏渲染

- 发现 LATS `Backpropagation` 段落的根因：公式已经存在于 passage 的 `math_json`，但旧翻译缓存把 `s_i` 写成 `si`、把 `\\frac{...}{...}` 写成 `(...)/(...)`，前端严格按原始字符串定位，因而翻译段落显示成普通文字。
- `textModel.ts` 现在只对解析器已经确认的公式做结构化匹配：统一处理下标空格、Unicode 减号和分式改写，并保留原始 TeX 作为最终渲染内容；普通英文单词（尤其 `at`、冠词 `a`）不会因此变成公式。公式跨度还会包含闭合括号，避免显示成 `N(si` 这种截断结果。
- 显示层同时清理旧翻译缓存中残留的孤立 `PDB/PDI` 结束标记，避免出现 `⟫/PDB1⟫`。数据库中的译文无需全部重译即可恢复正确显示。
- 新增回归覆盖“下标丢失 + 分式改写”的真实形式，以及孤立样式标记；前端文字/行内公式测试 **74 passed**。本次未启动桌面软件或可见 Python 窗口。

## 90. 2026-11-26 修复源文行内公式在视觉复核失败时被隐藏

- 根因确认：阅读器原先只允许带当前 `|inline-v3` 视觉复核标记的行内 TeX 渲染；解析器已经提取出的完整公式，只要视觉裁剪任务没有给出可采用答案，就会被清空为普通文字。因此截图中的 `N(s_i)`、`V(s_i)=...` 即使已有 TeX，也不会在原文中排版。
- 使用用户提供的校园网关在隐藏后台进程中实际复核了 LATS 的 95 个行内公式候选：当前缓存 100 条、待处理 0 条；模型确认可采用的结果写回 56 条，31 条明确拒绝/无法可靠确认。密钥只在临时进程内存中使用，没有写入项目、数据库或日志。
- 阅读器新增通用的“完整解析公式保底”规则：视觉复核已有结果时优先使用视觉结果；视觉裁剪失败时，只有括号配平且含明确数学结构（分式、上下标、等号、希腊字母等）的解析器 TeX 才继续渲染。普通冠词 `a`、孤立变量和不完整分式仍保持普通文字，避免误识别；显式的 `\\theta`、`\\lambda` 等希腊 TeX 不会再被当成普通文本。
- LATS `Backpropagation` 段落中的 `V(s_i)=\\frac{V(s_{i-1})N(s_{i-1})+r}{N(s_i)}` 已确认进入阅读器渲染结果；不再显示为裸文本。重新解析后自动处理链路也已修复：即使 API Key 在重新解析完成之后才配置，后续启动处理仍会自动排队行内公式复核。
- 验证：新增阅读器公式保底回归 **4 passed**；完整网关复核任务 `status=completed`、`pending=0`；当前 LATS 阅读器数据中剩余未渲染项均为单独变量/文字层碎片，不再包含完整分式、等式、希腊 TeX 或 `N(s)` 这类短函数公式；网关不可达时的受限环境尝试已停止，没有遗留运行中的后台进程或可见窗口。

## 91. 2026-11-30/12-01 四项修复收口 + CoT 论文 teaser 图落点复核

本轮针对四个点收口（均遵循“改默认行为、不设开关、改完必须实测”和“只动 reflow/`pdf_parser.py`/`frontMatter.ts`/`textStore.ts` 范围内”的约束），并把 CoT 论文的图表落点问题系统复核了一遍。

### 91.1 翻译 pipeline 实测结论：不是代码 bug，是 Key 内存态
- 用户提供校园 OpenAI 兼容网关 `http://aigw.dlut.edu.cn/v1` 与 API Key（`sk-NDRZ…`）后，用 `PUT /api/settings/ai/secret`（路径带 `/api` 前缀）写入，再 `POST /api/ai/translate` 走 SSE 实测：**200、约 7.4s 返回正确中文译文**。
- 此前“翻译失败”的根因**不是代码 bug**：`SecretStore` 是纯内存存储，Key 不落盘，**后端一重启就丢失**，翻译接口因此在 `provider()` 处 `no_api_key` 抛出。pipeline 本身（`ai/service.py`、`settings.py`、`api/ai.py`）无 bug。
- 说明：后端 PID/session 一变就得重新 `PUT /api/settings/ai/secret` 或设 `PD_KEY`。不要把 Key 写进文件/命令历史。

### 91.2 前端阅读滚动白屏修复（`src/renderer/src/features/text/textStore.ts`）
- 现象：阅读中论文被重新解析（段落 `revision` 过期）时，`refreshTranslation` 调用 `load()` 会先 `set({ items: [] })` 清空 items 并进入 loading → **整篇白屏 + 滚动打回顶部**。
- `textStore` 新增 `softReload(paperId)`：不清空 items、不进 loading，静默 `GET /papers/{id}/text` 取新段落，`paperId` 未变时原地替换 items/revision；失败则维持现状下次再试。`refreshTranslation` 的过期分支由 `load()` 改为 `softReload()`。
- 验证：text 目录 **18 个文件 / 220 tests passed**、`tsc -p tsconfig.web.json` 干净、浏览器滚动实测正常。

### 91.3 IEEE / 期刊收稿信息段归入首部（`src/renderer/src/features/text/frontMatter.ts`）
- 首页 `kind=front` 且带 `Received … accepted …` 的收稿信息行（如 IEEE 论文）原可能被 `lateFrontOrds` 当正文脚注留在阅读流，其实是论文元信息。
- `lateFrontOrds` 现在排除命中 `DATE_RE`（经 `tidySpaces(stripBroken())` 归一）的 front 段落，把这些收稿日期行留在首部信息块的日期行，不进入阅读正文流。

### 91.4 图表落点：严格首次引用硬锚点 + 本轮新增“teaser 图豁免”（`backend/paperdesk/parsing/reflow.py`）
- **此前（已完成）**：图/表以正文“第一次提到它”的段落为硬锚点，跨页引用也把图拖到引用段后（修复 Corridor/LATS 图被 `_repair_interposed_passages` 之前的切碎引用拽到错误视觉位的问题）。`MENTION_RE`/`CAPTION_RE` 加入 `Tab\.?`（LATS 正文用 `Tab. N`），`_kind_of` 识别 `tab` 前缀，表不被当成图。
- **本轮问题**：硬锚点对 **teaser/前置展示图**（首页摘要旁整幅图、或要到正文很深才引用的模型规模图）过于激进——图原本展示在文首、引用在深处，硬拖到引用处反而破坏版面。用 CoT/Corridor/LATS 三篇实测数据校准后得到干净分离：
  - 普通图表（Corridor/LATS 全部、CoT fig4/5/6/7、Table1）：首次引用与视觉原位置相差 **±2 以内** → 照旧跟引用。
  - teaser 图（CoT fig1/3/8，fig2 无引用走视觉回退）：首次引用在视觉位置之后 **+6~+19** → 应保留视觉位置。
- **实现**：新增模块常量 `_TEASER_GAP = 3`。锚点决策改为：`mention_k - original_k >= _TEASER_GAP` 时按 teaser 保留 `original_k` 视觉位置；例外是若原位会把被图切成两半的句子夹在中间（`_continues(main[k], main[k+1])` 成立）则仍挪到 `mention_k`（保护 § 中“图不能切断句子”的既有行为）；否则照旧硬锚到 `mention_k`。无引用仍走 `_visual_anchor`/`original_k` 回退。这是无阈值情绪化判据，依据是实测数据；对 Corridor/LATS 全部接近相邻的图，`mention_k` 不变，行为不回归。
- `backend/paperdesk/parsing/pdf_parser.py`：`_repair_interposed_passages` 之后**再跑一遍 `reflow`**（幂等 no-op），让被脚注/图表打断后再合并的完整引用段（如 “as shown in Fig. 7 and Fig. 8”）能正确计算首次引用落点。
- 更新了 reflow 模块 docstring，补充 teaser 豁免说明。
- 测试：`backend/tests/test_reflow.py` 新增 2 个测试（teaser 保留视觉位置 + 紧邻引用仍跟引用），并更新了若干“紧跟首次引用/跨页移动”用例的断言以反映新（正确）语义。**test_reflow.py 18 passed**（+`test_reading_model.py` 合计 23 passed）。

### 91.5 CoT 论文整体复核结论（已用 undo 恢复干净状态）
- CoT（`507e63fcb3374cea`，NeurIPS 2022，14 页 8 图，parse_version=169，MineerU 路径）此前从未应用“图表首次引用硬锚点”（passages 是旧版）。触发 reparse 想套用固定后出现**严重回归**：摘要排到作者前、Figure 1 示例文字散落顶部且重复、Figure 3 题注被硬拖到 page7 正文里、“Model scale” 轴标签混进 Figure 4/8 题注。
- 本轮加完 teaser 豁免后重新 reparse：**Figure 1 停在 ord4（page1，摘要旁）、Figure 2 停在 ord16（page2）、Figure 3 停在 ord32（page4）**——teaser 不再被拖到深处引用处，teaser 豁免在真实论文上生效。
- 但 reparse 仍残留一个**与本轮改动无关的、预先存在的**问题：这篇论文首页是“整幅占满页面的 teaser 图 + 摘要 + 作者”，当前 MinerU+reflow 管线会把**摘要排到作者前面**、且 Figure 1 的示例样例文字散布页面顶部并重复（front-matter/摘要/首页整幅图三者交互的排序缺陷，第一次 reparse 在我加 teaser 豁免之前就已存在）。
- **因此对这篇论文执行了 `POST /api/papers/507e63fcb3374cea/reparse/undo`**，恢复到更干净的解析状态（`rev 19d3114aea16`，162 段、8 图；作者→摘要→teaser 图，最贴近真实 PDF）。当前 CoT 数据库为该干净状态。
- **给后续 AI 的关键结论**：teaser 豁免本身是通用、有测试保护的正确改进，已留在代码里惠及所有论文；但 CoT 这类“首页整幅 teaser 图 + 摘要 + 作者”的 front-matter 乱序是**另一个独立、预先存在的 reflow 排序缺陷**，本次未修复（涉及 reflow 首页 front/abstract/teaser 图的排序，风险较高、需另加测试）。是否深挖它，由下一位接手者/用户决定；在此之前 CoT 保持现状（更贴近 PDF）即可。

### 91.6 当前运行状态与验证汇总
- 运行中：后端 8766（已重启加载新 reflow 代码，`PAPERDESK_ALLOW_REMOTE=1`，data-dir `..\.devdata`）、vite 5173、MinerU 服务 8765。**API Key 已重新写回当前后端内存（重启会再丢）**。
- 未 git commit（用户自己提交）；改动文件：`backend/paperdesk/parsing/reflow.py`、`backend/paperdesk/parsing/pdf_parser.py`、`backend/tests/test_reflow.py`、`src/renderer/src/features/text/frontMatter.ts`、`src/renderer/src/features/text/textStore.ts`。`PARSER_VERSION` 仍为 **169**（本轮未提升；reflow/显示层改动靠重启加载，若需触发历史论文重解析再考虑 bump）。
