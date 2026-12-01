"""PDF 全文解析：以文字片段为原子重组版面（行→栏→段落），识别页眉页脚、图表区域、公式、章节与元数据，
保留页码与坐标。

这是尽力而为的启发式解析（不依赖 OCR）。对没有文字层的扫描版 PDF 会明确返回
`has_text_layer=False`，而不是伪造内容。
"""
from __future__ import annotations

import collections
import re
import threading
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf

from . import datablocks, inline_math, layout, layout_hints, reflow
from .figures import (Region, detect_regions, merge_visual_fragments, regions_from_text_clusters,
                       split_regions_by_caption_columns, text_panel_boxes)
from .layout import LIGATURES, Block, Line, clean_text, is_cjk  # noqa: F401  (LIGATURES 供外部引用)
from .metadata import PdfMetadata, extract_metadata, guess_authors, restore_small_caps_title

is_caption = layout.is_caption

# 解析器版本：解析结果的结构或归类规则有实质改进时加 1。导入/重新解析时记入 papers.parser_version，
# 库里版本低于这个值的论文会提示“有新版解析，可重新解析”。
#   1 = 最初版本（段落按版面重组、图区域按图片/矢量块检测）
#   2 = 图内数据归类（datablocks）、图内表格还原、扫描页 OCR、更准的图区域外框与公式分组
#   3 = 记录原文加粗的文字片段（文字视图还原加粗）、还原行内公式（文字视图渲染）
#   4 = 图多的页面也能分栏（回退到全文档的栏沟）、通栏大图的版面区向页边扩展（图例和坐标刻度归入图内文字）
#   5 = 行内的求和（带上下限）还原成公式、行内求和号不再被切成单独一行；行首片段的结尾空格不再丢（“chooseM”“then-step”）
#  14 = 三线表（图注 + 几条通栏横线，没有竖线和边框）认成表格区域，格子里的长文字不再当正文段落、不再被逐段翻译
# 15 = 参考文献折行续条并回上一条（编号/悬挂缩进）、文末说明不再算参考文献、页眉带宽放宽、无空格长串按字符间隙补空格、文字绕排图的图注抽出、
#      IEEE 罗马编号表题（TABLE I + 标题）、带编号的长小节标题与“3.3.1 Memory”、跨页摘要接回、小号脚注另起一段、算法框里的粗体词不当小节标题
# 16 = CMEX 字体里的根号（控制字符码）保留成 √ 并和被开方式排在同一行，行内公式还原成 \sqrt{…}（以前整个根号丢了，ṡ=√b(s) 变成 ṡ=b(s)）
# 17 = 行内堆叠分式（小字号分子 + 分数线 + 分母）并成一个片段、还原成 \frac{…}{…}（以前分子被并进上面的公式块，正文只剩 “= 2”）
# 18 = 中文论文的摘要章节叫“摘要”（以前一律叫 Abstract）
# 19 = 跨期刊真实论文测试（IEEE/Elsevier/Springer/APS/PLOS/Nature/NeurIPS 版式）里发现并修掉的：
#      两栏页面首页有通栏摘要或侧栏时栏沟找不到、大号字形把相邻几行（甚至两栏）串成一行造成词序混乱和粘连、
#      行尾连字符把 task-specific 这类复合词连成 taskspecific（改按全文用词决定）、带空格开头的上下标片段基线错误（W^K_i 变成 KW K_i）、
#      行内公式的上下标只偏 1 磅时判成正文、求和号缺下限时给出错式子、小字号堆叠分式、PRL 标题字号只比正文大 19%、
#      标题下居中的单位/日期行与摘要并成一段、摘要的加粗小标题、合作组论文的作者（et al.、∗ 标记）、带重音的人名（J¨urgen）、
#      参考文献之后的附录（Checklist、A Title）、没有 References 标题时按内容找参考文献、没有悬挂缩进的作者-年份条目、参考文献间夹着的图标签
# 20 = Frontiers/PLOS 的窄侧栏、并排作者、折成两行的标题、附录里的 B.1 编号和全大写标题、表头格子不当章节、上标 fb⁻¹ 与 √s、
#      标题和正文一样大的论文（Nature Materials）、页眉里重复的论文标题不当页眉、报告编号/括号不算作者、页眉页脚横线不当表线
# 21 = 参考文献条数（图里的词、附录的标题行不再算条目；折到下一页/下一栏的续行并回上一条；Frontiers 两栏里被“伦理声明、基金”隔断的参考文献接着算；
#      作者-年份体 DOI 折行后的新条目）、Frontiers 新版式（侧栏归入题录、没有 Abstract 字样的摘要）、PLOS ONE 只大 1 磅的标题（按标题字体识别）、
#      附录里“A.2 标题”带数学符号的小标题
# 22 = 每页视觉划分接入（有划分的页按它重建）、紧挨着的编号公式各自成块（(33)(34) 不再并成一个、丢掉前一个编号）、
#      伪代码框每步一块、跨页的段落并成一段、c_a^{(j)} 这类压在下标上的上标并回正文行、s⃛ 三点重音、右栏公式把左栏几行串成一行、
#      标题折行/全宽、PMLR/ACL/Springer/BMC/Copernicus/F1000/JOSS/MDPI 等版式的标题、作者、侧栏、摘要
# 23 = 用户下载的各出版社论文（Nature/Cell/Elsevier/ACM/Oxford/Springer/IEEE）里发现的：GlosaMath 正文字体被当数学字体、作者名带单位编号/上标字母、
#      ACM 的 CCS CONCEPTS/Reference Format 小节、分几段的摘要、整页宽页脚线把表格区域拉到页脚、Cell 图里的面板标签被当章节、HTML 实体、
#      标题字体排的数字开头标题、定理/证明标签不当章节、侧栏较矮时的行交错
# 25 = 第二轮多版式测试：表头（Method/Unit/Top-5）不再当章节、摘要首行粗体/斜体被误判为标题、被图隔开的摘要仍属摘要、折行标题的末词并回、
#      中文“一、/（一）”编号章节与跨页续句、没有摘要的文档不把整页当首部信息、首页脚注/会议页脚归首部信息、
#      扫描页的竖排页边戳记丢弃与标题字号、上下两行被小字号片段串成一行时按基线拆开
# 26 = revtex 的 “I. INTRODUCTION” 不被当面板标签、PLOS 的 CRediT 角色不当小节、两位作者后面直接接单位、会议页脚/首页脚注/DOI 行归首部信息、
#      行内的大号积分号换到旁边正文的基线（不再串行）、CMEX 的积分号写成 ∫
# 27 = F1000Research 版式：参考文献后的超链接标签（Publisher Full Text …）不进正文、Vancouver 体（“Capobianco M, Pizzuto EA:”）的参考文献条目、
#      文末说明夹在参考文献中间时接回参考文献、审稿意见里每位审稿人重复的问题不当章节
# 28 = 目录里去掉没有任何段落的自动“正文”章节（点不到内容）
# 29 = 本地版面模型（DocLayout-YOLO）补表格/图/显示公式的框：规则认不出的表格不再混进正文、没编号的显示公式整块当公式
# 30 = 行内公式：正文不是 CM 字体（Times 等）的页面上，公式里 CMR / CMBX 排的括号、等号、max、粗体向量也算数学片段，
#      一条公式不再在括号处被切成几半（x_l = f(y_{l-1}) 以前左边的 x 掉在外面）；整条认不全时记成候选并保留小簇兜底（parts）
# 33 = 复合图最后一个面板标签（“F Fig. 2”）不再粘到图注开头。
# 35 = 填充文本框（prompt、算法、定义等）保留 PDF 的硬换行，并合并被 PDF 拆开的相邻文字对象。
# 36 = 首页作者跨栏行合并、文字层表格区域检测、图表题不被图框吞掉、行首 run-in 小标题留在正文段落内。
# 37 = 多行表题续行不再被当成表体；同页表格和后续图形按区域类型匹配题注，避免重复表格/错挂图题。
# 38 = 公式分情况/上下标行更稳定地归并；提示词 JSON 结构符号不再误判为公式；
#      填充文本框恢复完整硬换行；双栏参考文献首行拆栏后再排序；多字符作者重音按坐标合成。
# 39 = 兼容 MinerU 当前 middle_json 的 inline_equation 类型；行内单字母补公式时
#      排除正文冠词 a，避免“a tuple / a mistake”等普通文字被渲染成公式。
# 40 = 保留算法块、规范翻译中的公式保护与表格/图注结构。
# 41 = 恢复 MinerU 双栏阅读顺序，拆开误并入图注的正文，补回漏标为 text 的独立公式，
#      并把版面侧栏从正文续段中隔离。
# 42 = 显式 Abstract 标题下的 Keywords/CPD 等期刊元信息回到首部信息，
#      无标题引言不再继续挂在摘要章节下。
# 43 = 裸 TeX 行内公式的通用提取与翻译保护（旧解析结果也由阅读器动态补齐）。
# 44 = 图内坐标刻度、图例和普通标签不再建成公式实体，避免无意义的视觉识别失败。
# 45 = 编号机构行不要求第一家机构名含 University/Institute；例如“1Google Research …
#      2Massachusetts Institute of Technology … 3Google DeepMind …”统一归入首部单位。
# 46 = 被 PDF/MinerU 合并到正文中的项目符号按列表项拆开，后续翻译和排版不再把
#      “• 下一项”接在上一段末尾；旧缓存由阅读器显示层兼容拆分。
# 47 = 页面脚注/页底注释独立保留为 footnote，不再被正文续段逻辑吞掉或删除其中的网址；
#      阅读器仍可把脚注前后的同一句正文接回，并将脚注显示在引用正文之后。
# 48 = 算法框被版面检测标为 figure_text 时仍进入正文识别流；算法题头和伪代码块
#      不再因为“图内文字”分类而从文章内容中消失。
# 49 = 相邻带编号的多行公式只在块边界去重，避免上一条公式吞入下一条公式的重复行；
#      同步修正公式文本、行列表和裁剪框，且不删除正文中合法重复的中间行。
# 50 = 定义/证明中的无编号公式续行回到同一正文段；脚本合并按对象身份更新，
#      避免同一页存在多个上标时解析崩溃或把一句公式显示两遍。
# 51 = 数学字体文字层连续复制同一长公式时，正文/译文统一折叠重复片段，
#      防止同一条公式被阅读器和翻译保护链路重复显示。
# 52 = 识别 MathTime/黑板体字体中的 R^3 等集合/空间记号，避免把上标
#      留在正文中或漏掉数学公式的一部分。
# 58 = 双栏页带图时只在未识别出栏结构时启用全文栏沟兜底；作者行支持
#      多行/中间首字母；MinerU 将“表格+图+各自题注”误合成一个 image
#      block 时按题注几何拆成独立表格和图，避免表格消失或题注串接。
# 59 = 过滤落在空公式框内部、却被文字层单独拆出的下标/上标字母，避免在
#      公式后生成孤立的 j/i/k 等正文碎片；只按同页公式 bbox 与字形位置判断。
# 60 = 将页底的上标编号+链接/注释文本从普通正文中恢复为 footnote，保证它
#      显示在引用正文之后，不与下一段或图表合并。
# 61 = MinerU 的 ``code`` 算法块（Algorithm/Notation/编号伪代码）保留为正文
#      算法段，维护题头、伪代码硬换行和其中的公式/章节引用；普通 code 仍按图内文字处理。
# 62 = 图表题注中的显式上下标文字按公式语义重建（如 p_k^2），不再显示为
#      p2 k 等裸文本；普通正文仍不因单个上标/下标字形被公式化。
# 63 = 同页重叠且内容相同的公式实体统一去重（即使两份都带编号），并修复
#      翻译/OCR 把 \\mathrm 截成 \\mathr 后导致的裸 TeX 显示。
# 64 = 作者行支持中间首字母和大写姓氏（如 Quoc V. Le），并在作者与机构
#      同行时去掉机构前缀；机构网格不再混入作者名单。
# 65 = 只有带 Figure/Table/Algorithm 编号的块才作为题注；图内卡片/图例文字不再
#      变成正文题注；页底的编号网址/注释从相邻正文块中拆出并保留为 footnote。
# 66 = 图表重排后再做一次固定点合并：当图表本来已经处于正确阅读顺序时，
#      也不能漏掉被图表/双栏切开的同一正文段落。
# 67 = 软连字符消歧支持复合词前缀（chain- + of-thought），避免合并断行后
#      把合法连字符误删成 chainof-thought。
# 90 = 正文与数学字体 span 相邻时保留通用词边界，避免 ``into`` 与
#      ``s_f`` 等行内公式粘成一个普通单词。
# 91 = 堆叠分式按正文行高限制分母搜索范围，避免把分式下方下一行
#      的集合/正文片段误并入分母。
# 108 = 页底脚注、表格/图片题注夹在跨页正文中间时，恢复完整正文段落；
#       无重复编号的脚注续行仍保留为独立 footnote。
# 109 = 修复 PDF 换行丢失连字符后留下的明显英文断词空格（如 configura tion），
#       但不合并正常的多词短语。
# 110 = 图/表/提示框相邻时不把包含表格的多个区域扩成一个大图区域，
#       避免大图外的正文续句被误标为 figure_text。
# 111 = 图表上方的短标签规则跳过编号小节标题；图注文字块中若在完整句后
#       接小写正文续行，则把正文从题注中分离出来。
# 112 = 图表边缘附近的编号小节标题不再被标成图内文字；figure_text 不再
#       参与章节标题识别，避免表格列名生成伪章节。
# 113 = 三线表的表头文字若排在上边线外，按表格几何与文本特征并入表格区域，
#       避免表头（尤其是多行表头）漏出正文或被表格原图裁掉。
# 114 = 正文、翻译和引用的通用缓存兼容修复（见 fulltranslate/citeguard）。
# 115 = 文字表格先按题注同栏过滤；左右各自有题注的横向表/图自动拆分；
#       混合作者+机构+邮箱首部归入作者元数据；从字形大小恢复 small caps 标题。
# 116 = 表题后的 a/b/* 脚注与同一行正文分离；脚注续行保留在表注下方，
#       不再吞正文或丢失脚注首行。
# 117 = 相邻数字脚注被 PDF 文字层粘成一个块时按几何位置拆开，恢复每条
#       脚注自己的编号，避免出现“34We …”并吞掉下一条脚注编号。
# 118 = 同页脚注换行续块按脚注标记、栏位和垂直相邻关系合并；图内文字层
#       段落按面积重叠归入 figure_text；移除阅读器的合成“首句加粗”选项。
# 119 = MinerU 解析路径也执行图内文字归类，避免图片/提示框中的 PDF 文字
#       在正文中重复出现。
# 120 = 空的 MinerU 公式框保留给后续视觉识别，不再被“空文本是非公式”过滤。
# 121 = MinerU 适配器保留没有文字层内容的公式框，交给后续视觉识别。
# 122 = 图内文字合成长段时，即使句末像正文，也按图框面积重叠归类，避免
#       附录图片内部文字在正文中重复。
# 123 = 作者/机构混合首部保留原始编号证据，并修复参考文献页的无编号全名条目。
# 124 = 带 Figure/Table 题注的矢量文本框也作为视觉实体保留（例如附录中的提示词框），
#       不因没有位图/绘图对象而漏掉整块图。
# 125 = 放宽正式题注与矢量文本框的通用邻接距离，并按页面视觉位置稳定排序图表。
# 126 = 防止上下相邻图重复借用同一题注；同一水平带的子图仍共享一个题注。
# 127 = 图表阅读流按页面视觉位置排序，避免上下图题注按 PDF 对象流倒置。
# 128 = 同一基线被 PDF 横向拆成左右两块的单个显示公式合并；保留右侧编号，
#       避免正文中出现“公式左半 + 公式右半”的重复公式。
# 130 = 修复附录/IEEE 标题的编号后粘连空格（``B.1HOTPOTQA``、``I.INTRODUCTION``）、
#       恢复 small-caps 中被粘成一个 token 的标题词（``ACTTRAJECTORY``）。
# 131 = 保护数字后新增的标题词边界，避免小节标题修复时再次吞掉空格。
# 132 = 显式数字小节即使版面标记漏失也进入目录；同时修复小节标题里的
#       ``Conclu sion`` / ``State ment`` 断词。
# 133 = 断词修复重复运行到稳定状态，连续出现多个文本层断词时不漏掉后一个。
# 134 = 不把 ``GPT-3`` 这类带内部数字/连字符的真实 token 与下一词粘连；
#       允许全大写标题的末行（如 ``TASKS?``）并回上方标题。
# 136 = 视觉上有明显段间距、且以粗体 run-in 小标题起始的新段不再和上一段合并；
#       同页图表优先按原始版面位置放置，不因正文第一次引用过早插入后续段落。
# 137 = 并排图/表坐标修复属于成功的内部版面整理，不再作为 parse_error
#       展示给用户；ready 论文不因该提示被误标为有解析错误。
# 142 = 双栏同页正文按左栏自上而下、再右栏自上而下重排；同一横排的
#       图/表按视觉行和 x 坐标排序，修复 PDF 对象流造成的段落/图表倒序。
# 143 = 带右栏图表的单栏绕排页面先按视觉区域拆开混在同一基线上的
#       图例/刻度和正文，避免图内文字进入正文段落。
# 144 = 列表引导语（“as follows:”等）后紧接的首个编号项也独立成段，
#       避免引导段和第一条贡献/步骤被合并。
# 145 = 保留 PDF 原始文本块作为一个段落，不再按字数/句号人为拆分；
#       同时收紧“短行句末”规则，避免分号/冒号续句被误拆。
# 146 = 正文续接修复完成后再次拆分被重新合并的编号列表，避免引导语
#       与第一条贡献/步骤被合回同一段。
# 147 = 首页/页底首部元信息夹在双栏正文中间时，允许明确的断词/小写续句
#       跨越这些 front 块合并，避免机构、出版信息把正文拆成两段。
# 148 = MinerU 丢掉带层级标题的父级编号时，用同页 PDF 原始文字层恢复完整
#       编号（例如 3.1/4.1、A.1），目录和正文锚点保持与原文一致。
# 149 = 同步恢复层级深度，保证 3.1/A.1 等小节在目录中使用正确缩进和跳转层级。
# 150 = 同一页同一坐标被 PDF/版面层重复返回的文字块只保留一份，并同步
#       图表、公式锚点，避免正文出现完全相同的重复段落。
# 151 = 列表拆分不再把 ``Appendix E.1. We ...`` 这类小节编号后缀
#       当成新的编号列表项，避免正文被复制成一段假列表。
# 152 = 公式内部被 PDF 文字层另吐出的纯数学 figure_text 碎片按重叠
#       关系移除，避免公式编号/上下标在公式外再次显示。
# 153 = 将公式碎片清理真正接入 PDF 主解析流程；此前只有测试直接调用
#       清理函数，实际文章解析仍会保留这些碎片。
# 154 = 同样清理被误标为 paragraph 的公式编号/上下标碎片，避免它们在
#       正文续接阶段被拼成“2 where ...”等伪段落。
# 155 = 首页正文与作者单位/出版脚注粘在同一文字块时，先拆回正文和首部
#       信息；同时由同页原始文字层恢复词内断开的章节标题。
# 157 = 跨页“Fig. 8.”这类视觉引用续句保持同一段，避免页首编号被拆成新正文段落。
# 158 = 表格题注位于表格下方时允许绑定到未被标成 table 的真实表格区域，
#       并清理同一题注下方被误检出的重复文字区。
# 159 = 首页摘要旁的浮动图先于首部信息进入阅读流时，放到摘要之后、正文
#       第一节之前，保持人类阅读顺序。
# 160 = 段落边界按视觉缩进和同栏连续性收敛：普通换行不再因“句号+大写”
# 161 = 识别混合单栏/双栏页面的局部栏沟，并按紧凑出版间距恢复真实段落边界
#       被误拆；图表同基线文字先按视觉栏拆开，避免图例/刻度污染正文，且
#       正式图注及其续行保留为图注块。
# 162 = 图注结束后不再吞入同栏正文；首页跨栏作者行不再被图表标签拆成图内文字
PARSER_VERSION = 169
COVER_RE = re.compile(r"引用本文\s*[:：]|您可能感兴趣的其他文章|在线阅读\s*View online")


NUM_HEADING_RE = re.compile(r"^(?P<num>\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+(?=[A-Z一-鿿])")
ROMAN_HEADING_RE = re.compile(r"^(?P<num>[IVX]{1,5})\.\s+[A-Z]")
LETTER_HEADING_RE = re.compile(r"^(?P<num>[A-Z])\.\s+[A-Z]")
APPX_NUM_HEADING_RE = re.compile(r"^(?P<num>[A-Z](?:\.\d{1,2})+)\.?\s+(?=[A-Z])")  # 附录里的“B.1 Training”“D.10 VTAB breakdown”
KNOWN_SECTIONS = {
    "abstract", "summary", "introduction", "background", "related work", "related works", "preliminaries",
    "preliminary", "method", "methods", "methodology", "approach", "model", "framework",
    "experiments", "experiment", "experimental setup", "evaluation", "results", "results and discussion",
    "discussion", "analysis", "ablation study", "conclusion", "conclusions", "limitations",
    "future work", "acknowledgments", "acknowledgements", "references", "bibliography",
    "appendix", "supplementary material", "materials and methods", "data", "datasets",
    "online methods", "code availability", "data availability", "author contributions", "competing interests",
    "additional information", "reporting summary", "reporting summary",
    "摘要", "引言", "绪论", "相关工作", "方法", "实验", "结果", "讨论", "结论", "参考文献", "附录", "致谢",
}
REFERENCES_RE = re.compile(r"^(?:\d+\.?\s*)?(references|bibliography|literature cited|参\s*考\s*文\s*献)\s*$", re.I)
APPENDIX_RE = re.compile(r"appendix|supplement|附录|methods|online methods", re.I)
# 附录标题常常只是字母编号（“A. MassiveText”“B. Model Card”）：参考文献之后遇到这样的标题，参考文献就结束了
APPENDIX_HEAD_RE = re.compile(r"^\s*[A-Z](?:\.\d+)*\.?\s+(?:[A-Z][a-z]|[A-Z]{3,})")  # “A. Title”“A Title”（NeurIPS 版式）“A.1 Title”，也认全大写的标题（ICLR 版式：“A LOCALISATION”）
SENTENCE_END = tuple(".?!:;。？！：；")
# 参考文献之后的文末说明（致谢、作者贡献、利益声明、出版者声明、作者简介）：它们不是参考文献，遇到就结束参考文献
BACK_MATTER_RE = re.compile(
    r"^\s*(acknowledg(?:e)?ments?|author contributions?|competing interests?|conflicts? of interests?|additional information|funding|data availability|"
    r"code availability|declarations?|ethics (?:approval|declarations?)|publisher.?s note|reprints and permissions|supplementary information|about the authors?|"
    r"(?:[\w-]+\s+){0,3}checklist|致谢|利益冲突|作者贡献)\b", re.I)
BIO_RE = re.compile(r"^\s*[A-Z][\w.\- ]{2,40}\s+(?:is|was)\s+(?:currently\s+|now\s+)?(?:a|an|the)\s+[\w .,&\-]{0,80}(?:professor|student|candidate|scientist|researcher|engineer|director|lecturer|fellow)", re.I)


def _strong_heading(b: "Block", text: str) -> bool:
    """参考文献之后紧跟的、整行加粗的短标题（“Attention Visualizations”“Checklist”）：参考文献条目不会整条加粗，遇到就说明参考文献结束了。"""
    t = text.strip()
    return bool(
        b.bold >= 0.85 and b.nlines == 1 and 3 <= len(t) <= 70 and t[:1].isupper() and not t.endswith((".", ",", ";"))
        and not re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", t) and not REF_NUM_START.match(t)
    )


def _appendix_head(title: str) -> bool:
    """“A. MassiveText”这样的附录标题；参考文献折行出来的半条（“Y. Bengio. Maxout networks. In ICML, 2013.”）也以“字母. 大写”开头，但带年份和更多句号。"""
    return bool(APPENDIX_HEAD_RE.match(title)) and title.count(". ") <= 1 and not re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", title)
CJK_RE = re.compile(r"[一-鿿]")
REF_NUM_START = re.compile(r"^\s*(?:\[\d+\]|\d+[.)]|\(\d+\))")


@dataclass
class ParsedSection:
    ord: int
    level: int
    title: str
    page: int
    source: str = "detected"


@dataclass
class ParsedPassage:
    ord: int
    page: int
    kind: str  # paragraph | aside | footnote | caption | reference | formula | figure_text | table
    text: str
    bbox: tuple[float, float, float, float]
    section_ord: int | None = None
    source: str = "text"  # text（PDF 文字层）| ocr（扫描页的本地 OCR，可能有识别错误）
    bold: list[str] = field(default_factory=list)  # 原文里加粗的文字片段（按出现顺序），文字视图据此还原加粗
    math: list[dict] = field(default_factory=list)  # 行内公式 [{src, tex}]：src 是正文里这段公式的文字，tex 是还原出的 LaTeX
    italic: list[str] = field(default_factory=list)  # 原文里斜体的文字片段，同 bold


@dataclass
class ParsedFigure:
    page: int
    bbox: tuple[float, float, float, float]
    kind: str  # figure | table
    label: str | None
    caption_ord: int | None
    inner_ord: int | None = None
    grid: dict | None = None  # MinerU 给出的表格结构（合并单元格已展开）：{columns, rows, notes}；没有就由后续步骤重建


@dataclass
class ParsedEquation:
    page: int
    bbox: tuple[float, float, float, float]
    number: str | None
    text: str
    passage_ord: int
    latex: str | None = None  # 解析器直接给出的 LaTeX（MinerU）；入库时写进 equation_latex 缓存


@dataclass
class ParsedDoc:
    page_count: int
    pages: list[tuple[float, float]]
    sections: list[ParsedSection]
    passages: list[ParsedPassage]
    metadata: PdfMetadata
    language: str | None
    has_text_layer: bool
    outline_source: str = "detected"
    warnings: list[str] = field(default_factory=list)
    figures: list[ParsedFigure] = field(default_factory=list)
    equations: list[ParsedEquation] = field(default_factory=list)
    needs_ocr: list[int] = field(default_factory=list)  # 还没有文字层、需要 OCR 的扫描页（1 起）
    ocr_pages: list[int] = field(default_factory=list)  # 文字来自 OCR 的页


class PdfError(Exception):
    """PDF 无法打开或无法解析（损坏、加密等），message 可直接展示给用户。"""


# ---------------------------------------------------------------- 工具
@dataclass
class _Page:
    no: int
    native_w: float
    native_h: float
    rot: pymupdf.Matrix
    disp_w: float
    disp_h: float
    spans: list
    lines: list[Line] = field(default_factory=list)
    regions: list[Region] = field(default_factory=list)
    side_caps: list[Block] = field(default_factory=list)  # 文字绕排的图旁边的图注（从正文行里抽出来的）
    text_panels: list[tuple[float, float, float, float]] = field(default_factory=list)  # 填充文本框，框内保留硬换行
    hinted: bool = False  # 这一页按视觉划分重建（行已按阅读顺序排好）


def _to_display(rot: pymupdf.Matrix, bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    r = pymupdf.Rect(bbox) * rot
    r.normalize()
    return (r.x0, r.y0, r.x1, r.y1)


def _panel_for_block(block: Block, panels: list[tuple[float, float, float, float]]) -> int | None:
    """返回充分包住 block 的文本框序号；不满足时返回 None。"""
    area = max(1.0, block.width * max(1.0, block.y1 - block.y0))
    for i, (x0, y0, x1, y1) in enumerate(panels):
        overlap = max(0.0, min(block.x1, x1) - max(block.x0, x0)) * max(0.0, min(block.y1, y1) - max(block.y0, y0))
        if overlap >= 0.60 * area:
            return i
    return None


def _merge_text_panel_blocks(blocks: list[Block], panels: list[tuple[float, float, float, float]]) -> None:
    """把同一文本框里因 PDF 内部对象分裂的相邻行合成一个结构化文字块。

    有些 PDF 把文本框的第一行和后续行写成不同的文字对象，普通段落分段器
    会因此产生多个 passage。按同一填充框、同一栏、同一字号和行距合并，既
    恢复原有行序，又不会把框外的正文或框内独立段落串起来。
    """
    if not panels or not blocks:
        return
    for block in blocks:
        panel = _panel_for_block(block, panels) if block.kind != "formula" else None
        if panel is not None and block.nlines >= 1:
            block.preserve_lines = True
            block.text = layout.with_line_breaks(block)

    merged: list[Block] = []
    for block in blocks:
        if not merged:
            merged.append(block)
            continue
        prev = merged[-1]
        pi = _panel_for_block(prev, panels) if prev.kind != "formula" else None
        bi = _panel_for_block(block, panels) if block.kind != "formula" else None
        gap = block.y0 - prev.y1
        # 文本框里的短行常被栏沟规则标成 L、F、R 不同的列类；这里列类
        # 只是普通正文的阅读排序辅助，不应阻止同一填充框恢复成一个结构化块。
        same_style = abs(prev.size - block.size) < 0.75
        same_row_start = abs(prev.x0 - block.x0) <= max(12.0, 1.5 * prev.size)
        if (
            pi is not None and pi == bi and prev.kind == block.kind == "paragraph"
            and same_style and same_row_start and -0.5 * prev.size <= gap <= 2.4 * max(prev.size, block.size)
        ):
            prev.lines = list(prev.lines or []) + list(block.lines or [])
            prev.nlines = len(prev.lines)
            prev.x0, prev.y0 = min(prev.x0, block.x0), min(prev.y0, block.y0)
            prev.x1, prev.y1 = max(prev.x1, block.x1), max(prev.y1, block.y1)
            prev.text = layout.with_line_breaks(prev)
            continue
        merged.append(block)
    blocks[:] = merged


def _leading_bold_label(line: Line) -> str | None:
    """取一行开头的多词粗体标签（例如 ``Evaluation Setup``）。

    有些出版社把 run-in 小标题排成“粗体标签 + 正文”，但标签末尾不写句号，
    解析器因此无法仅靠标点判断它是新段落。这里仅返回至少两个词的短标签，
    后续还会同时检查段间垂直间距和上一行是否结束，避免把普通加粗词拆开。
    """
    spans = sorted((s for s in line.spans if s.text.strip()), key=lambda s: s.x0)
    prefix: list[str] = []
    for span in spans:
        if span.bold < 0.75:
            break
        prefix.append(span.text.strip())
    if not prefix:
        return None
    label = " ".join(prefix).strip(" .:：")
    words = re.findall(r"[A-Za-z][A-Za-z0-9’'&-]*|[一-鿿]+", label)
    if len(words) < 2 or len(label) > 80:
        return None
    # 这里要的是“小节/段落标签”，不是整行的粗体句子；标签后面必须还有
    # 非粗体正文，并且标签的词首看起来像标题词。
    if len(prefix) >= len(spans):
        return None
    if not all(word[:1].isupper() or word.isupper() for word in words):
        return None
    return label


def _split_visual_run_in_paragraphs(blocks: list[Block], body: float) -> None:
    """按原始版面间距拆开被 PDF 文字层合成的两个 run-in 段落。

    文字层有时会把空一行后的粗体小标题接在上一段的最后一行，尤其是
    ``Models. ...`` 后面紧接 ``Evaluation Setup Overall ...`` 的版式。普通
    行距不应触发拆分；只有“上一行句末 + 明显段间距 + 新行多词粗体标签”
    三个证据同时成立时才拆，适用于不同论文而不依赖具体标题内容。
    """
    if not blocks:
        return
    out: list[Block] = []
    min_gap = max(2.5, 0.45 * body)
    for block in blocks:
        lines = list(block.lines or [])
        if block.kind != "paragraph" or block.preserve_lines or len(lines) < 2:
            out.append(block)
            continue
        split_at: int | None = None
        for idx in range(1, len(lines)):
            previous, current = lines[idx - 1], lines[idx]
            gap = current.y0 - previous.y1
            if gap < min_gap:
                continue
            if not re.search(r"[.!?。！？；;:：)]\s*$", previous.text.rstrip()):
                continue
            if abs(current.x0 - block.x0) > max(2.0, 0.45 * body):
                continue
            if _leading_bold_label(current) is None:
                continue
            split_at = idx
            break
        if split_at is None:
            out.append(block)
            continue
        left = layout._make_block(lines[:split_at], block.page, body)
        right = layout._make_block(lines[split_at:], block.page, body)
        for part in (left, right):
            part.heading_hint = block.heading_hint
            part.ref_page = block.ref_page
            part.role = block.role
            part.preserve_lines = block.preserve_lines
        out.extend((left, right))
    blocks[:] = out


def _merge_author_header_lines(pg: _Page) -> None:
    """把首页作者行被栏沟拆开的左右片段恢复成一行。

    双栏检测对正文很重要，但首页作者名单经常横跨栏沟：PDF 会把同一条作者
    行写成一个左栏 Line 和一个右栏 Line。若不先合并，右半行会在正文阅读流
    里出现，作者/单位也会重复。这里只在页面上半部、同一基线、组合后明显像
    作者名单时处理，不按具体作者姓名做特判。
    """
    # 作者/单位块属于文档首部。正文页上的图例、表头和右栏小标题也经常由
    # 多个首字母大写的短词组成，不能因为“看起来像人名”就跨栏合并；否则会
    # 把图例和正文标题拼成一段。作者首部只应出现在第一页，页面后的作者
    # 信息即使视觉上类似，也应按普通版面继续处理。
    if pg.no != 1 or not pg.lines:
        return
    abstract_y = min(
        (l.y0 for l in pg.lines if re.match(r"(?i)^\s*(?:abstract|摘\s*要)\b", l.text.strip())),
        default=0.44 * pg.native_h,
    )
    limit = min(abstract_y + 2.0, 0.46 * pg.native_h)
    candidates = [
        l for l in pg.lines
        if not l.in_figure and l.y0 < limit and l.cls in ("L", "R", "S", "W") and _looks_like_names(l.text)
    ]
    if len(candidates) < 2:
        return
    used: set[int] = set()
    replacements: dict[int, Line] = {}
    for left in candidates:
        if id(left) in used:
            continue
        # 不依赖固定栏宽；同一基线的候选行按横坐标合并，再检查组合结果。
        group = sorted(
            [other for other in candidates if id(other) not in used and abs(other.baseline - left.baseline) <= 2.2],
            key=lambda l: l.x0,
        )
        if len(group) < 2 or not any(g.cls in ("L", "R") for g in group):
            continue
        adjacent = all(b.x0 - a.x1 <= max(40.0, 3.0 * max(a.size, b.size)) for a, b in zip(group, group[1:]))
        combined = " ".join(g.text for g in group)
        if not adjacent or not _looks_like_names(combined):
            continue
        merged = layout._line_from([s for g in group for s in g.spans])
        merged.cls = "F"
        merged.role = "authors"
        merged.in_figure = False
        merged.region = -1
        # 用对象身份找锚点；Line 是可变 dataclass，不能依赖相等比较，
        # 否则同坐标/同文字的重复行可能把合并结果插到错误的位置。
        anchor = next(g for g in pg.lines if any(g is member for member in group))
        replacements[id(anchor)] = merged
        used.update(id(g) for g in group)
    if not replacements:
        return
    out: list[Line] = []
    for line in pg.lines:
        if id(line) in used:
            if id(line) in replacements:
                out.append(replacements[id(line)])
            continue
        out.append(line)
    pg.lines = out


def bold_runs(b: Block, attr: str = "bold") -> list[str]:
    """块里原文加粗（attr="italic" 时为斜体）的文字片段，按出现顺序。相邻的加粗文字合成一段（含换行续接），数学符号不算。"""
    runs: list[str] = []
    cur = ""

    def flush() -> None:
        nonlocal cur
        t = clean_text(cur).strip()
        if len(t) >= 2 and any(ch.isalnum() for ch in t):
            runs.append(t)
        cur = ""

    for ln in b.lines or []:
        for s in sorted(ln.spans, key=lambda x: x.x0):
            t = s.text.strip()
            if not t:
                continue
            if getattr(s, attr) and not s.math:
                if cur.endswith("-") and t[:1].islower():
                    cur = cur[:-1] + t
                else:
                    cur = f"{cur} {t}".strip()
            else:
                flush()
    flush()
    return runs


_CAND_PUNCT = re.compile(r"[\s,.;:()\[\]|/×·=+\-−<>…{}]")
MAX_MATH_CANDIDATES = 80
_NUMERIC_RUN = re.compile(r"[\d\s,.;:()\[\]|/×·=+\-−<>…{}%]*")


_CAND_TAIL = re.compile(r"^[\s\d,.;:()\[\]{}|/×·=+\-−<>…≜]*$")


def _extend_tail(spans: list, cluster: list) -> list:
    """簇到“0, 1, . . . , N − 1}”前面的数字就停了（数字不算数学片段）：候选交给视觉模型时要把紧跟着的数字、标点、右括号也圈进来，
    否则小图里只有半截公式。遇到英文单词（正文）就停。"""
    try:
        j = spans.index(cluster[-1]) + 1
    except ValueError:
        return cluster
    out = list(cluster)
    while j < len(spans) and (spans[j].math or _CAND_TAIL.match(spans[j].text)):
        out.append(spans[j])
        j += 1
    return out


def _math_candidate(b: Block, cluster: list, spans: list | None = None, line=None) -> dict | None:
    """规则还原不了、但看起来是真公式（不只是逗号、×、/ 这类标点碎片）的簇：留下位置，交给视觉模型兜底。
    tex 为空；前端只替换有 tex 的条目，所以没识别之前正文仍显示原文字。"""
    if len(_CAND_PUNCT.sub("", layout._line_from(inline_math.expand_members(cluster)).text.strip())) < 2:
        return None  # 先按原来的簇判断是不是真公式：标点碎片（“, 1] →”）不能因为后面接上了数字就变成候选
    if spans:
        cluster = _extend_tail(spans, cluster)
    members = inline_math.expand_members(cluster)
    src = layout._line_from(members).text.strip()
    src = _extend_crossline_math_tail(b, line, src) if line is not None else src
    if len(_CAND_PUNCT.sub("", src)) < 2:
        return None
    if line is not None and _NUMERIC_RUN.fullmatch("".join(s.text for s in members)) and not any(
            getattr(s, "frac", None) or inline_math._level(s, line.size, line.baseline) != "n" for s in members):
        return None  # 只有数字和括号逗号（“[256, 512]”“2.0”“1/2”）：正文里原样显示就是对的，不用公式引擎；带上下标 / 分式的（10⁻³）不在此列
    x0, y0 = min(s.x0 for s in members), min(s.y0 for s in members)
    x1, y1 = max(s.x1 for s in members), max(s.y1 for s in members)
    # If the text layer is complete but one embedded math font glyph is not
    # decodable, recover only unambiguous Unicode math here.  Incomplete
    # candidates (for example a formula cut at the right edge of a column)
    # deliberately remain pending for visual/API recognition.
    inferred = inline_math.infer_tex_from_candidate(src)
    if inferred is None and line is not None:
        # A closing delimiter can be omitted from the merged text span when
        # it is drawn at the same x-position as a superscript/subscript. If
        # the geometry still yields a single short, otherwise safe expression,
        # restore only the missing right delimiters; this is not applied to a
        # trailing operator or a multi-line formula.
        approximate = inline_math.build_tex(cluster, line.size, line.baseline)
        if approximate and approximate.count("(") > approximate.count(")") and re.search(r"[A-Za-z0-9]}\s*$", approximate):
            round_deficit = approximate.count("(") - approximate.count(")")
            brace_deficit = approximate.count("{") - approximate.count("}")
            # build_tex closes the TeX script group after the superscript
            # contents. Insert the visual delimiter immediately before that
            # closing group (``y_{r}^{(o)}``, not ``y_{r}^{(o})``).
            if brace_deficit <= 0 and approximate.endswith("}"):
                close_at = approximate.rfind("}")
                repaired = approximate[:close_at] + ")" * round_deficit + approximate[close_at:]
            else:
                repaired = approximate + ")" * round_deficit + "}" * max(0, brace_deficit)
            if inline_math.safe_tex(repaired):
                inferred = repaired
    cand = {"src": src, "tex": inferred, "page": b.page, "bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]}
    if line is not None:  # 公式所在的整行：本地公式模型要看整行（带上下文）才认得准，只给一小截它会乱写
        cand["line"] = [round(line.x0, 1), round(line.y0, 1), round(line.x1, 1), round(line.y1, 1)]
    return cand


def _has_orphan_scripts(cluster: list, ln, page_spans: list | None) -> bool:
    """这一簇公式的横向范围里、竖向在这一行附近，还有没并进簇的小字号片段（上下标）：说明上下标被分到了别的行（行内求和号把行撑高时常见），
    这一簇是不完整的。完整性靠不住时交给视觉模型，不能给一个缺了上下标的错式子。"""
    if not page_spans or not cluster:
        return False
    mine = {id(x) for x in inline_math.expand_members(cluster)} | {id(x) for x in cluster}
    x0, x1 = min(x.x0 for x in cluster), max(x.x1 for x in cluster)
    for sp in page_spans:
        if id(sp) in mine or not sp.text.strip() or sp.size >= 0.85 * ln.size:
            continue
        if sp.x0 < x0 - 1 or sp.x1 > x1 + 1:
            continue
        cy = (sp.y0 + sp.y1) / 2
        if ln.baseline - 0.95 * ln.size <= cy <= ln.baseline + 0.55 * ln.size:
            return True
    return False


def _include_orphan_scripts(cluster: list, ln, page_spans: list | None) -> tuple[list, list]:
    """把因 PDF 文字层行分组而掉到相邻“行”的上下标并回公式簇。"""
    if not page_spans or not cluster:
        return list(cluster), []
    mine = {id(x) for x in inline_math.expand_members(cluster)} | {id(x) for x in cluster}
    x0, x1 = min(x.x0 for x in cluster), max(x.x1 for x in cluster)
    extra = []
    for sp in page_spans:
        if id(sp) in mine or not sp.text.strip() or sp.size >= 0.85 * ln.size:
            continue
        if sp.x0 < x0 - 1 or sp.x1 > x1 + 1:
            continue
        cy = (sp.y0 + sp.y1) / 2
        if not (ln.baseline - 0.95 * ln.size <= cy <= ln.baseline + 0.55 * ln.size):
            continue
        if inline_math._level(sp, ln.size, ln.baseline) == "n" or len(sp.text.strip()) > 5:
            continue
        if not inline_math._SCRIPT_TEXT.match(sp.text):
            continue
        extra.append(sp)
        mine.add(id(sp))
    if not extra:
        return list(cluster), []
    return sorted([*cluster, *extra], key=lambda s: (s.x0, s.y0, s.x1)), extra


def _source_with_scripts(b: Block, src: str, extra: list) -> str:
    """从正文实际文字层中取可替换的公式源串，保留 PDF 的原始字符顺序。

    同一个公式的上下标可能被 PDF 导出成 ``y(0)r``、``y(rM)`` 等不同
    顺序。公式的视觉顺序由 span 坐标决定，但前端替换必须匹配正文中的
    实际串；这里只允许删除本次几何确认的额外上下标，不猜其它内容。
    """
    if not extra or not b.text or not src:
        return src
    base = re.sub(r"\s+", "", src)
    tokens = [re.sub(r"\s+", "", str(s.text)) for s in extra]
    tokens = [t for t in tokens if t]
    first = src.lstrip()[:1]
    if not tokens or not first:
        return src
    value = b.text
    for start in (m.start() for m in re.finditer(re.escape(first), value)):
        max_end = min(len(value), start + len(src) + sum(len(t) for t in tokens) + 32)
        for end in range(start + len(first), max_end + 1):
            candidate = value[start:end].strip()
            compact = re.sub(r"\s+", "", candidate)
            if len(compact) < len(base):
                continue
            remaining = compact
            ok = True
            for token in tokens:
                pos = remaining.find(token)
                if pos < 0:
                    ok = False
                    break
                remaining = remaining[:pos] + remaining[pos + len(token):]
            if ok and remaining == base:
                return candidate
    return src


def _crossline_math_tail_spans(b: Block, line) -> tuple[object | None, list]:
    """Return the immediately following line's leading math spans.

    This is shared by source-text recovery and TeX recovery so the latter can
    keep the real baseline of the wrapped line (important for superscripts
    such as the transpose ``T`` in a state vector).
    """
    try:
        index = b.lines.index(line)
    except ValueError:
        return None, []
    if index + 1 >= len(b.lines):
        return None, []
    nxt = b.lines[index + 1]
    if nxt.y0 - line.y1 > max(2.5, 1.8 * line.size):
        return None, []
    next_spans = sorted(nxt.spans or [], key=lambda s: s.x0)
    tail: list = []
    started = False
    for span in next_spans:
        token = str(getattr(span, "text", "") or "")
        stripped = token.strip()
        if not stripped:
            if started:
                tail.append(span)
            continue
        is_math = inline_math._mathish(span, line.size, True)
        is_punct = bool(inline_math._PUNCT_ONLY.fullmatch(token)) and len(stripped) <= 6
        if is_math or (started and is_punct):
            tail.append(span)
            started = True
            continue
        break
    return nxt, tail if started else []


def _extend_crossline_math_tail(b: Block, line, src: str) -> str:
    """Recover a formula tail that wrapped at a column boundary.

    The layout layer intentionally keeps paragraph lines separate. A formula
    ending in ``N −`` on one line and continuing with ``1},`` on the next was
    therefore being left as an incomplete candidate. Only a short run of
    digits/operators/brackets at the start of the immediately following line
    is eligible; prose is never absorbed.
    """
    if not src or not re.search(r"(?:[+\-−=]|[\[{(])\s*$", src):
        return src
    nxt, tail = _crossline_math_tail_spans(b, line)
    if nxt is None or not tail:
        return src
    # Use the actual font runs instead of a character-only regex.  A wrapped
    # vector expression starts with CM/math glyphs (``[p T v T q T]T``),
    # whereas the following prose starts with a normal text word (``where``).
    # This keeps the repair generic and prevents a formula at a column edge
    # from swallowing the next sentence.
    tail_text = layout._line_from(tail).text.strip()
    if not tail_text:
        return src
    # If an earlier recovery already supplied the opening delimiter, the
    # next line may repeat it in the raw text object.  Consume it once.
    if src.rstrip().endswith("[") and tail_text.startswith("["):
        tail_text = tail_text[1:].lstrip()
    if src.rstrip().endswith("(") and tail_text.startswith("("):
        tail_text = tail_text[1:].lstrip()
    if not tail_text:
        return src
    return src.rstrip() + " " + tail_text


def math_runs(b: Block, page_spans: list | None = None) -> list[dict]:
    """块里的行内公式：[{src, tex}]，按出现顺序。每一簇都要由字体、字号、基线位置完整还原，认不全的不要；
    认不全但像真公式的另记一条 tex 为空的候选（含页码和位置），之后由视觉模型补上。"""
    out: list[dict] = []
    cm_text = inline_math.non_cm_body(page_spans)
    for ln in b.lines or []:
        spans = inline_math.attach_accents(sorted(ln.spans, key=lambda x: x.x0), ln.size)
        clusters = inline_math.line_clusters(spans, ln.size, ln.baseline, cm_text)
        if cm_text:
            # 连上 CM 正体之后簇太长被丢掉的（超过 28 个片段），或被过滤掉的：那一段按以前的小簇照常处理，不能因此丢了原来认得出的公式
            covered = {id(s) for c in clusters for s in c}
            clusters += [c for c in inline_math.line_clusters(spans, ln.size, ln.baseline, False) if not any(id(s) in covered for s in c)]
            clusters.sort(key=lambda c: c[0].x0)
        for cluster in clusters:
            entry = _one_cluster(b, ln, spans, cluster, page_spans)
            if cm_text and (entry is None or not entry.get("tex")) and any(inline_math.is_cm_text(s) for s in cluster):
                # 把 CM 正体片段连进来之后整簇认不全：退回只按数学字体切的小簇（以前的做法），小簇里认得全的先留着当兜底；
                # 整簇记成候选（交给本地 / 视觉模型整条识别），识别成功就替换掉这些小簇，不成功正文仍显示小簇的结果。
                i0, i1 = spans.index(cluster[0]), spans.index(cluster[-1])
                parts: list[dict] = []
                for sub in inline_math.line_clusters(spans[i0:i1 + 1], ln.size, ln.baseline, False):
                    e = _one_cluster(b, ln, spans, sub, page_spans)
                    if e and e.get("tex"):
                        parts.append(e)
                if entry is not None:
                    if parts:
                        entry["parts"] = [{"src": p["src"], "tex": p["tex"]} for p in parts]
                        if not entry.get("tex"):
                            entry["tex"] = inline_math.infer_tex_from_candidate(entry.get("src"), entry["parts"])
                    out.append(entry)
                else:
                    out.extend(parts)
            elif entry is not None:
                out.append(entry)
    return out


def _one_cluster(b: Block, ln, spans: list, cluster: list, page_spans: list | None) -> dict | None:
    """一簇公式：认得全且括号配平 → {src, tex}；认不全但像真公式 → 候选（tex 为空）；不是公式 → None。"""
    complete_cluster, extra_scripts = _include_orphan_scripts(cluster, ln, page_spans)
    tex = inline_math.build_tex(complete_cluster, ln.size, ln.baseline)
    # A replacement glyph means at least one symbol was lost in the PDF text
    # layer.  Never promote the surviving letters to a complete formula; keep
    # the region as an unresolved candidate for visual/LLM recognition.
    cluster_text = layout._line_from(complete_cluster).text
    if any(ch in cluster_text for ch in ("\ufffd", "§")) or any(
        any(ch in str(getattr(s, "text", "")) for ch in ("\ufffd", "§")) for s in complete_cluster
    ):
        tex = None
    if tex is None:
        return _math_candidate(b, cluster, spans, ln)
    base_src = layout._line_from(inline_math.expand_members(complete_cluster)).text.strip()
    src = _extend_crossline_math_tail(b, ln, base_src)
    src = _source_with_scripts(b, src, extra_scripts)
    if src != base_src and (
        not tex
        or tex.rstrip().endswith(("=", "[", "(", "{"))
        or ("[" in src and "]" in src and "]" not in tex)
    ):
        # ``build_tex`` only saw the current PDF line.  If the expression
        # continued onto the next line, prefer the conservative text-layer
        # reconstruction of the now-complete source over the partial TeX.
        recovered = None
        # Rebuild the wrapped tail using its own baseline before falling back
        # to text-only inference.  This preserves whether a small glyph is a
        # subscript or a superscript instead of guessing from a flattened
        # string.
        nxt, tail_spans = _crossline_math_tail_spans(b, ln)
        if nxt is not None and tail_spans:
            tail_tex = inline_math.build_tex(tail_spans, nxt.size, nxt.baseline)
            if tail_tex:
                prefix = tex.rstrip()
                if prefix.endswith("[") and tail_tex.lstrip().startswith("["):
                    prefix = prefix[:-1]
                if prefix.endswith("(") and tail_tex.lstrip().startswith("("):
                    prefix = prefix[:-1]
                recovered = prefix + " " + tail_tex.lstrip()
                if not inline_math.safe_tex(recovered):
                    recovered = None
        if recovered is None:
            recovered = inline_math.infer_tex_from_candidate(src)
        if recovered:
            tex = recovered
    deficit = tex.count("(") - tex.count(")")
    if deficit > 0:
        # 右括号在后面那段正文里（“c(v_k) denotes”“y_r(s(t)).”里连着的 “))”）：缺几个就从后面紧跟的 “)” 里并几个进来
        i = spans.index(cluster[-1])
        if i + 1 < len(spans):
            nxt = spans[i + 1].text
            closers = len(nxt) - len(nxt.lstrip(")"))
            if closers >= deficit:
                head, _, rad = tex.rpartition("\\sqrt{")
                if "\\sqrt{" in tex and rad.endswith("}") and rad.count("(") > rad.count(")"):
                    tex = head + "\\sqrt{" + rad[:-1] + ")" * deficit + "}"  # 缺的右括号属于根号里的被开方式，要写在根号收尾的大括号之前
                else:
                    tex += ")" * deficit
                src += ")" * deficit
    if len(src) <= 2:
        # 单个字母的公式如果和前后的文字粘在一起（“i”后面紧跟“th”），正文里按词边界找不到它，
        # 前端可能错配到后面别处的同一个字母：这种不收，保持原文字
        i0, i1 = spans.index(cluster[0]), spans.index(cluster[-1])
        before = spans[i0 - 1] if i0 > 0 else None
        after = spans[i1 + 1] if i1 + 1 < len(spans) else None
        size = max(cluster[0].size, 1.0)
        if before is not None and before.text[-1:].isalnum() and cluster[0].x0 - before.x1 < 0.25 * size:
            return None
        if after is not None and after.text[:1].isalnum() and after.x0 - cluster[-1].x1 < 0.25 * size:
            return None
    if src and tex.count("(") == tex.count(")"):
        if not inline_math.safe_tex(tex):
            return _math_candidate(b, cluster, spans, ln)
        return {"src": src, "tex": tex}
    return _math_candidate(b, cluster, spans, ln)


def _split_long(text: str, limit: int = 1600, target: int = 1000) -> list[str]:
    """保留原始版面块，不按字符数制造新的段落。

    这个函数名是历史遗留；阅读层的段落边界必须来自 PDF 的文本块和
    页面坐标。翻译、嵌入等下游任务如果有 token 限制，应在任务内部做
    不改变阅读结构的临时分片，不能把分片写回 passages。
    """
    return [text]


def detect_language(text: str) -> str | None:
    sample = text[:20000]
    letters = sum(ch.isalpha() for ch in sample)
    if letters < 50:
        return None
    cjk = len(CJK_RE.findall(sample))
    return "zh" if cjk / letters > 0.3 else "en"


# ---------------------------------------------------------------- 页眉页脚（行级）
def _line_key(text: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"[^a-z0-9一-鿿]+", "", text.lower()))


def _segments(line: Line) -> list[tuple[str, float, float]]:
    """按水平大间隙把一行拆成若干段（页眉常把左右两个标签放在同一基线上）。"""
    spans = sorted(line.spans, key=lambda s: s.x0)
    segs: list[list] = []
    for s in spans:
        if segs and s.x0 - segs[-1][2] <= 2.5 * max(s.size, 6):
            segs[-1][0] += " " + s.text.strip()
            segs[-1][2] = s.x1
        else:
            segs.append([s.text.strip(), s.x0, s.x1])
    return [(t, a, b) for t, a, b in segs]


def _unrotated(pg: "_Page") -> bool:
    return abs(pg.rot.b) < 1e-6 and abs(pg.rot.c) < 1e-6 and pg.rot.a > 0 and pg.rot.d > 0


MODEL_CONF = 0.35
MODEL_MAX_AREA = 0.55  # 一个框占了页面一半以上：多半是整页的误检，不用


def _box_abs(pg: "_Page", box: list[float]) -> tuple[float, float, float, float]:
    return box[0] * pg.native_w, box[1] * pg.native_h, box[2] * pg.native_w, box[3] * pg.native_h


def _add_model_regions(pg: "_Page", boxes: list[dict]) -> None:
    """本地版面模型框出的表格/图：规则没认出来的补成图区域（里面的文字之后是“图内文字”，不再混进正文段落）；
    规则已经认出的（重叠过半）不重复加，只把“规则当成普通图、模型说是表”的标成表。框里其实是成段句子的不采用。"""
    for b in boxes:
        if b.get("kind") not in ("table", "figure") or b.get("conf", 0) < MODEL_CONF:
            continue
        x0, y0, x1, y1 = _box_abs(pg, b["box"])
        area = (x1 - x0) * (y1 - y0)
        if area <= 0 or area > MODEL_MAX_AREA * pg.native_w * pg.native_h:
            continue
        inside = [s for s in pg.spans if x0 <= (s.x0 + s.x1) / 2 <= x1 and y0 <= (s.y0 + s.y1) / 2 <= y1]
        if layout_hints._is_prose_box(inside):
            continue
        hit = None
        for e in pg.regions:
            ix = max(0.0, min(x1, e.x1) - max(x0, e.x0))
            iy = max(0.0, min(y1, e.y1) - max(y0, e.y0))
            if ix * iy >= 0.5 * min(area, max(1.0, e.area)):
                hit = e
                break
        if hit is not None:
            if b["kind"] == "table" and hit.kind != "image":
                hit.table = True
            continue
        pg.regions.append(Region(x0, y0, x1, y1, "vector", table=(b["kind"] == "table")))


def _tag_model_formulas(pg: "_Page", boxes: list[dict]) -> None:
    """本地版面模型框出的显示公式：框里的行整块当一个公式（规则靠编号和数学字体判断，没有编号的显示公式会漏）。
    只处理主要落在框里的行；框里是成句的文字（模型把正文误标成公式）就不采用。"""
    k = 0
    for b in boxes:
        if b.get("kind") != "formula" or b.get("conf", 0) < MODEL_CONF:
            continue
        x0, y0, x1, y1 = _box_abs(pg, b["box"])
        if (y1 - y0) > 0.35 * pg.native_h:
            continue
        lines = []
        for ln in pg.lines:
            if ln.in_figure or ln.region >= 0 or not ln.text.strip():
                continue
            cy = (ln.y0 + ln.y1) / 2
            if not (y0 - 1.0 <= cy <= y1 + 1.0):
                continue
            ix = max(0.0, min(x1, ln.x1) - max(x0, ln.x0))
            if ix >= 0.6 * max(1.0, ln.x1 - ln.x0):
                lines.append(ln)
        if not lines:
            continue
        sentences = sum(1 for ln in lines if len(ln.text) >= 60 and len(ln.text.split()) >= 9 and ln.math < 0.25)
        if sentences >= 2 or (len(lines) == 1 and layout.CAPTION_START_RE.match(lines[0].text)):
            continue
        k += 1
        for ln in lines:
            ln.role = "formula"
            ln.region = 10_000 + k


def layout_hints_apply(pg, hint: list[dict], body: float) -> bool:
    return layout_hints.apply_to_page(pg, hint, body, layout.detect_gutter)


LINK_LABEL_RE = re.compile(r"(?i)(?:(?:pubmed abstract|publisher full text|free full text|reference source|data source|google scholar|crossref|pubmed|full text|pdf)\s*(?:\||·|/)?\s*)+")


def _remove_furniture(pages: list[_Page], body: float = 0.0) -> None:
    n = len(pages)
    counts: Counter = Counter()
    for pg in pages:
        seen: set[str] = set()
        for ln in pg.lines:
            if ln.y1 < 0.105 * pg.native_h or ln.y0 > 0.915 * pg.native_h:
                full = _line_key(ln.text)
                if len(full) >= 3:
                    seen.add(full)
                for text, _a, _b in _segments(ln):
                    k = _line_key(text)
                    if len(k) >= 3:
                        seen.add(k)
        counts.update(seen)
    boiler = {k for k, c in counts.items() if n >= 4 and c >= max(3, int(0.3 * n))}
    boiler_long = [k for k in boiler if len(k) >= 10]

    def is_boiler(k: str) -> bool:
        return k in boiler or (len(k) >= 10 and any(k in b or b in k for b in boiler_long))
    for pg in pages:
        keep: list[Line] = []
        for ln in pg.lines:
            in_band = ln.y1 < 0.105 * pg.native_h or ln.y0 > 0.915 * pg.native_h
            if in_band and pg is pages[0] and body and ln.size >= 1.35 * body and len(ln.text.split()) >= 4:
                in_band = False  # 首页上方的大号标题（Frontiers 每页页眉都重复论文标题，首页的标题行不是页眉）
            if in_band:
                segs = _segments(ln)
                keys = [_line_key(t) for t, _a, _b in segs]
                if re.fullmatch(r"[\divxlc\-–—\s/|]{1,12}", ln.text.lower()):
                    continue  # 页码
                if is_boiler(_line_key(ln.text)):
                    continue
                if any(is_boiler(k) for k in keys) and all(is_boiler(k) or len(k) < 4 for k in keys):
                    continue
            keep.append(ln)
        pg.lines = keep


# ---------------------------------------------------------------- 主流程
_PARSE_LOCK = threading.Lock()

# 高置信度的英文段落开头短语：句内极少以大写开头出现，出现在句号后通常真的是新段落。
# 用于拆分被 PDF 文字层误并到同一行内的两个段落（如 “…planning. To achieve”）。
# 刻意只保留连接副词 + to-不定式：这些词在句内几乎总是小写，误拆风险最低。
_PARA_OPENERS = frozenset({
    "to achieve", "to address", "to solve", "to overcome", "to enable", "to allow",
    "to reduce", "to improve", "to avoid", "to prevent", "to ensure",
    "however", "therefore", "moreover", "furthermore", "nevertheless", "nonetheless",
    "thus", "hence", "consequently", "accordingly",
})


def _find_internal_paragraph_split(text: str) -> tuple[str, str] | None:
    """若一段文字内部包含两个段落（如 “…planning. To achieve” 挤在同一行），
    在高置信度边界处拆分。只拆分句号后跟已知段落开头短语的情况，避免把
    句内边界（如 “obstacle. Formally”）也误拆成新段落。"""
    for m in re.finditer(r"[.!?。！？]\s+([A-Z][a-zA-Z]*(?:\s+[a-z]+)?)", text):
        after = m.group(1).lower()
        words = after.split()
        first_word = words[0] if words else ""
        first_two = " ".join(words[:2]) if len(words) >= 2 else ""
        if first_word in _PARA_OPENERS or first_two in _PARA_OPENERS:
            left = text[:m.start() + 1].rstrip()
            right = text[m.end() - len(m.group(1)):].lstrip()
            if len(left) >= 20 and len(right) >= 8:
                return left, right
    return None


def parse_pdf(path: Path, ocr_pages: dict[int, list[layout.Span]] | None = None,
              layout_hints: dict[int, list[dict]] | None = None,
              model_boxes: dict[int, list[dict]] | None = None) -> ParsedDoc:
    """解析 PDF。ocr_pages：{页码(1 起): OCR 得到的行级 Span}，这些页用 OCR 文字代替（空）文字层。
    layout_hints：{页码: 视觉模型给出的区域划分 [{role, box(0–1)}]}（见 layout_hints.py），有的页按它划分，其余页走规则。
    model_boxes：{页码: 本地版面模型框出的表格/图/显示公式 [{kind, conf, box(0–1)}]}（见 layout_model.py）：只补规则漏掉的对象，文字仍走规则。"""
    # PyMuPDF/MuPDF 不支持多线程并发使用；导入任务可能在多个线程里同时运行，因此解析必须串行。
    with _PARSE_LOCK:
        try:
            doc = pymupdf.open(str(path))
        except Exception as exc:  # noqa: BLE001
            raise PdfError("无法打开该 PDF 文件，文件可能已损坏。") from exc
        try:
            if doc.needs_pass:
                raise PdfError("该 PDF 已加密，请先解除密码保护后再导入。")
            if doc.page_count == 0:
                raise PdfError("该 PDF 没有任何页面。")
            parsed = _parse_document(doc, ocr_pages, layout_hints, model_boxes)
            _resolve_soft_hyphens(parsed)
            _split_mixed_front_passages(parsed)
            # _split_mixed_front_passages runs after the main layout/reflow
            # pass, so repair the newly-created metadata pieces once more
            # before cross-page continuation handling and serialization.
            if reflow._repair_caption_and_front_fragments(parsed.passages, parsed.figures):
                reflow.reflow(parsed.passages, parsed.figures, parsed.equations)
            _repair_author_front_passages(parsed.passages)
            _repair_interposed_passages(parsed)
            # _repair_interposed_passages 会把被脚注/图表打断的正文段落恢复完整，
            # 引用图/表的文字（如 “as shown in Fig. 7 and Fig. 8”）只有在此之后
            # 才作为完整段落出现，之前跑的 reflow 算出的“首次引用”落点会因此不准。
            # 结构都定了之后，再跑一遍 reflow 让图/表稳定地紧跟首次引用（幂等，
            # 对已经正确的数据是 no-op）。
            reflow.reflow(parsed.passages, parsed.figures, parsed.equations)
            return parsed
        finally:
            doc.close()


_SOFT_RE = re.compile("([A-Za-z]+)" + layout.SOFT_HYPHEN + "([A-Za-z]+)")
_SPACED_HYPHEN_RE = re.compile(r"([A-Za-z]{1,})-[ \t]+([A-Za-z]{1,})")
_PUNCT_GLUE_RE = re.compile(r"([.!?])([A-Z][a-z])")
_CLOSE_GLUE_RE = re.compile(r"([\)\]）】])([A-Z][a-z])")
_LOWER_WORD_RUN_RE = re.compile(r"(?<![A-Za-z])([a-z]{6,})(?![A-Za-z])", re.I)

# A PDF text layer can emit two adjacent prose words as one token.  A split
# is accepted only when both pieces occur independently elsewhere in the same
# document and the joined token itself is not a known word.  This keeps the
# repair generic without splitting normal words such as ``therefore``.
_SHORT_FUNCTION_WORDS = frozenset({
    "a", "an", "as", "at", "by", "be", "do", "if", "in", "is", "it",
    "of", "on", "or", "to", "up", "we", "he", "so", "no", "the",
})

# A line break can be exported as an ordinary space, producing fragments such
# as ``configura tion`` or ``func tions``.  Only unmistakable morphological
# endings are eligible; normal phrases such as ``topological planner`` and
# ``computation time`` remain unchanged.
_SPLIT_WORD_ENDINGS = frozenset({
    "tion", "tions", "sion", "sions", "ment", "ments", "ness", "nesses",
    "ity", "ities", "ing", "ings", "ed", "ers", "ence", "ences", "ance", "ances",
    "able", "ible", "ively", "ization", "izations", "isation", "isations",
    "fully", "less", "lessly", "ship", "ships", "ward", "wards", "wise", "ics",
    "ical", "ically", "ology", "ologies", "graphy", "graphies",
})


def _repair_punctuation_spacing(text: str) -> str:
    """修复文字层把句末标点和下一句首词粘在一起的常见抽取误差。"""
    text = _PUNCT_GLUE_RE.sub(r"\1 \2", text)
    text = _CLOSE_GLUE_RE.sub(r"\1 \2", text)
    # PDF text extraction can split a URL immediately after a slash (for
    # example ``https://host/path/ LanguageAgentTreeSearch``). The space is
    # not part of the URL and otherwise breaks the link in the reader.
    text = re.sub(r"(https?://\S*/)[ \t\r\n]+(?=[A-Za-z0-9])", r"\1", text)
    # MuPDF occasionally places a standalone space before punctuation when a
    # line ends with a math glyph (``problem .`` / ``x) ,``).  It is not a
    # meaningful word boundary and becomes especially visible after Chinese
    # translation, so normalize it for all prose-like stored blocks.
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\s+([\)\]】）])", r"\1", text)
    # Ordinal suffixes are frequently split by the PDF text layer (``41 st``)
    # although they are one visible token in the paper. Keep this in the
    # common prose repair so front matter, captions, translations and metadata
    # all receive the same correction.
    return re.sub(r"(?<=\d)\s+(?=(?:st|nd|rd|th)\b)", "", text, flags=re.I)


def _repair_front_spacing(text: str) -> str:
    """Separate affiliation superscripts from extracted words."""
    text = re.sub(r"(?<=[.!?;:,])(?=\d{1,2}[A-Z])", " ", text)
    text = re.sub(r"(?<=\d)(?=[A-Z][a-z])", " ", text)
    text = re.sub(r"(?<=[A-Za-z])(?=\d{1,2}(?:\s|$))", " ", text)
    return text


def _repair_split_word_spaces(text: str, vocabulary: Counter[str, int] | None = None) -> str:
    """Join a clearly line-split English word whose suffix became a token."""
    def should_join(left: str, right: str) -> bool:
        lleft, lright = left.lower(), right.lower()
        if lleft in _SHORT_FUNCTION_WORDS or lright in _SHORT_FUNCTION_WORDS:
            return False
        joined = lleft + lright
        if len(joined) < 7:
            return False
        if lright not in _SPLIT_WORD_ENDINGS:
            if not vocabulary or joined not in vocabulary:
                # A split may be followed by a normal suffix elsewhere in the
                # document (``sur pass`` -> ``surpass`` while another sentence
                # contains ``surpassing``).  This is still safer than a global
                # dictionary because the evidence must come from this PDF.
                if not vocabulary or not any(
                    word.startswith(joined) and word[len(joined):] in {"s", "es", "ed", "ing", "er", "ers", "ive", "ion", "ions"}
                    for word in vocabulary
                ):
                    return False
        return True

    # 不直接用一个贪婪正则：``Impact State ment`` 中第一对
    # ``Impact State`` 不是断词，但正则会先吃掉它，使第二对永远没有
    # 机会匹配。按 token 扫描可在同一段里稳定处理多个断词。
    token_re = re.compile(r"[A-Za-z]+|\s+|[^A-Za-z\s]+")
    tokens = token_re.findall(text)
    for _ in range(4):
        changed = False
        i = 0
        while i + 2 < len(tokens):
            left, gap, right = tokens[i], tokens[i + 1], tokens[i + 2]
            if left.isascii() and right.isascii() and left.isalpha() and right.isalpha() and gap.isspace():
                if len(left) >= 4 and len(right) >= 2 and should_join(left, right):
                    tokens[i:i + 3] = [left + right]
                    changed = True
                    i = max(0, i - 2)
                    continue
                if vocabulary and len(left) >= 3 and len(right) >= 2 and should_join(left, right):
                    tokens[i:i + 3] = [left + right]
                    changed = True
                    i = max(0, i - 2)
                    continue
            i += 1
        if not changed:
            break
    return "".join(tokens)


def _repair_concatenated_words(text: str, vocabulary: Counter[str, int]) -> str:
    """Recover two words lost by a PDF text-layer glyph-run boundary."""

    def split_run(match: re.Match) -> str:
        word = match.group(1)
        lower = word.lower()
        # A malformed token is itself present in the raw vocabulary once, so
        # only repeated tokens are treated as reliable whole words.  A
        # one-off token may still be a glued pair such as ``theexecution``.
        if vocabulary.get(lower, 0) > 1:
            return word
        candidates: list[tuple[float, int]] = []
        for cut in range(2, len(lower) - 2):
            left, right = lower[:cut], lower[cut:]
            if left not in vocabulary or right not in vocabulary:
                continue
            if len(left) < 3 and left not in _SHORT_FUNCTION_WORDS:
                continue
            if len(right) < (6 if left in _SHORT_FUNCTION_WORDS else 4):
                continue
            score = (
                2.0 * min(len(left), 8)
                + 2.0 * min(len(right), 12)
                + 0.5 * min(vocabulary[left], 8)
                + 0.5 * min(vocabulary[right], 8)
            )
            if left in _SHORT_FUNCTION_WORDS:
                score += 2.0
            candidates.append((score, cut))
        if not candidates:
            return word
        _, cut = max(candidates)
        return word[:cut] + " " + word[cut:]

    return _LOWER_WORD_RUN_RE.sub(split_run, text)


def _resolve_soft_hyphens(doc: ParsedDoc) -> None:
    """行尾折行的软连字符：按整篇文档的用词决定去掉还是保留。
    整篇里别处出现过带连字符的写法（task-specific）就保留；出现过连起来的写法（classification）就连上；
    都没出现过时，前后两截本身都是文中常用的单词（sequence- / aligned）说明是复合词，保留；否则当断词连上（classi- / fication）。"""
    from collections import Counter

    sh = layout.SOFT_HYPHEN
    # 这类问题与软连字符无关，也要在没有软连字符的 PDF 上修复。
    # 只处理正文/题注/脚注，避免改变 DOI、URL 或图内坐标标签。
    for p in doc.passages:
        if p.kind in {"paragraph", "caption", "footnote", "front"}:
            p.text = _repair_punctuation_spacing(p.text)
            if p.kind == "front":
                p.text = _repair_front_spacing(p.text)
    if doc.metadata.abstract:
        doc.metadata.abstract = _repair_punctuation_spacing(doc.metadata.abstract)
    prose_kinds = {"paragraph", "caption", "footnote", "front"}
    vocab_source = "\n".join(
        [p.text for p in doc.passages if p.kind in prose_kinds]
        + [doc.metadata.abstract or "", doc.metadata.title or ""]
    )
    vocabulary = Counter(w.lower() for w in re.findall(r"[A-Za-z]+", vocab_source))
    for p in doc.passages:
        if p.kind in prose_kinds:
            p.text = _repair_split_word_spaces(_repair_punctuation_spacing(_repair_concatenated_words(p.text, vocabulary)), vocabulary)
    if doc.metadata.abstract:
        doc.metadata.abstract = _repair_split_word_spaces(_repair_punctuation_spacing(_repair_concatenated_words(doc.metadata.abstract, vocabulary)), vocabulary)
    if doc.metadata.title:
        doc.metadata.title = _repair_split_word_spaces(_repair_punctuation_spacing(_repair_concatenated_words(doc.metadata.title, vocabulary)), vocabulary)
    # 小节标题中的大写词也可能被 PDF 文字层粘成一个 token；正文不启用
    # 这一层的激进拆分，避免改变真实专有名词和代码。
    for section in doc.sections:
        section.title = _repair_concatenated_words(repair_heading_spacing(section.title), vocabulary)
        section.title = _repair_split_word_spaces(repair_heading_spacing(section.title))
        section.title = repair_heading_spacing(section.title)

    texts = [p.text for p in doc.passages]
    if (
        not any(sh in t for t in texts)
        and sh not in (doc.metadata.abstract or "")
        and not any(_SPACED_HYPHEN_RE.search(t) for t in texts)
    ):
        return
    plain = re.sub("[A-Za-z]*" + sh + "[A-Za-z]*", " ", "\n".join(texts)).lower()  # 折断的词不参与统计
    vocab = Counter(re.findall(r"[a-z]+", plain))
    hyphenated = set(re.findall(r"[a-z]+(?:-[a-z]+)+", plain))

    def decide(m: re.Match) -> str:
        left, right = m.group(1), m.group(2)
        l, r = left.lower(), right.lower()
        if f"{l}-{r}" in hyphenated:
            return f"{left}-{right}"
        # 断点可能落在多级复合词的第一个连字符上，例如
        # ``chain-`` + ``of-thought``。正则只会把 ``of`` 作为右半段，
        # 所以还要检查完整连字符词是否以 ``left-right-`` 开头。
        if any(word.startswith(f"{l}-{r}-") for word in hyphenated):
            return f"{left}-{right}"
        if l + r in vocab:
            return left + right
        if len(l) >= 3 and len(r) >= 3 and vocab.get(l, 0) >= 2 and vocab.get(r, 0) >= 2:
            return f"{left}-{right}"
        return left + right

    def fix(t: str) -> str:
        fixed = _repair_punctuation_spacing(_SOFT_RE.sub(decide, t).replace(sh, ""))

        # 某些 PDF 在跨行合并时已经把内部占位符丢掉，只留下
        # ``un- constrained`` / ``configura- tion`` 这种“连字符+空格”。
        # 这仍然是一个断行边界，不应把空格留在英文单词内部。若全文
        # 词汇表证明两半能组成一个普通单词，则去掉连字符；否则只去掉
        # 断行产生的空格，保留真实复合词的连字符。
        def fix_spaced(m: re.Match) -> str:
            left, right = m.group(1), m.group(2)
            joined = left.lower() + right.lower()
            # 章节/算法/方程编号经常被导出成 ``II- I-B``。这不是
            # 英文断词，不能因为 ``II`` 恰好出现在词表里就拼成 ``III-B``。
            if re.fullmatch(r"[ivxlcdm]+", left, re.I) and re.fullmatch(r"[ivxlcdm]+", right, re.I):
                return left + "-" + right
            if joined in vocab:
                return left + right
            # ``task-specific``/``chain-of-thought`` are real compounds when
            # the same spelling occurs elsewhere in the document.  Otherwise
            # a hyphen followed by a space is overwhelmingly a line-break
            # artifact (``decom- posing``, ``simu- lated``), so join it.
            if f"{left.lower()}-{right.lower()}" in hyphenated:
                return left + "-" + right
            if right.lower() in _SHORT_FUNCTION_WORDS or left.lower() in {
                "chain", "task", "state", "real", "well", "self", "non", "pre", "post", "multi", "cross",
                "fine", "open", "closed", "decision", "model", "language", "un",
            }:
                return left + "-" + right
            if any(
                word.startswith(joined)
                and word[len(joined):] in {"s", "es", "ed", "ing", "er", "ers", "ive", "ion", "ions"}
                for word in vocab
            ):
                return left + right
            return left + right

        return _SPACED_HYPHEN_RE.sub(fix_spaced, fixed)

    for p in doc.passages:
        if sh in p.text or _SPACED_HYPHEN_RE.search(p.text):
            p.text = fix(p.text)
    if doc.metadata.abstract and (sh in doc.metadata.abstract or _SPACED_HYPHEN_RE.search(doc.metadata.abstract)):
        doc.metadata.abstract = fix(doc.metadata.abstract)
    if doc.metadata.title and (sh in doc.metadata.title or _SPACED_HYPHEN_RE.search(doc.metadata.title)):
        doc.metadata.title = fix(doc.metadata.title)
    for s in doc.sections:
        if sh in s.title or _SPACED_HYPHEN_RE.search(s.title):
            s.title = fix(s.title)


_BOTTOM_NUMBERED_NOTE_RE = re.compile(r"^\s*\d{1,2}(?=[A-Z][a-z])")
_PROSE_CONTINUATION_START_RE = re.compile(r"^[a-zà-öø-ÿ]|—|[一-鿿]")
_PROSE_END_RE = re.compile(r"[.!?。！？:：;；][\"'”’»)]*$")
# PDF 文字层会把跨页句子 ``... present the results in Fig.`` 与下一页
# 的 ``8. The experiments ...`` 分成两个段。数字并不是新的列表项，
# 而是前一个图表引用的编号；只在上一段明确以 Fig./Figure/Table/Eq.
# 结尾时允许这种续接，避免把普通编号列表合并掉。
_NUMBERED_VISUAL_CONTINUATION_RE = re.compile(r"^\s*\d{1,3}[.)]\s+[A-Z一-鿿]")
_VISUAL_REFERENCE_TAIL_RE = re.compile(r"(?i)\b(?:fig(?:ure)?|table|eq(?:uation)?)\.?\s*$")
_INTERPOSED_KINDS = frozenset({"front", "footnote", "caption", "figure_text", "table"})
# 脚注续行通常没有重复编号（例如 ``4We ... using`` 下一行只有
# ``better decoding ...``）。这些形式则表示一个新的脚注，不能被续行合并：
# 普通数字、Unicode 上标、PDF 导出的 ``$^4$``，以及表注的 a/b/* 标记。
_FOOTNOTE_MARK_RE = re.compile(
    r"^\s*(?:"
    r"\$?\^\{?\d{1,3}\}?\$?"
    r"|[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3}"
    r"|\d{1,3}(?:[.)])?(?=\s*(?:https?://|www\.|[A-Z][a-z]))"
    r"|[a-z*†‡§](?=\s|[A-Z(]|$)"
    r")"
)


def _join_passage_text(left: str, right: str) -> str:
    """按正文语义连接跨页/跨对象的两段文字。

    解析器的阅读顺序可能把页底脚注、页顶表格或图片题注插进同一
    正文段落的中间。连接时保留真正的英文断词规则，并避免中文之间
    被额外插入空格。
    """
    left = left.rstrip()
    right = right.lstrip()
    if not left:
        return right
    if not right:
        return left
    if left.endswith("-") and right[:1].islower():
        return left[:-1] + right
    if left[-1:] in "([{\u201c\u2018" or right[:1] in ",.;:!?)]}\u3002\uff0c\uff1b\uff1a\uff01\uff1f\u3009\u300b\u201d\u2019":
        return left + right
    if ("\u4e00" <= left[-1] <= "\u9fff") or ("\u4e00" <= right[:1] <= "\u9fff"):
        return left + right
    return f"{left} {right}"


def _merge_footnote_continuations(passages: list[ParsedPassage]) -> dict[int, int]:
    """合并同页脚注的换行续块，并返回被移除 ord 到首块 ord 的映射。

    PDF 文字层常按物理行生成脚注块：第一行带编号，下一行从栏首重新开始，
    因此下一行看起来像一条没有编号的 paragraph/footnote。只在相邻、同页、
    同栏且垂直间距很小的 footnote 之间处理；遇到新的数字/上标/a/b/* 标记
    就停止，避免把相邻的独立脚注合成一条。该规则不依赖具体论文或脚注内容。
    """
    old_to_target: dict[int, int] = {}
    i = 0
    while i + 1 < len(passages):
        left = passages[i]
        right = passages[i + 1]
        if left.kind != "footnote" or right.kind != "footnote":
            i += 1
            continue
        if left.page != right.page:
            i += 1
            continue
        if (
            left.section_ord is not None
            and right.section_ord is not None
            and left.section_ord != right.section_ord
        ):
            i += 1
            continue
        vertical_gap = right.bbox[1] - left.bbox[3]
        if vertical_gap < -2.0 or vertical_gap > max(
            16.0, 0.9 * max(left.bbox[3] - left.bbox[1], right.bbox[3] - right.bbox[1])
        ):
            i += 1
            continue
        overlap = min(left.bbox[2], right.bbox[2]) - max(left.bbox[0], right.bbox[0])
        min_width = max(1.0, min(left.bbox[2] - left.bbox[0], right.bbox[2] - right.bbox[0]))
        if overlap < 0.35 * min_width:
            i += 1
            continue
        right_text = right.text.strip()
        if not right_text or _FOOTNOTE_MARK_RE.match(right_text):
            i += 1
            continue
        starts_continuation = bool(_PROSE_CONTINUATION_START_RE.match(right_text))
        if not starts_continuation and _PROSE_END_RE.search(left.text.rstrip()):
            i += 1
            continue

        old_right = right.ord
        left.text = _join_passage_text(left.text, right.text)
        left.bbox = (
            min(left.bbox[0], right.bbox[0]),
            min(left.bbox[1], right.bbox[1]),
            max(left.bbox[2], right.bbox[2]),
            max(left.bbox[3], right.bbox[3]),
        )
        left.bold = list(left.bold or []) + list(right.bold or [])
        left.italic = list(left.italic or []) + list(right.italic or [])
        left.math = list(left.math or []) + list(right.math or [])
        if left.source != right.source:
            left.source = "text"
        old_to_target[old_right] = left.ord
        passages.pop(i + 1)
    return old_to_target


def _repair_interposed_passages(doc: ParsedDoc) -> None:
    """恢复被脚注、图表或题注打断的正文段落。

    PDF 的物理阅读顺序经常是：正文上半段 → 页底脚注 → 下一页的表/图
    → 正文下半段。若直接按块入库，正文会被拆成两个段落，翻译也会只
    翻译前半段。这里先把页底的“编号+大写单词”段落兜底标成脚注，
    再在同一章节内寻找跨页、以小写/中文开头的后半段。脚注和图表仍
    保留为独立 passage，但完整正文 passage 放在它们之前。
    """
    passages = doc.passages
    if not passages:
        return

    # _recover_bottom_footnotes() 主要处理 Block 内的拆分；文字层有时
    # 会把脚注单独做成 paragraph，组装后才暴露出这种情况。
    for index, p in enumerate(passages):
        if p.kind != "paragraph" or not p.text:
            continue
        page_h = doc.pages[p.page - 1][1] if 0 < p.page <= len(doc.pages) else 0.0
        near_bottom = page_h > 0 and p.bbox[1] >= 0.78 * page_h
        prior = passages[index - 1] if index else None
        looks_like_footnote_continuation = (
            near_bottom
            and prior is not None
            and prior.kind == "footnote"
            and prior.page == p.page
            and prior.section_ord == p.section_ord
            and p.bbox[1] >= prior.bbox[1] - 12
            and len(p.text) <= 600
        )
        if near_bottom and len(p.text) <= 600 and (
            _BOTTOM_NUMBERED_NOTE_RE.match(p.text) or looks_like_footnote_continuation
        ):
            p.kind = "footnote"

    # 旧 ord 与新 ord 的映射要同步给公式和图表，否则删除被合并的
    # 后半段后，公式/题注锚点会落到错误的 passage。
    old_to_target: dict[int, int] = _merge_footnote_continuations(passages)
    i = 0
    while i < len(passages):
        prev = passages[i]
        if prev.kind != "paragraph" or len(prev.text.strip()) < 20:
            i += 1
            continue
        j = i + 1
        while j < len(passages) and passages[j].kind in _INTERPOSED_KINDS:
            j += 1
        if j >= len(passages):
            i += 1
            continue
        nxt = passages[j]
        same_section = prev.section_ord is not None and prev.section_ord == nxt.section_ord
        skipped_front = any(p.kind == "front" for p in passages[i + 1:j])
        cross_page = nxt.page > prev.page
        # 首页/页底作者、出版信息有时夹在双栏正文的前后两段之间。
        # 只允许这种“明确跳过了 front 元信息”的同页续接；普通同页段落
        # 仍然必须由版面层决定，避免把两个独立段落误合并。
        same_page_front = nxt.page == prev.page and skipped_front
        # 双栏首页常把左栏正文的最后一行和作者单位脚注放在同一个
        # 物理 block 中；拆开后左半段仍暂时属于“首部信息”章节，右栏
        # 续句已经进入 Introduction。这里允许 front 章节作为唯一的
        # 中间边界，避免正文从 ``and Jennings`` 这样的半句话开始。
        front_boundary = same_page_front and (same_section or prev.section_ord == 0)
        next_text = nxt.text.strip()
        starts_like_continuation = bool(_PROSE_CONTINUATION_START_RE.match(next_text))
        prev_is_open = not _PROSE_END_RE.search(prev.text.rstrip()) or bool(
            _VISUAL_REFERENCE_TAIL_RE.search(prev.text.rstrip())
        )
        # 跨页时，正文续段并不一定以小写开头：例如上一页末尾是
        # ``...performance in``，下一页可能从 ``Tab. 8 (Row 4)`` 接上。
        # 只要同属一个章节、上一段明显未结束，且下一块不是标题/列表/题注，
        # 就按视觉阅读顺序合并。这样不会把真正的新段落吞掉，也覆盖英文
        # 大写续句、缩写和表格说明从页首接续的情况。
        uppercase_cross_page_continuation = bool(
            cross_page
            and (same_section or prev.section_ord is None or nxt.section_ord is None)
            and prev_is_open
            and re.match(r"^[A-Z]", next_text)
            and not re.match(
                r"^(?:\d+(?:\.\d+)*\s+|[A-Z](?:\.|\))\s+|(?:Figure|Fig\.|Table|Algorithm|Appendix|Acknowledg(?:e)?ments?|References?)\b)",
                next_text,
                re.I,
            )
        )
        numbered_visual_continuation = bool(
            _NUMBERED_VISUAL_CONTINUATION_RE.match(nxt.text.strip())
            and _VISUAL_REFERENCE_TAIL_RE.search(prev.text.rstrip())
        )
        if (
            nxt.kind == "paragraph"
            and (same_section or front_boundary)
            and (cross_page or front_boundary)
            and (starts_like_continuation or numbered_visual_continuation or uppercase_cross_page_continuation)
            and prev_is_open
            and len(nxt.text.strip()) >= 12
        ):
            old_next = nxt.ord
            prev.text = _join_passage_text(prev.text, nxt.text)
            if front_boundary and not same_section:
                # 左栏正文暂时落在“首部信息”章节只是因为单位脚注
                # 插在其中；合并完成后应归回右栏已经识别出的正文小节。
                prev.section_ord = nxt.section_ord
            prev.bold = list(prev.bold or []) + list(nxt.bold or [])
            prev.italic = list(prev.italic or []) + list(nxt.italic or [])
            prev.math = list(prev.math or []) + list(nxt.math or [])
            if prev.source != nxt.source:
                prev.source = "text"
            old_to_target[old_next] = prev.ord
            passages.pop(j)
            # 重新从同一个位置看，允许一个正文被多个连续对象拆开。
            continue
        i += 1

    if not old_to_target:
        return

    old_to_new: dict[int, int] = {}
    for new_ord, p in enumerate(passages):
        old_to_new[p.ord] = new_ord
    for old_ord, target_old_ord in old_to_target.items():
        old_to_new[old_ord] = old_to_new.get(target_old_ord, old_to_new.get(old_ord, old_ord))
    for new_ord, p in enumerate(passages):
        p.ord = new_ord
    for equation in doc.equations:
        equation.passage_ord = old_to_new.get(equation.passage_ord, equation.passage_ord)
    for figure in doc.figures:
        if figure.caption_ord is not None:
            figure.caption_ord = old_to_new.get(figure.caption_ord, figure.caption_ord)
        if figure.inner_ord is not None:
            figure.inner_ord = old_to_new.get(figure.inner_ord, figure.inner_ord)


def _split_mixed_front_passages(doc: ParsedDoc) -> None:
    """把正文与作者单位粘成一个 ``front`` 段的文字块拆开。

    这一步必须发生在 ``_repair_interposed_passages`` 之前：只有先把
    ``... (Wooldridge 1University ...`` 拆成正文和 front，后者才会被
    当作中间元信息跳过，正文续句才能正确接回前一栏。规则只接受
    ``长正文 + 编号机构`` 的强证据，不会拆正常的作者/单位行。
    """
    original = list(doc.passages)
    expanded: list[ParsedPassage] = []
    changed = False
    old_to_first: dict[int, int] = {}
    for passage in original:
        if passage.kind == "front" and len(passage.text) >= 100:
            marker = re.search(r"(?<![A-Za-z])\d{1,2}(?=[A-Z])", passage.text)
            if marker:
                left = passage.text[:marker.start()].rstrip()
                right = passage.text[marker.start():].lstrip()
                if len(left) >= 60 and _looks_like_affiliation(right):
                    # The left side can be a genuine author list or a
                    # publication metadata note, not only body prose.  Keep
                    # those in the front-matter stream; only a sentence-like
                    # left side should become a body paragraph.
                    left_kind = (
                        "front"
                        if (_looks_like_names(left) or _looks_like_author_header(left) or FRONT_NOTE_RE.search(left))
                        else "paragraph"
                    )
                    first = replace(passage, kind=left_kind, text=left)
                    second = replace(passage, kind="front", text=right)
                    old_to_first[passage.ord] = len(expanded)
                    expanded.extend((first, second))
                    changed = True
                    continue
        old_to_first[passage.ord] = len(expanded)
        expanded.append(passage)
    if not changed:
        return
    for new_ord, passage in enumerate(expanded):
        passage.ord = new_ord
    for equation in doc.equations:
        equation.passage_ord = old_to_first.get(equation.passage_ord, equation.passage_ord)
    for figure in doc.figures:
        if figure.caption_ord is not None:
            figure.caption_ord = old_to_first.get(figure.caption_ord, figure.caption_ord)
        if figure.inner_ord is not None:
            figure.inner_ord = old_to_first.get(figure.inner_ord, figure.inner_ord)
    doc.passages = expanded


def _scan_pages(doc: pymupdf.Document, pages: list["_Page"], done: set[int]) -> list[int]:
    """没有文字层、页面主要是一张大图的页（扫描页）。已经有 OCR 文字的页不再算。"""
    out = []
    for pg in pages:
        if pg.no in done or sum(len(s.text.strip()) for s in pg.spans) >= 25:
            continue
        page = doc[pg.no - 1]
        area = max(1.0, page.rect.width * page.rect.height)
        covered = 0.0
        try:
            for info in page.get_image_info():
                r = pymupdf.Rect(info["bbox"]) & page.rect
                if not r.is_empty:
                    covered += r.width * r.height
        except Exception:  # noqa: BLE001  取不到图片信息就当作不是扫描页
            continue
        if covered / area >= 0.45:
            out.append(pg.no)
    return out


def _parse_document(doc: pymupdf.Document, ocr_pages: dict[int, list[layout.Span]] | None = None,
                    layout_hints: dict[int, list[dict]] | None = None,
                    model_boxes: dict[int, list[dict]] | None = None) -> ParsedDoc:
    n = doc.page_count
    ocr_pages = ocr_pages or {}
    layout_hints = layout_hints or {}
    model_boxes = model_boxes or {}
    pages: list[_Page] = []
    for i in range(n):
        page = doc[i]
        native = page.rect * page.derotation_matrix
        spans = ocr_pages[i + 1] if (i + 1) in ocr_pages else layout.extract_spans(page)
        pages.append(
            _Page(i + 1, native.width, native.height, page.rotation_matrix, round(page.rect.width, 2),
                  round(page.rect.height, 2), spans)
        )
    page_sizes = [(p.disp_w, p.disp_h) for p in pages]
    total_chars = sum(len(s.text) for p in pages for s in p.spans)
    has_text = total_chars >= 80 * max(1, n) * 0.25 and total_chars > 200
    meta_raw = doc.metadata or {}
    toc = doc.get_toc(simple=True) or []
    ocr_done = {p for p in ocr_pages if 1 <= p <= n}
    needs_ocr = _scan_pages(doc, pages, ocr_done)

    if not has_text:
        md = extract_metadata(meta_raw, "", [], "", None)
        return ParsedDoc(
            page_count=n, pages=page_sizes, sections=[], passages=[], metadata=md, language=None,
            has_text_layer=False, outline_source="none", needs_ocr=needs_ocr, ocr_pages=sorted(ocr_done),
            warnings=["未检测到文字层，可能是扫描版 PDF。可以阅读原文，但全文检索与 AI 分析暂不可用。"],
        )

    body = layout.body_font_size([p.spans for p in pages])
    # 栏结构在整份文档里通常一致：文字太少的页面（末页、图多的页）回退到全文档级的栏沟
    for i, pg in enumerate(pages):
        # OCR 页整页就是一张扫描图，不能当作“图区域”（否则所有文字都会被判成图内文字）：改用密集短行聚类找图
        pg.regions = (regions_from_text_clusters(pg.spans, pg.native_w, pg.native_h) if pg.no in ocr_done
                      else detect_regions(doc[i], pg.native_w, pg.native_h))
        # 一张图的图例、曲线和子图可能由多个相邻绘图对象组成；先合成
        # 一个视觉区域，后面的题注绑定和正文隔离才能保持一致。
        pg.regions = merge_visual_fragments(pg.regions, pg.native_h)
        if pg.no not in ocr_done:
            pg.text_panels = text_panel_boxes(doc[i], pg.native_w, pg.native_h)
            if pg.text_panels:
                # 填充矩形文本框（Finding/提示/定义/算法说明等）是可读文字容器，
                # 不是图。detect_regions 也会把它的底色/边框识别成 vector 区域，
                # 随后把框内正文隐藏为 figure_text，甚至与旁边的图/表扩成一个
                # 大视觉区。先移除与文本框高度重叠的规则视觉区；真正的图若仍
                # 被版面模型识别，会在下面重新补回，表格区域继续保留。
                def panel_overlap(region: Region, panel: tuple[float, float, float, float]) -> float:
                    ix = max(0.0, min(region.x1, panel[2]) - max(region.x0, panel[0]))
                    iy = max(0.0, min(region.y1, panel[3]) - max(region.y0, panel[1]))
                    return ix * iy

                pg.regions = [
                    region for region in pg.regions
                    if region.table or region.kind == "image"
                    or not any(panel_overlap(region, panel) >= 0.5 * min(region.area, max(1.0, (panel[2] - panel[0]) * (panel[3] - panel[1])))
                               for panel in pg.text_panels)
                ]
        if pg.no not in ocr_done and model_boxes.get(pg.no) and _unrotated(pg):
            _add_model_regions(pg, model_boxes[pg.no])
        # 规则区域与版面模型区域都加入之后再按独立题注切分一次，避免
        # 左侧表格和右侧图被一个横向矢量区域覆盖。
        if pg.no not in ocr_done:
            pg.regions = split_regions_by_caption_columns(pg.regions, doc[i], pg.native_w, pg.native_h)

    def outside_figures(pg: _Page) -> list:
        # 图里的坐标轴标签/图例横跨页面中线，会干扰栏检测
        return [s for s in pg.spans if not any(r.contains_point((s.x0 + s.x1) / 2, (s.y0 + s.y1) / 2) for r in pg.regions)]

    doc_gutter = layout.detect_gutter([s for p in pages for s in outside_figures(p)], pages[0].native_h)
    prior_cols: list[list[tuple[float, float]]] = []  # 同一份文档里（严格）检测到的三栏页的栏沟，给文字很少的下半区当先验
    for p_ in pages:
        u_ = outside_figures(p_)
        if len(u_) >= 30:
            c_ = layout.detect_columns(u_, p_.native_h)
            if len(c_) == 2:
                prior_cols.append(c_)
    for pg in pages:
        usable = outside_figures(pg)
        gutter = layout.detect_gutter(usable, pg.native_h) if len(usable) >= 30 else doc_gutter
        if gutter is None and doc_gutter is not None:
            # 图多、整宽内容多的页面单独检测不到栏沟，但整份文档的栏结构是一致的：用全文档的栏沟。
            # 只有两侧文字之间有明显空隙、且没有文字跨过栏沟的行才会被分成左右栏，单栏的行不受影响
            if not layout.has_full_width_body(usable, doc_gutter, body, pg.native_h):
                gutter = doc_gutter
        # 页面级检测也可能把整宽正文中的稳定空白误认成栏沟。整宽正文
        # 是比文档级先验更强的证据：一旦它在页面中段持续穿过候选栏沟，
        # 本页按单栏处理，避免同一行被拆成 L/R 两个重叠段落。
        if gutter is not None and layout.has_full_width_body(usable, gutter, body, pg.native_h):
            gutter = None
        hint = layout_hints.get(pg.no)
        if hint and pg.no not in ocr_done and abs(pg.rot.b) < 1e-6 and abs(pg.rot.c) < 1e-6 and pg.rot.a > 0 and pg.rot.d > 0:
            if layout_hints_apply(pg, hint, body):
                pg.lines, pg.side_caps = layout.split_side_captions(pg.lines, pg.no, body)
                _merge_author_header_lines(pg)
                _add_captioned_text_panel_regions(pg)
                _split_lines_by_visual_regions(pg)
                _flag_figure_lines(pg, body)
                continue
        band = layout.detect_side_band(usable, pg.native_h) if len(usable) >= 60 else None
        if band is not None and gutter is not None and abs((gutter[0] + gutter[1]) / 2 - (band[0] + band[1]) / 2) < 25:
            band = None  # 这条侧栏沟就是整页的栏沟，已经按栏处理了
        columns_used = False
        low_cols: list[tuple[float, float]] = []
        if band is not None:
            # 中段的窄侧栏 + 右边一栏很宽的摘要（Frontiers）：两边各排各的行距，不能放在同一批片段里聚成行
            g0, g1, by0, by1 = band
            in_band = lambda sp: by0 <= (sp.y0 + sp.y1) / 2 <= by1
            side_sp = [sp for sp in pg.spans if in_band(sp) and sp.x1 <= g0 + 2]
            wide_sp = [sp for sp in pg.spans if in_band(sp) and sp.x0 >= g1 - 2]
            taken = {id(sp) for sp in side_sp} | {id(sp) for sp in wide_sp}
            rest = [sp for sp in pg.spans if id(sp) not in taken]
            pg.lines = layout.build_lines(rest, gutter, body, pg.native_h)
            for cls, group in (("S", side_sp), ("W", wide_sp)):
                for ln in layout.build_lines(group, None, body, pg.native_h):
                    ln.cls = cls
                    pg.lines.append(ln)
        else:
            cols = layout.detect_columns(usable, pg.native_h) if len(usable) >= 30 else []
            y_cut = None
            if not cols and len(usable) >= 30 and gutter is not None:
                cols = layout.detect_columns(usable, pg.native_h, loose=True)  # 栏宽不等的三栏页（左窄、中宽、右窄）
                y_cut = layout.lower_band_start(usable, cols, pg.native_h) if cols else None
                if y_cut is not None:  # 图下面是另一套三栏：上下两带各用各的栏沟，找不到下面那套就不当三栏
                    low_sp = [s for s in usable if s.y0 >= y_cut - 2]
                    low_cols = layout.detect_columns(low_sp, pg.native_h)
                    if len(low_cols) != 2 and prior_cols:
                        low_cols = layout.columns_from_prior(low_sp, prior_cols, pg.native_h)  # 下半区只有几行字：借用别的三栏页的栏沟
                    if len(low_cols) != 2:
                        cols = []
                    else:
                        cols = layout.refine_gutters([s for s in usable if s.y0 < y_cut - 2], cols, pg.native_h)  # 图两侧看到的栏沟可能落进中栏文字里
            if len(cols) == 2 and low_cols:
                columns_used = True
                top_sp = [s for s in pg.spans if (s.y0 + s.y1) / 2 < y_cut]
                bot_sp = [s for s in pg.spans if (s.y0 + s.y1) / 2 >= y_cut]
                pg.lines = (layout.build_lines(top_sp, cols[0], body, pg.native_h, gutter2=cols[1])
                            + layout.build_lines(bot_sp, low_cols[0], body, pg.native_h, gutter2=low_cols[1]))
                gutter = None
            elif len(cols) == 2:  # 三栏页面（Cell 评述/预览）：左、中、右三栏各自成行，不再把中栏和右栏的词交错拼在一起
                columns_used = True
                pg.lines = layout.build_lines(list(pg.spans), cols[0], body, pg.native_h, gutter2=cols[1])
                gutter = None  # 下面的“靠左的沟是侧栏”判断只适用于单沟页面
            else:
                pg.lines = layout.build_lines(list(pg.spans), gutter, body, pg.native_h)
        # 右栏上半部被大图/图注占满时，`outside_figures` 可能把双栏证据一起
        # 排除了，导致本页漏掉栏沟，随后左右正文会在同一视觉行里拼接。
        # 用完整文字层再做一次仅用于阅读顺序的栏沟探测；图内文字在后续
        # `_flag_figure_lines` 中仍会被排除，不会把图例当成正文。
        if gutter is None and band is None and not columns_used and not pg.hinted and len(pg.spans) >= 30:
            rescued_gutter = layout.detect_gutter(list(pg.spans), pg.native_h)
            if rescued_gutter is not None and not layout.has_full_width_body(usable, rescued_gutter, body, pg.native_h):
                pg.lines = layout.build_lines(list(pg.spans), rescued_gutter, body, pg.native_h)
                gutter = rescued_gutter
        if gutter is not None and band is None and usable:
            left_e, right_e = min(sp.x0 for sp in usable), max(sp.x1 for sp in usable)
            if (gutter[0] + gutter[1]) / 2 < left_e + 0.35 * (right_e - left_e):
                for ln in pg.lines:
                    if ln.cls == "L":
                        ln.cls = "S"  # 沟靠近左边缘：左边是窄侧栏，不是两栏里的左栏
            elif pg.no == 1 and (right_e - gutter[1]) <= 0.40 * (right_e - left_e) and (gutter[0] - left_e) >= 1.3 * (right_e - gutter[1]):
                for ln in pg.lines:
                    if ln.cls == "R":
                        ln.cls = "S"  # 首页右边一条比左边窄得多的栏（F1000Research 的 Open Peer Review 面板）
        pg.lines, pg.side_caps = layout.split_side_captions(pg.lines, pg.no, body)
        _merge_author_header_lines(pg)
        _add_captioned_text_panel_regions(pg)
        _split_lines_by_visual_regions(pg)
        # 题注边缘外的一行图例/刻度也要从绕图正文中拆出；否则它会
        # 直接粘进正文，继而破坏段落边界（例如 ``configuraLaMDA``）。
        _split_mixed_chart_lines(pg, body)
        _flag_figure_lines(pg, body)
        if model_boxes.get(pg.no) and pg.no not in ocr_done and _unrotated(pg):
            _tag_model_formulas(pg, model_boxes[pg.no])
    for pg in pages:  # 参考文献条目后面的超链接标签（F1000Research / eLife：“Publisher Full Text | PubMed Abstract”）不是正文
        pg.lines = [l for l in pg.lines if not LINK_LABEL_RE.fullmatch(l.text.strip())]
    _remove_furniture(pages, body)

    blocks: list[Block] = []
    figure_blocks: dict[tuple[int, int], Block] = {}
    layout.HEADING_FONTS = layout.detect_heading_fonts([l for p_ in pages for l in p_.lines], body)
    layout.LABEL_FONTS = layout.detect_label_fonts([l for p_ in pages for l in p_.lines])
    layout.HEADING_FONTS = layout.HEADING_FONTS - layout.LABEL_FONTS  # 面板标签字体（Arial 等）排的行不是标题
    refs_active = False
    refs_seen = False
    content_refs_from = _content_refs_start(pages)  # 整篇没有“References”标题时，按内容找参考文献从哪一页开始
    for pg in pages:
        by_content = content_refs_from is not None and pg.no >= content_refs_from
        in_refs = refs_active or by_content or any(REFERENCES_RE.match(l.text.strip()) for l in pg.lines
                                       if l.bold > 0.6 or l.size > body
                                       or ((l.text.strip().isupper() or l.text.strip().istitle()) and l.width <= 0.5 * pg.native_w))  # 小型大写的标题字号和正文一样
        if refs_seen and not in_refs and sum(1 for l in pg.lines if _looks_like_ref_start(l.text)) >= 8:
            in_refs = refs_active = True  # 参考文献之后的“附录/补充材料”标题只在一页的一角（Frontiers 两栏），下一页仍是编号的参考文献：接着算
        if pg.hinted:
            ordered = list(pg.lines)  # 视觉划分已经给了阅读顺序
            in_refs = in_refs or any(l.role == "reference" for l in pg.lines)
        else:
            layout.normalize_classes(pg.lines)
            ordered = layout.reading_order([l for l in pg.lines])
        page_blocks = layout.segment_paragraphs(
            ordered, pg.no, body, in_references=in_refs, split_lists=True,
            protected_regions=pg.text_panels,
        )
        # 文本框里的换行是 prompt/算法/定义等内容结构，不是普通正文的版面折行。
        # 只对与填充框充分重叠的块启用，避免影响正文、标题和公式。
        _merge_text_panel_blocks(page_blocks, pg.text_panels)
        # PDF 文字层偶尔把空一行后的粗体 run-in 小标题接在上一段末尾；
        # 在加入图表和跨页重排前按原始行距拆开，避免两个独立段落被翻译成一段。
        _split_visual_run_in_paragraphs(page_blocks, body)
        if by_content:
            for pb in page_blocks:
                pb.ref_page = True
        for ri, reg in enumerate(pg.regions):
            inner = sorted((l for l in pg.lines if l.in_figure and _nearest_region(pg, l) is reg),
                           key=lambda l: (round(l.y0), l.x0))
            if inner:
                text = clean_text(" ".join(l.text for l in inner))
                x0 = min(reg.x0, min(l.x0 for l in inner)); y0 = min(reg.y0, min(l.y0 for l in inner))
                x1 = max(reg.x1, max(l.x1 for l in inner)); y1 = max(reg.y1, max(l.y1 for l in inner))
                fb = Block(pg.no, x0, y0, x1, y1, text, body, 0.0, len(inner), "F", "figure_text")
                figure_blocks[(pg.no, ri)] = fb
                page_blocks.append(fb)
        page_blocks.extend(pg.side_caps)
        page_blocks.sort(key=lambda b: (b.y0 if b.kind == "figure_text" else 0))  # 稳定排序占位：保持分段顺序
        blocks.extend(_order_with_figures(page_blocks, pg))
        for b in page_blocks:
            if b.heading_hint and REFERENCES_RE.match(b.text.strip()):
                refs_active = refs_seen = True
            elif b.heading_hint and refs_active and (APPENDIX_RE.search(b.text) or _appendix_head(b.text)):
                refs_active = False

    # 题注误分类和页底脚注都必须在组装/重排前修复：此时仍保留原始
    # Block.lines 和页面坐标，能把脚注从被粘连的正文中安全拆出来。
    _merge_adjacent_formula_blocks(blocks, body)
    _drop_detached_formula_fragments(blocks, body)
    _recover_bottom_footnotes(blocks, pages, body)
    _split_merged_numeric_footnotes(blocks, body)
    _repair_figure_caption_blocks(blocks, pages)
    _repair_table_footnotes(blocks, pages, body)
    _merge_visual_paragraph_continuations(blocks, body)
    try:
        return _assemble(doc, pages, blocks, body, meta_raw, toc, page_sizes, ocr_done, needs_ocr)
    finally:
        layout.HEADING_FONTS = frozenset()
        layout.LABEL_FONTS = frozenset()


_AUTHOR_YEAR_START = re.compile(r"^\s*(?:[A-Z][\w'’\-]+,\s+(?:[A-Z]\.[\s\-]*){1,3}|(?:[A-Z]\.[\s\-]*){1,3}[A-Z][\w'’\-]+,|[A-Z][\w'’\-]+\s[A-Z]{1,3}[,:]\s)")


_YEAR_ANY = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)|arxiv|doi|https?://|\bpp\.|\bvol\.", re.I)
_SCORE_LABEL = re.compile(r"\w\s*:\s*[01]\.\d{2,3}")


def _ref_unfinished(text: str) -> bool:
    """这一条参考文献是不是被截断了（折到下一页或下一栏）：没有以句号、DOI、网址、页码收尾。"""
    t = text.rstrip()
    return not t.endswith((".", ")")) and not layout._ENDS_WITH_LOCATOR.search(t)


def _looks_like_ref_start(text: str) -> bool:
    return bool(layout.REF_START_RE.match(text) or _AUTHOR_YEAR_START.match(text))


def _content_refs_start(pages: list["_Page"]) -> int | None:
    """整篇文档里找不到“References”标题时（有的版本把标题丢了），按内容判断参考文献从哪一页开始：
    后半部分里第一页，满是“Frome, A., Corrado, G.” / “[12] K. He” 这样起头的行，并且往后连续几页都是。"""
    n = len(pages)
    if n < 4 or any(REFERENCES_RE.match(l.text.strip()) for pg in pages for l in pg.lines if len(l.text.strip()) <= 20 and l.text.strip()[:1].isupper()):
        return None
    hits = {}
    for pg in pages:
        if pg.no < 0.45 * n:
            continue
        hits[pg.no] = sum(1 for l in pg.lines if _looks_like_ref_start(l.text))
    for no in sorted(hits):
        run = [hits.get(k, 0) for k in range(no, min(n, no + 2) + 1)]
        if hits[no] >= 8 and all(v >= 8 for v in run[:2]):
            return no
    return None


def _chartlike(text: str) -> bool:
    """图里的刻度/图例/轴名：一行里数字占一半以上，或者全是很短的词（“8 62 540 … Model scale (# parameters in billions)”）。"""
    toks = text.split()
    if len(toks) <= 6 and not text.rstrip().endswith((".", "。", ":", ";")):
        return True  # 轴名、图例、类别名这类很短的行（正文里的行都长得多，且以句号结尾）
    if len(toks) < 4:
        return False
    nums = sum(1 for t in toks if re.fullmatch(r"[\d.,%±+\-−≤≥<>]+", t))
    return nums / len(toks) >= 0.5


def _flag_chart_above_caption(pg: _Page) -> None:
    """矢量图的坐标轴文字常在图区域之外（图区域只圈到了其中一幅子图）：从图注往上，连续的“刻度行”也算图内文字，
    不然会被当成正文段落（“60 40 60 20 40 Human 20 50 …”）。遇到第一行不像刻度的正文就停。"""
    ordered = sorted(pg.lines, key=lambda l: l.y0)
    for i, cap in enumerate(ordered):
        # 正文里的“Figure 6 shows …”也满足编号正则，但不能把它当成
        # 图注锚点向上吞掉上一段末尾的短句/引用。统一使用已经具备
        # 冒号、分隔符、排版间距等判断的 caption 规则。
        if not layout.is_caption(cap.text):
            continue
        prev_y = cap.y0
        for ln in reversed(ordered[:i]):
            if ln.x1 < cap.x0 - 6 or ln.x0 > cap.x1 + 6:
                continue  # 图注只占一栏时，别的栏里的短行是正文，不是这张图的刻度
            if ln.in_figure:
                prev_y = min(prev_y, ln.y0)
                continue
            # 短标题（“4.5. Step-Level …”“C.1. Overview”）也可能位于
            # 表题/图注上方，不能因为词数少就当成坐标轴标签吞掉。
            # 标题一旦出现在这里，下面更高位置通常已经是正文，停止向上扫描。
            headingish = bool(ln.bold >= 0.55 or re.match(
                r"^\s*(?:\d+(?:\.\d+)*\.?|[A-Z](?:\.\d+)*\.?|[IVX]{1,5}\.)\s+[A-Z]",
                ln.text,
            ))
            if headingish:
                break
            if prev_y - ln.y1 > 30 or not _chartlike(ln.text):
                break
            ln.in_figure = True
            prev_y = ln.y0


def _figure_zones(regions: list[Region], page_area: float, gap: float = 30.0) -> list[Region]:
    """拼版的多面板图（一页里十几张小位图/矢量块挨在一起）：把相距不超过 gap 的区域连成一片，得到整幅图的外框。
    只认够大的：至少 3 块区域，或者占页面 25% 以上。"""
    n = len(regions)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            a, b = regions[i], regions[j]
            if max(a.x0 - b.x1, b.x0 - a.x1, 0.0) <= gap and max(a.y0 - b.y1, b.y0 - a.y1, 0.0) <= gap:
                parent[find(i)] = find(j)
    groups: dict[int, list[Region]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(regions[i])
    zones = []
    for g in groups.values():
        # 表格是独立的版面实体。表格与相邻的提示框/图形即使间距很小，
        # 也不能借“多区域拼图”的规则合成一个大视觉区；否则大视觉区
        # 会覆盖两侧正文，把正文续句误收进 figure_text。真正的多面板图
        # 不包含 table 区域，仍按原规则合并。
        if any(r.table for r in g):
            continue
        x0, y0, x1, y1 = min(r.x0 for r in g), min(r.y0 for r in g), max(r.x1 for r in g), max(r.y1 for r in g)
        if len(g) >= 3 or (x1 - x0) * (y1 - y0) >= 0.25 * page_area:
            zones.append(Region(x0, y0, x1, y1, "vector"))
    return zones


def _flag_figure_lines(pg: _Page, body: float) -> None:
    zones = _figure_zones(pg.regions, pg.native_w * pg.native_h) if len(pg.regions) >= 3 else []
    if zones:
        keep = pg.regions
        pg.regions = list(keep) + zones
        try:
            _flag_figure_lines_in(pg, body)
        finally:
            pg.regions = keep
        return
    _flag_figure_lines_in(pg, body)


_PANEL_CAPTION_RE = re.compile(
    r"(?i)^\s*(?P<label>(?:fig(?:ure)?\.?|table|algorithm|图|表|算法)\s*[A-Z]?\s*[\dA-Z一二三四五六七八九十]+)\s*[:：.|]"
)


def _add_captioned_text_panel_regions(pg: _Page) -> None:
    """把带有正式题注的矢量文本框登记为图/表区域。

    PDF 中的提示词模板、伪代码卡片和流程图经常是“填充矩形 + 文字”而
    不是 image/vector 绘图对象。它们会被 ``text_panel_boxes`` 识别为可
    读文本框，随后从规则视觉区域中移除；若框内又有 ``Figure N`` 题注，
    这会让整幅图在识别结果中消失。只有正式题注位于框内或紧贴框边时才
    补回区域，因此普通引用 Figure N 的正文不会触发。
    """
    if not pg.text_panels or not pg.lines:
        return
    for x0, y0, x1, y1 in pg.text_panels:
        caps = []
        for line in pg.lines:
            m = _PANEL_CAPTION_RE.match(line.text.strip())
            if not m:
                continue
            overlap = min(x1, line.x1) - max(x0, line.x0)
            vertical = min(y1, line.y1) - max(y0, line.y0)
            horizontal_enough = overlap >= 0.35 * min(max(1.0, x1 - x0), max(1.0, line.x1 - line.x0))
            # 圆角文本框的题注通常紧贴框外，字体基线和框边之间可能有
            # 15--20pt 的留白；正式 Figure/Table/Algorithm 前缀已经是很强
            # 的证据，因此允许一行左右的版面间距，避免漏掉附录里的图框。
            near_edge = y0 - 24 <= line.y0 <= y1 + 24 or y0 - 24 <= line.y1 <= y1 + 24
            if horizontal_enough and (vertical > 0 or near_edge):
                caps.append((m.group("label").lower(), line))
        if not caps:
            continue
        label = caps[0][0]
        is_table = label.startswith(("table", "表"))
        kind = "table" if is_table else ("algorithm" if label.startswith(("algorithm", "算法")) else "vector")
        candidate = Region(float(x0), float(y0), float(x1), float(y1), kind, table=is_table)
        if any(
            r.table == candidate.table
            and max(0.0, min(r.x1, candidate.x1) - max(r.x0, candidate.x0))
            * max(0.0, min(r.y1, candidate.y1) - max(r.y0, candidate.y0))
            >= 0.5 * min(r.area, candidate.area)
            for r in pg.regions
        ):
            continue
        pg.regions.append(candidate)


def _split_lines_by_visual_regions(pg: _Page) -> None:
    """把同一视觉行中混合的正文和图/表文字拆成独立行。

    有些单栏论文把图放在正文右侧，正文会绕图排版。此时页面并不是双栏，
    但 PDF 文字层仍可能把左侧正文和右侧图例放进同一个 line。若等到
    ``_flag_figure_lines`` 再按整行中心判断，图例会随正文进入同一个段落。
    只在一行确实同时包含区域内外文字、且不是题注/公式行时按字形所属的
    视觉区域拆分；普通正文折行和已经由版面模型标记的结构不受影响。
    """
    if pg.hinted or not pg.regions or not pg.lines:
        return
    out: list[Line] = []
    active_caption: tuple[float, int, float] | None = None
    ordered_lines = sorted(pg.lines, key=lambda line: (line.y0, line.x0))

    def caption_start(spans: list) -> tuple[int, int] | None:
        """返回一行中从哪个字形开始是紧贴视觉区域的正式题注。"""
        ordered = sorted(spans, key=lambda span: span.x0)
        for start in range(1, len(ordered)):
            tail = layout._line_from(ordered[start:]).text.strip()
            if not layout.is_caption(tail):
                continue
            x0 = ordered[start].x0
            y0 = min(span.y0 for span in ordered[start:])
            for ri, region in enumerate(pg.regions):
                if region.table:
                    continue
                horizontal = x0 <= region.x1 + 12 and ordered[start].x1 >= region.x0 - 12
                below = 0 <= y0 - region.y1 <= 72
                if horizontal and below:
                    return start, ri
        return None

    for ln in ordered_lines:
        if ln.region >= 0 or ln.role in ("caption", "formula") or layout.is_caption(ln.text) or len(ln.spans) < 2:
            out.append(ln)
            continue
        spans = sorted(ln.spans, key=lambda span: span.x0)
        cap = caption_start(spans)
        if cap is not None:
            start, ri = cap
            active_caption = (spans[start].x0, ri, ln.y1)
        caption_x0 = active_caption[0] if active_caption is not None else None
        caption_ri = active_caption[1] if active_caption is not None else -1
        caption_members: set[int] = set()
        if caption_x0 is not None:
            # 题注续行通常和题注首行保持同一列，且与左侧正文之间有
            # 明显空隙；连续的整宽正文行不能因此被截成题注。
            right_indices = [i for i, span in enumerate(spans) if span.x0 >= caption_x0 - 4]
            left_indices = [i for i in range(len(spans)) if i not in right_indices]
            if right_indices:
                first_right = min(right_indices)
                gap = spans[first_right].x0 - max((spans[i].x1 for i in left_indices), default=spans[first_right].x0)
                if not left_indices or gap >= max(4.0, 0.35 * max(1.0, ln.size)):
                    caption_members = set(right_indices)
                elif cap is not None:
                    # 题注首行即使没有留出完整栏沟，也以 caption 前缀为准。
                    caption_members = set(range(cap[0], len(spans)))
            if not caption_members and ln.y0 > active_caption[2] + 2:
                active_caption = None
                caption_x0 = None
                caption_ri = -1
        keys: list[int] = []
        for idx, sp in enumerate(spans):
            cx, cy = (sp.x0 + sp.x1) / 2, (sp.y0 + sp.y1) / 2
            key = caption_ri if idx in caption_members else next((i for i, r in enumerate(pg.regions) if r.contains_point(cx, cy)), -1)
            keys.append(key)
        if not any(k >= 0 for k in keys) or all(k < 0 for k in keys) or len(set(keys)) == 1:
            out.append(ln)
            continue
        # 按 x 顺序保留连续的区域内/区域外片段；一个正文行可能在图的
        # 左右两边都有文字，所以不能把所有区域外片段粗暴合成一行。
        spans = list(zip(spans, keys))
        runs: list[tuple[int, list]] = []
        for sp, key in spans:
            if not runs or runs[-1][0] != key:
                runs.append((key, [sp]))
            else:
                runs[-1][1].append(sp)
        for key, members in runs:
            if not members:
                continue
            piece = layout._line_from(members)
            piece.cls = "F" if key >= 0 else ln.cls
            piece.region = -1
            piece.role = "caption" if key == caption_ri and caption_ri >= 0 else ln.role
            piece.in_figure = key >= 0 and key != caption_ri
            out.append(piece)
    pg.lines = out


def _chartish_side_text(text: str) -> bool:
    """判断一行右侧文字是否更像图例/坐标标签，而不是正文续句。"""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t or len(t) > 90 or re.search(r"[.!?。！？]$", t):
        return False
    words = t.split()
    if len(words) > 12:
        return False
    # 图例常是名称、数字或单位的组合；普通正文右侧片段通常包含
    # 较长的连续句子，且不会在图注上方独立成短行。
    has_number = bool(re.search(r"\d|%|#|[±≤≥]", t))
    title_case = sum(1 for word in words if re.match(r"^[A-Z][A-Za-z0-9²³₋_-]*$", word))
    return has_number or title_case >= max(1, min(3, len(words) // 2))


def _looks_like_author_header_line(line: Line, page_height: float) -> bool:
    """保护首页作者行，避免被图表标签拆分器切到图内文字。

    双栏首页经常把作者名单横跨栏沟排在一行，而首页右侧恰好还有一张
    图。图表拆分器看到右半行的 ``Name1 Name2`` 会把它误判为图例；一旦
    进入 ``in_figure``，作者就会从题录和正文阅读流里消失。作者行有几个
    稳定的版面证据：靠近页首、加粗、含单位上标数字，并且能够被通用作者
    解析器识别为至少两个人名。这里不绑定具体论文或作者格式。
    """
    text = re.sub(r"\s+", " ", line.text or "").strip()
    if not text or line.y0 > 0.34 * max(1.0, page_height):
        return False
    if line.bold < 0.50 or not re.search(r"\d", text):
        return False
    if re.search(r"[.!?。！？]\s*$", text):
        return False
    return len(guess_authors([text])) >= 2


def _split_mixed_chart_lines(pg: _Page, body: float) -> None:
    """拆开“左侧正文 + 右侧图例/刻度”被 PDF 文字层合成的一行。

    绕图排版时，图例可能刚好落在正文行的右侧、又稍微超出图形区域。
    只按整行中心判断会把 ``... configura- LaMDA PaLM tion ...`` 这种
    图例塞进正文，随后又造成错误的段落边界。这里以正式题注为锚点，
    仅抽取题注同栏、题注上方的短图表标签；长的右侧正文不会触发。
    """
    if not pg.lines:
        return
    ordered = sorted(pg.lines, key=lambda line: (line.y0, line.x0))

    # Before looking for chart labels, recover a formal caption that was
    # physically written on the same baseline as the left-column paragraph.
    # Region detection cannot always see a chart made only from text/vector
    # marks, but the ``Figure/Table/Algorithm N:`` prefix is an unambiguous
    # visual anchor.  Split only a suffix with a real horizontal gap; a normal
    # sentence mentioning “Figure 4” has no such isolated suffix.
    caption_split_lines: list[Line] = []
    for ln in ordered:
        spans = sorted(ln.spans, key=lambda span: span.x0)
        split_at = None
        if not ln.in_figure and ln.role not in ("caption", "formula") and len(spans) >= 3:
            for start in range(1, len(spans) - 1):
                suffix = layout._line_from(spans[start:])
                if not layout.is_caption(suffix.text):
                    continue
                gap = spans[start].x0 - spans[start - 1].x1
                if gap >= max(6.0, 0.35 * max(body, ln.size)):
                    split_at = start
                    break
        if split_at is None:
            caption_split_lines.append(ln)
            continue
        left = layout._line_from(spans[:split_at])
        right = layout._line_from(spans[split_at:])
        left.cls, left.region, left.role, left.in_figure = ln.cls, -1, ln.role, False
        right.cls, right.region, right.role, right.in_figure = "F", -1, "caption", False
        caption_split_lines.extend((left, right))
    ordered = caption_split_lines
    captions = [
        line for line in ordered
        if line.role == "caption" or layout.is_caption(line.text)
    ]
    if not captions:
        pg.lines = ordered
        return

    out: list[Line] = []
    # ``ended`` prevents a caption's finished last line from absorbing the
    # next paragraph in the same column.  This happens frequently when a
    # two-column paper places the body immediately below a figure caption.
    active_caption: tuple[float, float, float, bool] | None = None
    for ln in ordered:
        # 作者名单与首页右侧图/图注经常落在同一条跨栏文字行里。先保留
        # 整条作者行，后续首部元数据逻辑会按姓名和单位编号拆分；不能把
        # 右半边姓名当作图例或坐标标签。
        if _looks_like_author_header_line(ln, pg.native_h):
            out.append(ln)
            continue
        # A caption can be a single right-column line after the gutter split;
        # it is still a caption even though it has fewer than three spans.  Keep
        # its following same-column lines as caption continuations so they do
        # not become ordinary paragraphs or get joined to the left column.
        if layout.is_caption(ln.text):
            ln.role = "caption"
            ln.region = -1
            ln.in_figure = False
            active_caption = (
                ln.x0,
                ln.x1,
                ln.y1,
                bool(re.search(r"[.!?。！？][\"”’)\]]?\s*$", ln.text.strip())),
            )
            out.append(ln)
            continue
        if active_caption is not None:
            cap_x0, cap_x1, cap_y1, cap_ended = active_caption
            mixed_spans = sorted(ln.spans, key=lambda span: span.x0)
            cap_right = [span for span in mixed_spans if span.x0 >= cap_x0 - 2]
            cap_left = [span for span in mixed_spans if span not in cap_right]
            if cap_left and cap_right and min(span.x0 for span in cap_right) - max(span.x1 for span in cap_left) >= max(4.0, 0.25 * body):
                left_line = layout._line_from(cap_left)
                left_line.cls, left_line.region, left_line.role, left_line.in_figure = ln.cls, -1, ln.role, False
                right_line = layout._line_from(cap_right)
                right_line.cls, right_line.region, right_line.role, right_line.in_figure = "F", -1, "caption", False
                active_caption = (
                    cap_x0,
                    max(cap_x1, right_line.x1),
                    right_line.y1,
                    bool(re.search(r"[.!?。！？][\"”’)\]]?\s*$", right_line.text.strip())),
                )
                out.extend((left_line, right_line))
                continue
            same_caption_column = abs(ln.x0 - cap_x0) <= max(8.0, 0.55 * body) and ln.x1 >= cap_x0 - 2
            if same_caption_column and not cap_ended and 0 <= ln.y0 - cap_y1 <= max(8.0, 1.8 * body):
                ln.role = "caption"
                ln.region = -1
                ln.in_figure = False
                active_caption = (
                    cap_x0,
                    max(cap_x1, ln.x1),
                    ln.y1,
                    bool(re.search(r"[.!?。！？][\"”’)\]]?\s*$", ln.text.strip())),
                )
                out.append(ln)
                continue
            if ln.y0 > cap_y1 + max(8.0, 2.4 * body) or cap_ended:
                active_caption = None
        if ln.in_figure or ln.role in ("caption", "formula") or len(ln.spans) < 2:
            out.append(ln)
            continue
        spans = sorted(ln.spans, key=lambda span: span.x0)
        chosen: tuple[Line, Line] | None = None
        for cap in captions:
            if cap is ln or ln.y0 > cap.y0 + 2:
                continue
            if cap.y0 - ln.y1 > max(32.0, 0.55 * pg.native_h):
                continue
            # 题注只占右侧时，左侧正文与右侧图例之间会有明显的栏沟。
            # 题注占整宽时不切普通正文，除非右侧确实落在一个视觉区域内。
            # The chart's left tick labels can touch the end of the body line
            # (or start a few points before the caption's first glyph).  Keep a
            # modest overlap allowance; the short/chartish-text check below
            # prevents ordinary sentence text from being treated as a label.
            right = [span for span in spans if span.x0 >= cap.x0 - 15 and span.x0 <= cap.x1 + 8]
            left = [span for span in spans if span not in right]
            if not left or not right:
                continue
            right_text = layout._line_from(right).text.strip()
            left_text = layout._line_from(left).text.strip()
            if len(left_text.split()) < 4 or not _chartish_side_text(right_text):
                continue
            gap = min(span.x0 for span in right) - max(span.x1 for span in left)
            if gap < -2.0:
                continue
            region_match = any(
                r.x0 - 8 <= min(span.x0 for span in right) <= r.x1 + 8
                and r.x0 - 8 <= max(span.x1 for span in right) <= r.x1 + 8
                and r.y0 - 24 <= ln.y1 <= r.y1 + 24
                for r in pg.regions
            )
            # 图例在区域外一行时，题注的同栏位置已经是足够强的证据；
            # 区域内则允许标签与题注之间有更大的竖直距离。
            # When the chart has no detectable drawing region, its caption may
            # be far below the axis labels.  The short-label test above is the
            # stronger signal here; keep only a page-height sanity limit rather
            # than rejecting labels merely because the caption is several rows
            # away.
            if not region_match and cap.y0 - ln.y1 > max(32.0, 0.85 * pg.native_h):
                continue
            left_line = layout._line_from(left)
            left_line.cls, left_line.region, left_line.role, left_line.in_figure = ln.cls, -1, ln.role, False
            right_line = layout._line_from(right)
            right_line.cls, right_line.region, right_line.role, right_line.in_figure = "F", -1, "", True
            chosen = (left_line, right_line)
            break
        if chosen is None:
            out.append(ln)
        else:
            out.extend(chosen)
    pg.lines = out


def _is_captioned_text_panel_region(pg: _Page, region: Region) -> bool:
    """判断区域是否是带正式题注的填充文本框。"""
    for x0, y0, x1, y1 in pg.text_panels:
        ix = max(0.0, min(region.x1, x1) - max(region.x0, x0))
        iy = max(0.0, min(region.y1, y1) - max(region.y0, y0))
        if ix * iy < 0.5 * min(region.area, max(1.0, (x1 - x0) * (y1 - y0))):
            continue
        for line in pg.lines:
            if not _PANEL_CAPTION_RE.match(line.text.strip()):
                continue
            overlap = min(x1, line.x1) - max(x0, line.x0)
            vertical = min(y1, line.y1) - max(y0, line.y0)
            horizontal_enough = overlap >= 0.35 * min(max(1.0, x1 - x0), max(1.0, line.x1 - line.x0))
            near_edge = y0 - 24 <= line.y0 <= y1 + 24 or y0 - 24 <= line.y1 <= y1 + 24
            if horizontal_enough and (vertical > 0 or near_edge):
                return True
    return False


def _flag_figure_lines_in(pg: _Page, body: float) -> None:
    _flag_chart_above_caption(pg)
    if not pg.regions:
        return
    total = sum(len(l.text) for l in pg.lines) or 1
    flagged = 0
    table_lines: set[int] = set()  # 三线表区域里的行：不受“短行”限制，也不参与下面“其实是正文页”的判断
    for ln in pg.lines:
        # 图/表题本身是正文流里的锚点，即使它落在图框边缘或与图框重叠，
        # 也不能被标成 figure_text，否则题目的下一行会变成孤立正文。
        if layout.is_caption(ln.text):
            continue
        cx, cy = (ln.x0 + ln.x1) / 2, (ln.y0 + ln.y1) / 2
        headingish = bool(ln.bold >= 0.55 or re.match(
            r"^\s*(?:\d+(?:\.\d+)*\.?|[A-Z](?:\.\d+)*\.?|[IVX]{1,5}\.)\s+[A-Z]",
            ln.text,
        ))
        if any(r.table and r.contains_point(cx, cy) for r in pg.regions):
            ln.in_figure = True
            table_lines.add(id(ln))
            continue
        inside = any(r.contains_point(cx, cy) for r in pg.regions)
        near = False
        if not inside and ln.size <= 1.15 * body and len(ln.text) <= 70 and len(ln.text.split()) <= 10 \
                and not layout.is_caption(ln.text) and not headingish:
            # 图框边缘外的一两行短图例/刻度可能仍属于图，但正文栏中紧贴
            # 图框上方的短句也很常见（尤其是图后接 Finding/小标题的版式）。
            # 只有图表式短标签，或明确不是句子的一行，才允许按“邻近图框”
            # 归入图内文字；以句号结束的普通正文不能仅凭距离被吞掉。
            near = any(
                r.x0 - 4 <= cx <= r.x1 + 4
                and (r.y0 - 16 <= cy <= r.y0 or r.y1 <= cy <= r.y1 + 18)
                for r in pg.regions
            ) and _chartlike(ln.text)
        if (inside and len(ln.text) <= 110 and len(ln.text.split()) <= 18) or near:
            ln.in_figure = True
            flagged += len(ln.text)
    flagged_lines = [l for l in pg.lines if l.in_figure and id(l) not in table_lines]
    avg = sum(len(l.text) for l in flagged_lines) / max(1, len(flagged_lines))
    if flagged / total > 0.6 and avg > 55:  # 被标成“图”的行平均很长：其实是带边框的正文页，别当图内文字
        for ln in pg.lines:
            if id(ln) not in table_lines:
                ln.in_figure = False
        # 填充文本框中的长提示词/示例答案也会满足“长行很多”的条件，
        # 但只要框内或框外紧贴着正式 Figure/Table/Algorithm 题注，它就是
        # 一个真实视觉实体，不能被“这是带边框正文页”的兜底规则删掉。
        pg.regions = [
            r for r in pg.regions
            if r.table or _is_captioned_text_panel_region(pg, r)
        ]


def _nearest_region(pg: _Page, ln: Line) -> Region | None:
    cx, cy = (ln.x0 + ln.x1) / 2, (ln.y0 + ln.y1) / 2
    best, best_d = None, 1e9
    for r in pg.regions:
        dx = max(r.x0 - cx, 0, cx - r.x1)
        dy = max(r.y0 - cy, 0, cy - r.y1)
        d = dx * dx + dy * dy
        if d < best_d:
            best, best_d = r, d
    return best


def _order_with_figures(page_blocks: list[Block], pg: _Page) -> list[Block]:
    """图内文字块按其区域在页面中的垂直位置，插入正文块序列。"""
    normal = [b for b in page_blocks if b.kind != "figure_text"]
    figs = [b for b in page_blocks if b.kind == "figure_text"]
    if not figs:
        return normal
    out: list[Block] = []
    pending = sorted(figs, key=lambda b: b.y0)
    for b in normal:
        while pending and pending[0].y0 <= b.y0 and b.col == "F":
            out.append(pending.pop(0))
        out.append(b)
    out.extend(pending)
    return out


# ---------------------------------------------------------------- 组装：标题、章节、段落、实体
def _heading_title(text: str) -> str:
    return repair_heading_spacing(re.sub(r"\s+", " ", text).strip().rstrip(".:："))


# PDF 的 small-caps 字体会把一个词拆成大小不同的字形片段，例如
# ``REAC T``、``RE ASONING``、``ACT ING``。标题中的真实短词/介词要保留，
# 只把两侧至少有一侧是很短的、且不构成常见独立词的片段合回去。
_HEADING_SHORT_WORDS = frozenset({
    "A", "AN", "AS", "AT", "BY", "FOR", "FROM", "IN", "IS", "OF", "ON", "OR", "TO", "THE", "UP",
    "AND", "AI", "LLM", "LLMS", "QA", "RL", "NLP", "MPC", "SAS", "MAS", "ER", "AR", "VR",
    "B", "C", "D", "E", "F", "G", "H", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
    "ACT",
})


def repair_heading_spacing(text: str) -> str:
    """合并标题中由 small-caps 字形边界造成的单词内空格。"""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return text
    # 题目/小节编号和标题首词之间的空格也会在 PDF 字形运行边界丢失。
    # 只对明确的编号前缀处理，避免把普通全大写单词（如 REACT）拆开。
    text = re.sub(r"^((?:[IVX]{1,5}\.)|(?:[A-Z](?:\.\d+)+)|(?:\d+(?:\.\d+)*\.?))(?=[A-Z])", r"\1 ", text)
    text = re.sub(
        r"^([A-H])(?=(?:EXPERIMENT|PROMPT|TRAJECT|MORE|APPENDIX|METHOD|RESULT|CONCLUSION|INTRODUCTION|BACKGROUND|ANALYSIS|DISCUSSION|ADDITIONAL|DATA|MODEL|SETUP|DETAIL))",
        r"\1 ", text,
    )
    # 用不可见分隔标记保护这个新增边界，避免后续 small-caps 合并器又把
    # ``GPT-3 EXPERIMENTS`` 当成同一个 token。
    split_marker = "\ue000"
    text = re.sub(r"(\d)([A-Z]{4,})", lambda m: f"{m.group(1)}{split_marker}{m.group(2)}", text)
    letters = re.sub(r"[^A-Za-z]", "", text)
    if len(letters) < 5 or sum(ch.isupper() for ch in letters) < 0.8 * len(letters):
        return text
    parts = text.split(" ")
    suffix_fragments = frozenset({
        "D", "ED", "ER", "EST", "ICAL", "ING", "ION", "ITY", "MENT", "NESS", "ORS", "S", "T",
    })

    def word(part: str) -> str:
        return re.sub(r"^[^A-Za-z]+|[^A-Za-z]+$", "", part)

    def can_merge(left: str, right: str) -> bool:
        """判断相邻 token 是否更像 small-caps 的一个词，而不是两个真实单词。

        采用带前瞻的合并：``SYNERGIZING RE ASONING`` 中不能把前一个
        正常单词和 ``RE`` 粘起来，但 ``RE`` 与后面的 ``ASONING`` 必须合并。
        ``REAC T:`` 则通过右 token 的标点确定 ``T`` 是词尾片段。
        """
        left_core = re.sub(r"[^A-Za-z]+$", "", left)
        right_core = re.sub(r"[^A-Za-z]+$", "", right)
        punctuation = set(".,:;!?–—-()[]")
        if any(ch not in punctuation for ch in left[len(left_core):]) or any(ch not in punctuation for ch in right[len(right_core):]):
            return False
        if re.search(r"[^A-Za-z]", left_core) or re.search(r"[^A-Za-z]", right_core):
            return False
        lword, rword = word(left), word(right)
        if not (
            lword and rword and lword.isascii() and rword.isascii()
            and lword.isalpha() and rword.isalpha()
            and lword.upper() == lword and rword.upper() == rword
        ):
            return False
        if lword in _HEADING_SHORT_WORDS or rword in _HEADING_SHORT_WORDS:
            if lword == "ACT" and rword in suffix_fragments:
                return True
            return False
        right_has_punctuation = right[len(rword):] != right if rword else False
        # ``REAC T:`` / ``ACT ING`` 这种明显的词尾碎片。
        if len(lword) >= 3 and len(rword) <= 3 and (right_has_punctuation or rword in suffix_fragments):
            return True
        # ``RE ASONING`` 这种词首碎片；不能把一个正常长词和它后面的
        # 短词先合并，调用方的前瞻会把这种情况留给下一对 token。
        if len(lword) <= 3 and len(rword) >= 4:
            return True
        if len(lword) <= 3 and len(rword) <= 3 and rword in suffix_fragments:
            return True
        return False

    out: list[str] = []
    i = 0
    while i < len(parts):
        part = parts[i]
        if i + 1 < len(parts):
            left_word, right_word = word(part), word(parts[i + 1])
            # ``SYNERGIZING RE ASONING``：短 token 后面还有长 token 时，
            # 先不要把它和前面的正常长词合并；下一轮会合并 RE+ASONING。
            if (
                len(left_word) >= 4 and len(right_word) <= 3
                and i + 2 < len(parts)
                and len(word(parts[i + 2])) >= 4
                and not (parts[i + 1][len(right_word):] if right_word else "")
            ):
                out.append(part)
                i += 1
                continue
            if can_merge(part, parts[i + 1]):
                out.append(part + parts[i + 1])
                i += 2
                continue
        out.append(part)
        i += 1
    return " ".join(out).replace(split_marker, " ")


def normalize_section_hierarchy(sections: list[ParsedSection]) -> None:
    """按显式数字编号恢复小节层级，避免 ``3.1`` 因混合字体被缩进成三级。"""
    for section in sections:
        section.title = repair_heading_spacing(section.title)
        depth, kind = _heading_level_numbered(section.title)
        if kind == "num" and depth:
            section.level = max(1, min(4, depth))


def collapse_duplicate_labeled_figures(figures: list[ParsedFigure]) -> None:
    """把同页同题注下的多个同名面板合并为一个复合图实体。

    子图仍保留在同一张原图裁剪中，题注、跳转和侧栏只出现一次；没有正式
    图注的无标签区域不参与合并，避免把独立图片误合并。
    """
    groups: dict[tuple, list[ParsedFigure]] = {}
    for figure in figures:
        if figure.kind not in ("figure", "table") or not figure.label or figure.caption_ord is None:
            continue
        key = (figure.page, figure.kind, re.sub(r"\s+", " ", figure.label).casefold(), figure.caption_ord)
        groups.setdefault(key, []).append(figure)
    remove: set[int] = set()
    for items in groups.values():
        if len(items) < 2:
            continue
        first = items[0]
        first.bbox = (
            min(item.bbox[0] for item in items), min(item.bbox[1] for item in items),
            max(item.bbox[2] for item in items), max(item.bbox[3] for item in items),
        )
        if first.inner_ord is None:
            first.inner_ord = next((item.inner_ord for item in items[1:] if item.inner_ord is not None), None)
        if first.grid is None:
            first.grid = next((item.grid for item in items[1:] if item.grid is not None), None)
        remove.update(id(item) for item in items[1:])
    if remove:
        figures[:] = [item for item in figures if id(item) not in remove]


def drop_table_caption_shadow_regions(figures: list[ParsedFigure], passages: list[ParsedPassage]) -> None:
    """删除表格题注下方被误检出的正文/文字区副本。

    少数双栏 PDF 会把“表格 + 表注”后面的正文文字一起包进一个视觉区域，
    结果是同一张表拥有正确的表格区域，同时又多出一个没有编号的 figure。只
    在已经存在同页、同列、表注上方的已编号表格时清理这个窄条件，避免误删
    正常的无题注图片或附录中的提示词面板。
    """
    by_ord = {p.ord: p for p in passages}
    labeled_tables = [f for f in figures if f.kind == "table" and f.label and f.caption_ord is not None]
    if not labeled_tables:
        return
    remove: set[int] = set()
    for shadow in figures:
        if shadow.label is not None or shadow.kind != "figure":
            continue
        for table in labeled_tables:
            if shadow.page != table.page:
                continue
            caption = by_ord.get(table.caption_ord)
            if caption is None:
                continue
            # 只处理“表格在上、表注在中、无编号文字区在下”的布局。
            if table.bbox[3] > caption.bbox[1] + 4 or shadow.bbox[1] < caption.bbox[3] - 2:
                continue
            gap = shadow.bbox[1] - caption.bbox[3]
            if gap < -2 or gap > 28:
                continue
            overlap = min(shadow.bbox[2], caption.bbox[2]) - max(shadow.bbox[0], caption.bbox[0])
            if overlap < 24:
                continue
            remove.add(id(shadow))
            break
    if remove:
        figures[:] = [item for item in figures if id(item) not in remove]


def _named(text: str) -> bool:
    low = re.sub(r"^[\dIVXA-Z]{1,5}[.\s]+", "", text.lower()).strip(" .:：")
    return low in KNOWN_SECTIONS or text.lower().strip(" .:：") in KNOWN_SECTIONS


def _heading_level_numbered(text: str) -> tuple[int, str]:
    m = NUM_HEADING_RE.match(text)
    if m:
        return m.group("num").count(".") + 1, "num"
    m = APPX_NUM_HEADING_RE.match(text)
    if m:
        return m.group("num").count(".") + 1, "num"
    if re.match(r"\s*(?:[一二三四五六七八九十百]+[、．]|第[一二三四五六七八九十百零\d]+[章节篇部分])", text):
        return 1, "cn"
    if re.match(r"\s*[（(][一二三四五六七八九十百]+[）)]", text):
        return 2, "cn"
    if ROMAN_HEADING_RE.match(text):
        return 1, "roman"
    if LETTER_HEADING_RE.match(text):
        return 2, "letter"
    return 0, ""


def _drop_repeated_headings(blocks: list[Block]) -> None:
    """同样的不带编号的“标题”在文档里出现两次以上（审稿意见里每位审稿人都有的 “Is the study design appropriate…?”、页眉小标签）：
    是模板化的栏目标签，不是章节。常见章节名、带编号的、参考文献标题不动。"""
    norm = lambda b: re.sub(r"\W+", " ", b.text.lower()).strip()  # noqa: E731
    cands = [b for b in blocks if b.heading_hint and b.kind == "paragraph" and not _heading_level_numbered(b.text.strip())[0]
             and not _named(b.text) and not REFERENCES_RE.match(b.text.strip()) and len(b.text.split()) >= 4]
    count = collections.Counter(norm(b) for b in cands)
    for b in cands:
        if count[norm(b)] >= 2:
            b.heading_hint = False


def _drop_table_header_hints(blocks: list[Block], body: float) -> None:
    """表头的格子（“TASK / PREVIOUS SOTA / INCREASE / (ABSOLUTE/ RELATIVE)”）是粗体的大写短词，一个个被当成了章节标题。
    真正的章节标题之间隔着整段正文；同一页上三个以上不带编号的大写短“标题”挤在不到 5 个字高的范围里，就是表头，撤掉标题标记。"""
    cands = [b for b in blocks if b.heading_hint and b.kind == "paragraph" and len(b.text.split()) <= 4
             and not _heading_level_numbered(b.text.strip())[0] and not _named(b.text) and not REFERENCES_RE.match(b.text.strip())]
    idx = {id(b): i for i, b in enumerate(blocks)}
    for i, b in enumerate(blocks):  # “Method”“Unit”这类常见章节名也会是表头：后面紧跟带数字的数据行就不是标题
        if b.heading_hint and b.kind == "paragraph" and len(b.text.split()) <= 2 and not _heading_level_numbered(b.text.strip())[0] and i + 1 < len(blocks) \
                and not REFERENCES_RE.match(b.text.strip()) and not re.search(r"(?i)availability|acknowledg|appendix|bibliograph|contribution|competing|funding|declaration", b.text):
            j = i + 1
            while j + 1 < len(blocks) and j < i + 4 and len(blocks[j].text.split()) <= 2 and blocks[j].page == b.page:
                j += 1  # 隔着别的表头格子（“Type”“Error”）
            n = blocks[j]
            toks = n.text.split()
            if n.page == b.page and n.kind in ("paragraph", "figure_text") and b.size <= body * 1.15 and len(toks) >= 3:
                datalike = sum(1 for t in toks if re.search(r"\d", t)) >= 0.12 * len(toks)
                # 数字不多的表格（只有方法名和引用）：后面几块之内跟着“Table N”图注，数据块里也没有成句的句号
                near_cap = any(x.page == b.page and x.kind == "caption" and re.match(r"\s*Table\s+\w+", x.text) for x in blocks[j:j + 10])
                if datalike or (near_cap and not re.search(r"[a-z]{3,}[.!?]\s+[A-Z]", n.text)):
                    b.heading_hint = False
    for b in cands:
        near = [o for o in cands if o.page == b.page and abs(o.y0 - b.y0) <= 5 * max(b.size, body)]
        if len(near) >= 3:
            b.heading_hint = False
            continue
        # 表头只有一两个格子（“Method”“Training Set Test Set”）：紧跟在后面的是挤成一团的数字（表格的数据行），也不是标题
        nxt = blocks[idx[id(b)] + 1] if idx[id(b)] + 1 < len(blocks) else None
        if nxt is not None and nxt.page == b.page and nxt.kind in ("paragraph", "figure_text") and nxt.nlines >= 3:
            toks = nxt.text.split()
            nums = sum(1 for t in toks if re.fullmatch(r"[\d.,%±()+\-–−/]+", t))
            if len(toks) >= 12 and nums >= 0.35 * len(toks):
                b.heading_hint = False
                continue
        # 正文字号的短粗体行，后面不是成段的文字而是带数字的数据行（“Method Error %”后面跟“… 36.7 … 2011) …”）：表头
        if nxt is not None and nxt.page == b.page and nxt.kind in ("paragraph", "figure_text") and b.size <= body * 1.15 and len(b.text.split()) <= 6:
            toks = nxt.text.split()
            digits = sum(1 for t in toks if re.search(r"\d", t))
            if len(toks) >= 3 and digits >= 0.2 * len(toks):
                b.heading_hint = False


def _prose_like(text: str) -> bool:
    """像成段的英文句子：至少 6 个 3 个字母以上的小写词，数字词不占大头（面板里的 “00 - - + +”“10 5” 不算）。"""
    words = re.findall(r"[a-z]{3,}", text)
    toks = text.split()
    nums = sum(1 for t in toks if re.fullmatch(r"[-+−]?[\d.,%]+", t))
    return len(words) >= 6 and nums <= 0.3 * max(1, len(toks))


def _sentence_like(text: str) -> bool:
    t = text.strip()
    return bool(re.match(r"[A-Z][a-z]+", t)) and t.endswith((".", "!", "?")) and len(re.findall(r"[a-z]{2,}", t)) >= 1


def _demote_panel_labels(blocks: list[Block], body: float = 10.0) -> None:
    """图里的面板标签（“FKS2”“A FKS2”“15 Spo11 oligos”）是粗体/大字号的短行，被认成了标题。真正的小节标题后面紧跟成段的正文，
    面板标签后面跟的是另一个标签或几个数字。不带编号、不是常见章节名的“标题”，紧跟着的块又是一小段非句子的碎片（≤120 个字符）：撤掉标题标记。"""
    merged: set[int] = set()
    for i, b in enumerate(blocks):
        if not b.heading_hint or b.kind != "paragraph" or _named(b.text) or REFERENCES_RE.match(b.text.strip()):
            continue
        if (b.lines and layout.LABEL_FONTS and layout.line_font(b.lines[0]) in layout.LABEL_FONTS
                and not re.match(r"\s*(?:[IVX]{1,5}|[A-Z]|\d{1,2}(?:\.\d{1,2})*)\.\s+[A-Z]", b.text)):  # “I. INTRODUCTION”这样带点的编号标题，哪怕标题字体也被误认成标签字体（revtex）
            b.heading_hint = False  # 面板标签字体排的行（“15 Spo11 oligos”）：哪怕带着编号也不是标题
            continue
        if _heading_level_numbered(b.text.strip())[0] or i + 1 >= len(blocks):
            continue
        nxt = blocks[i + 1]
        if nxt.page == b.page and nxt.kind == "paragraph" and nxt.text[:1].islower() and not b.text.rstrip().endswith((":", ".")) and b.nlines <= 2 and len(b.text.split()) >= 5 and abs(b.size - nxt.size) < 0.3 and b.size <= body * 1.15:
            b.heading_hint = False  # 后面接着小写开头的续句：这一行是折行的正文（摘要里一段粗体），不是标题
            if nxt.col == b.col and b.size <= body * 1.1 and not nxt.heading_hint and 0 <= nxt.y0 - b.y1 < 1.5 * max(b.size, 1.0):  # 紧挨着：并回续句（首行缩进导致切成了两块）
                nxt.text = b.text.rstrip() + " " + nxt.text.lstrip()
                nxt.lines = list(b.lines or []) + list(nxt.lines or [])
                nxt.nlines = len(nxt.lines)
                nxt.x0, nxt.y0 = min(nxt.x0, b.x0), min(nxt.y0, b.y0)
                merged.add(id(b))
            continue
        if len(b.text) <= 20 and nxt.page == b.page and nxt.kind in ("paragraph", "figure_text") and not nxt.heading_hint and len(nxt.text) <= 120 and not _prose_like(nxt.text) and not _sentence_like(nxt.text):
            b.heading_hint = False
    if merged:
        blocks[:] = [x for x in blocks if id(x) not in merged]


def _merge_wrapped_headings(blocks: list[Block], front_ids: set[int], title_ids: set[int]) -> list[Block]:
    """折成两行的章节标题（“3 Normalization via Mini-Batch / Statistics”）：两行各自被认成标题，章节就多出半条。
    同页同栏、字号字重相同、紧挨着（行距之内）、第二行不是新编号开头的标题行，并回上一行。"""
    # 多行标题（Cell 的三行小节标题）：最后一行被认成标题，前面整宽的行因为宽度超过“短标题”的限制没被认成。
    # 标题字体里紧挨在标题行上面、同栏同字号的行，也是这个标题的一部分
    if layout.HEADING_FONTS:
        for i in range(len(blocks) - 1, 0, -1):
            b, a = blocks[i], blocks[i - 1]
            if (
                b.heading_hint and not a.heading_hint and a.kind == b.kind == "paragraph" and a.lines and b.lines
                and id(a) not in front_ids and id(b) not in front_ids and id(a) not in title_ids and id(b) not in title_ids
                and layout.line_font(a.lines[0]) in layout.HEADING_FONTS and layout.line_font(b.lines[0]) in layout.HEADING_FONTS
                and a.page == b.page and a.col == b.col and a.nlines <= 2 and abs(a.size - b.size) < 0.4
                and -0.5 * a.size < b.y0 - a.y1 < 0.5 * a.size and not a.text.rstrip().endswith((".", ":", "?", ","))
            ):
                a.heading_hint = True
    out: list[Block] = []
    for b in blocks:
        a = out[-1] if out else None
        allcaps_tail = bool(
            b.nlines == 1
            and len(b.text.split()) <= 4
            and re.fullmatch(r"[A-Z0-9][A-Z0-9 .&+\-!?]*", b.text.strip())
        )
        if (
            a is not None and a.heading_hint and a.kind == b.kind == "paragraph"
            and (
                b.heading_hint
                or (b.nlines == 1 and len(b.text.split()) <= 4 and b.text[:1].islower())
                or allcaps_tail
            )  # 折行标题的末词（“…damage after / transplantation”）或全大写末行不一定被认成标题
            and id(a) not in front_ids and id(b) not in front_ids and id(a) not in title_ids and id(b) not in title_ids
            # PDF 文字层偶尔把一条跨栏标题的首行标成整宽 F、末行标成左/右栏。
            # 只有短的全大写末行允许跨这个列标记合并；普通正文仍必须同栏。
            and a.page == b.page
            and (a.col == b.col or (allcaps_tail and a.col == "F" and b.col in {"L", "R"}))
            and a.nlines <= 2 and abs(a.size - b.size) < 0.4
            and (abs(a.bold - b.bold) < 0.2 or allcaps_tail)
            and -0.5 * a.size < b.y0 - a.y1 < 0.5 * a.size and b.y0 > a.y0 + 0.5 * a.size and not layout.NUMBERED_HEAD_RE.match(b.text)
            and not a.text.rstrip().endswith((".", ":", "?")) and abs(a.x0 - b.x0) < 2 * a.size + 40
        ):
            a.text = a.text.rstrip() + " " + b.text.lstrip()
            a.lines = list(a.lines or []) + list(b.lines or [])
            a.nlines += b.nlines
            a.y1 = max(a.y1, b.y1)
            a.x0, a.x1 = min(a.x0, b.x0), max(a.x1, b.x1)
            continue
        out.append(b)
    return out


def _cjk_cont(head: str, tail: str) -> bool:
    """中文句子跨页被切开：上一页以汉字结尾（没有句号），下一页以汉字开头，且不是新的编号条目/标题。"""
    return bool(re.search(r"[一-鿿]$", head.rstrip()) and re.match(r"\s*[一-鿿“‘]", tail)
                and not layout.CN_HEAD_RE.match(tail) and not re.match(r"\s*\d+[.．、]", tail))


def _join_cross_page(blocks: list[Block], skip: set[int]) -> list[Block]:
    """跨页的段落：上一页最后一个段落没写完（不以句号等结尾），下一页第一块是小写开头的正文，它就是接着上一页的，并成一个段落。
    只处理紧挨着的两块（中间没有图、图注、标题），页码相邻，都是普通正文。"""
    out: list[Block] = []
    for b in blocks:
        a = out[-1] if out else None
        if (
            a is not None and a.kind == b.kind == "paragraph" and b.page == a.page + 1 and id(a) not in skip and id(b) not in skip
            and not a.heading_hint and not b.heading_hint and not a.run_in and not b.run_in and not b.role == "heading"
            and not a.text.rstrip().endswith(layout.TERMINAL)
            and (b.text[:1].islower() or _cjk_cont(a.text, b.text) or b.role == "orphan_caption")
            and not a.ref_page and not b.ref_page
            and abs(a.size - b.size) < 0.9 and len(a.text) >= 8
        ):
            head = a.text.rstrip()
            last = head.split(" ")[-1]
            if _cjk_cont(head, b.text):
                a.text = head + b.text.lstrip()  # 中文不加空格
            elif head.endswith("-") and len(head) > 1 and head[-2].isalpha():
                head = head if "-" in last[:-1] else head[:-1] + layout.SOFT_HYPHEN
                a.text = head + b.text.lstrip()
            else:
                a.text = head + " " + b.text.lstrip()
            if a.preserve_lines and b.preserve_lines:
                a.lines = list(a.lines or []) + list(b.lines or [])
                a.nlines = len(a.lines)
                a.text = layout.with_line_breaks(a)
            a.cont = list(a.cont) + [b]
            a.nlines += b.nlines
            continue
        out.append(b)
    return out


_FIGURE_CAPTION_HEAD = re.compile(r"(?i)^\s*(?:fig(?:ure)?\.?|图)\s*[A-Z]?\d+[A-Za-z]?\s*[.:：|]")
_FIGURE_BODY_SENTENCE = re.compile(
    r"(?i)^\s*(?:we|i)\s+(?:found|find|show|present|observe|observed|also\s+show|also\s+observe|conduct)|"
    r"\s*(?:note\s+that|as\s+(?:shown|described|discussed|expected))\b"
)


def _repair_figure_caption_blocks(blocks: list[Block], pages: list[_Page]) -> None:
    """修复图注被图内区域切开的两类通用版面问题。

    PDF 文字层有时把同一条图注拆成“Fig. 6. 第一行 + 图内文字块的后几行”，
    或把跨页正文中“...results in Fig. 8.”的句子误标成 caption。前者会让
    图注缺半句、公式/标签跑到 figure_text；后者会凭空生成一个不存在的图。
    这里只依赖图注编号、同栏几何关系和句子形态，不依赖具体论文内容。
    """
    page_by_no = {p.no: p for p in pages}

    # 文字层有时把“题注块 + 题注下面第一段正文”合成一个连续块。若题注
    # 已经在某一行结束句子，而下一行却以小写开头，说明下一行是上一页/上
    # 一栏正文的续句，不是题注续行。按行拆开后，题注保留原样，正文交给
    # 后续跨页/跨栏合并逻辑；不依赖 Figure 号或具体论文措辞。
    caption_head_for_split = re.compile(
        r"(?i)^\s*(?:fig(?:ure)?\.?|table|algorithm|图|表|算法)\s*[A-Z]?\s*[IVX\d一二三四五六七八九十]+"
    )
    split_blocks: list[Block] = []
    for b in blocks:
        if b.kind != "caption" or not caption_head_for_split.match(b.text.strip()) or len(b.lines or []) < 2:
            split_blocks.append(b)
            continue
        # 双栏/并排对象的题注续行可能与左侧表格脚注落在同一条 PDF
        # 基线：题注首行在右侧，下一行却同时包含左侧的 ``a ...`` 脚注。
        # 先按题注首行的 x 坐标把左右文字拆开，不能让脚注拼进 Figure
        # 题注，也不能把题注的右半句丢掉。
        first_caption_line = next(
            (ln for ln in b.lines if caption_head_for_split.match(ln.text.strip())), None
        )
        if first_caption_line is not None and first_caption_line.spans:
            caption_x0 = min(s.x0 for s in first_caption_line.spans if s.text.strip())
            left_lines: list = []
            right_lines: list = []
            mixed = False
            for ln in b.lines:
                left = [s for s in ln.spans if s.x1 <= caption_x0 - 2.0]
                right = [s for s in ln.spans if s.x0 >= caption_x0 - 2.0]
                if left and right:
                    mixed = True
                if left:
                    left_ln = layout._line_from(left)
                    left_ln.cls, left_ln.role, left_ln.in_figure = "L", "", False
                    left_lines.append(left_ln)
                if right:
                    right_ln = layout._line_from(right)
                    right_ln.cls, right_ln.role, right_ln.in_figure = "R", b.role, False
                    right_lines.append(right_ln)
            if mixed and right_lines:
                if left_lines:
                    left_block = layout._make_block(left_lines, b.page, b.size)
                    left_block.kind, left_block.role = "paragraph", b.role
                    left_block.heading_hint = b.heading_hint
                    left_block.ref_page = b.ref_page
                    split_blocks.append(left_block)
                right_block = layout._make_block(right_lines, b.page, b.size)
                right_block.kind, right_block.role = "caption", b.role
                right_block.heading_hint = b.heading_hint
                right_block.ref_page = b.ref_page
                split_blocks.append(right_block)
                continue
        split_at = None
        for idx in range(1, len(b.lines)):
            prev_text = b.lines[idx - 1].text.rstrip()
            next_text = b.lines[idx].text.lstrip()
            if prev_text.endswith((".", "。", "!", "！", "?", "？")) and next_text[:1].islower():
                split_at = idx
                break
        if split_at is None:
            split_blocks.append(b)
            continue
        left = layout._make_block(list(b.lines[:split_at]), b.page, b.size)
        right = layout._make_block(list(b.lines[split_at:]), b.page, b.size)
        left.kind, left.role = "caption", b.role
        right.kind, right.role = "paragraph", b.role
        for part in (left, right):
            part.heading_hint = b.heading_hint
            part.ref_page = b.ref_page
            part.preserve_lines = b.preserve_lines
        split_blocks.extend((left, right))
    blocks[:] = split_blocks

    # 正文引用有时正好从行首开始：``Figure 3. We found ...`` 或
    # ``Figure 8. Note that ...``。它们虽然带编号，却不是题注；如果保留
    # 为 caption，后续图实体会错误借用附近的图/提示框，造成重复图注和
    # 段落错位。只按“编号后的正文叙述开头”判断，不依赖具体图号或论文。
    for b in blocks:
        if b.kind != "caption" or not _FIGURE_CAPTION_HEAD.match(b.text.strip()):
            continue
        tail = _FIGURE_CAPTION_HEAD.sub("", b.text.strip(), count=1)
        if _FIGURE_BODY_SENTENCE.match(tail):
            b.kind = "paragraph"
            b.role = "orphan_caption"

    # 先处理双栏中“左栏正文 + 右栏图注续行”被合成一条 F 行的情况。
    # 这类块的右半部分与题注同栏、且紧跟题注下方；左半部分必须留在正文。
    caption_head = re.compile(r"(?i)^\s*(?:fig(?:ure)?\.?|table|algorithm|图|表|算法)\s*[A-Z]?\s*[IVX\d一二三四五六七八九十]+")
    valid_caps = [b for b in blocks if b.kind == "caption" and caption_head.match(b.text.strip())]
    replacements: dict[int, Block | None] = {}

    def caption_prefix(text: str) -> tuple[str, str]:
        """取图注被截断后紧接的第一句，避免把后面的正文一并吸入题注。"""
        m = re.search(r"(?<=[.!?。！？])\s+", text)
        if m:
            return text[:m.start()].rstrip(), text[m.end():].lstrip()
        return text.strip(), ""

    for cap in valid_caps:
        initial_terminal = cap.text.rstrip().endswith((".", "。", "!", "！", "?", "？"))
        extended = False
        for b in blocks:
            if b is cap or id(b) in replacements or b.page != cap.page or b.kind != "paragraph":
                continue
            # 题注的普通续行应当紧贴上一行；放宽到整段高度会把下方
            # 正文首行（常见于另一栏图注旁边）误吸进题注。图内文字
            # 续行另由后面的 figure_text 分支按句子形态处理。
            if b.y0 < cap.y1 - 2.0 or b.y0 > cap.y1 + 32.0:
                continue
            # 已经完整结束的题注后面通常就是正文；只有题注本身原先
            # 以连字符/截断形式结束时，才允许继续吸收后续续行。
            if initial_terminal and not extended:
                continue
            # 题注续行必须在同一栏，或是一个横跨栏沟的混合行。
            if b.x0 >= cap.x0 - 8.0 and b.x1 <= cap.x1 + 8.0:
                piece, rest = caption_prefix(b.text)
                cap.text = f"{cap.text.rstrip()} {piece}".strip()
                cap.lines = list(cap.lines or []) + list(b.lines or [])
                cap.nlines = len(cap.lines)
                extended = True
                if rest:
                    remainder = layout.Block(b.page, b.x0, b.y0, b.x1, b.y1, rest, b.size, b.bold,
                                             b.nlines, b.col, "paragraph", lines=list(b.lines or []))
                    remainder.role = b.role
                    remainder.heading_hint = b.heading_hint
                    remainder.ref_page = b.ref_page
                    replacements[id(b)] = remainder
                else:
                    replacements[id(b)] = None
                continue
            if not (b.x0 < cap.x0 - 8.0 and b.x1 > cap.x0 + 8.0) or not b.lines:
                continue
            left_lines: list = []
            right_text: list[str] = []
            caption_done = False
            for ln in b.lines:
                if caption_done:
                    nl = layout._line_from(list(ln.spans))
                    nl.cls, nl.region, nl.role, nl.in_figure = "L", ln.region, ln.role, ln.in_figure
                    left_lines.append(nl)
                    continue
                left = [s for s in ln.spans if s.x1 <= cap.x0 - 2.0]
                right = [s for s in ln.spans if s.x0 >= cap.x0 - 2.0]
                if left and right:
                    if right_text:
                        right_text.append(" ")
                    right_line_text = layout._line_from(right).text
                    right_text.append(right_line_text)
                    if right_line_text.rstrip().endswith((".", "。", "!", "！", "?", "？")):
                        caption_done = True
                    if left:
                        nl = layout._line_from(left)
                        nl.cls, nl.region, nl.role, nl.in_figure = "L", ln.region, ln.role, ln.in_figure
                        left_lines.append(nl)
                elif left:
                    nl = layout._line_from(left)
                    nl.cls, nl.region, nl.role, nl.in_figure = "L", ln.region, ln.role, ln.in_figure
                    left_lines.append(nl)
                elif right:
                    if right_text:
                        right_text.append(" ")
                    right_line_text = layout._line_from(right).text
                    right_text.append(right_line_text)
                    if right_line_text.rstrip().endswith((".", "。", "!", "！", "?", "？")):
                        caption_done = True
            if not right_text:
                continue
            cap.text = f"{cap.text.rstrip()} {' '.join(right_text).strip()}".strip()
            cap.lines = list(cap.lines or [])
            cap.nlines = len(cap.lines)
            extended = True
            if left_lines:
                left_block = layout._make_block(left_lines, b.page, b.size)
                left_block.kind = "paragraph"
                left_block.role = b.role
                left_block.heading_hint = b.heading_hint
                left_block.ref_page = b.ref_page
                replacements[id(b)] = left_block
            else:
                replacements[id(b)] = None
    if replacements:
        blocks[:] = [replacement for b in blocks
                      for replacement in ([replacements[id(b)]] if id(b) in replacements and replacements[id(b)] is not None else ([] if id(b) in replacements else [b]))]

    # 版面模型有时把图中卡片、图例或坐标轴文字标成 caption。它们没有
    # “Figure/Table/Algorithm N”题头，绝不能在正文里显示成一条新的图注。
    # 真正的无编号题注在通用论文版式中并不存在；表格脚注也会保留在
    # 表格实体的原图/结构化数据中，因此这里统一降为 figure_text。
    for b in blocks:
        if b.kind == "caption" and not caption_head.match(b.text.strip()):
            b.kind = "figure_text"
            b.role = "figure_text"

    # 没有同页非表格图区域支撑的 Fig/Figure 图注，很可能只是正文在页顶
    # 被拆出来的“引用 Figure N”句子。降回正文后，后面的跨页段落合并逻辑
    # 会把它接回原段落；真正的图注仍有图区域作为锚点。
    for b in blocks:
        if b.kind != "caption" or not _FIGURE_CAPTION_HEAD.match(b.text.strip()):
            continue
        pg = page_by_no.get(b.page)
        # 没有检测到图区域时不能据此否定题注：合成/矢量图、低分辨率
        # PDF 可能只有题注文字层而没有可用的图框。只有页面确实存在
        # 非表格区域、但题注没有靠近任何区域时，才把它视为正文误切块。
        if pg is None:
            continue
        # 真实页面对象有 native_h；没有版面区域时保留真实 PDF 的矢量/合成
        # 题注，但测试/外部调用传入的最小页面对象仍按“无图锚点”处理，
        # 以免把正文中的孤立 ``Fig. N.`` 当成真实图注。
        if not pg.regions:
            if not hasattr(pg, "native_h") or (
                b.y0 < 0.18 * pg.native_h and len(b.text.split()) >= 5
            ):
                b.kind = "paragraph"
                b.role = "orphan_caption"
            continue
        if any(not r.table for r in pg.regions):
            continue
        supported = False
        for r in pg.regions:
            if r.table:
                continue
            overlap = min(b.x1, r.x1) - max(b.x0, r.x0)
            if overlap < 0.35 * min(max(1.0, b.width), max(1.0, r.x1 - r.x0)):
                continue
            gap = min(abs(b.y0 - r.y1), abs(r.y0 - b.y1))
            if gap <= 110:
                supported = True
                break
        if not supported:
            b.kind = "paragraph"
            b.role = "orphan_caption"

    # 同栏、同页、足够长且像完整句子的 figure_text，优先并回最近的图注。
    # 小写续行优先接到未完句；只有一个同栏候选时，大写续句也归回图注。
    captions = [b for b in blocks if b.kind == "caption" and _FIGURE_CAPTION_HEAD.match(b.text.strip())]
    removed: set[int] = set()
    for ft in blocks:
        ft_text = ft.text.strip()
        # 一个误检测的大区域可能把脚注、下一段正文和图注续行压成一
        # 个 figure_text 块。它不可能是题注续句；若允许吸收，会把整页
        # 正文挂到一张图下面。真实题注续行通常只有少数几行并且高度有限。
        if ft.nlines > 8 or ft.y1 - ft.y0 > 140.0 or len(ft_text) > 700:
            continue
        # 图下方的 Finding/Takeaway/Observation 卡片是独立的视觉对象，
        # 即使它与题注同栏、同样以完整句子结尾，也不能被当作题注续行。
        # 这类卡片标签在不同论文中名称会变化，因此只按通用标签形态
        # 排除，不绑定具体文章或编号。
        if re.match(r"(?i)^(?:finding|key\s+finding|takeaway|observation|insight)\s*\d*\s*[:：.]", ft_text):
            continue
        starts_lower = ft_text[:1].islower()
        looks_like_continuation = _sentence_like(ft_text) or (
            starts_lower and ft_text.endswith((".", "!", "?", "。", "！", "？"))
            and len(re.findall(r"[A-Za-z]{2,}", ft_text)) >= 4
        )
        if ft.kind != "figure_text" or len(ft_text) < 28 or not looks_like_continuation:
            continue
        candidates: list[tuple[float, Block]] = []
        starts_lower = ft_text[:1].islower()
        for cap in captions:
            if cap.page != ft.page:
                continue
            # 图内文字大多位于题注上方；它不能因为同栏/同宽就被
            # 拼进题注。通常只接受题注下方紧邻的文字块；但某些双栏
            # PDF 会把“图注的续行”错误放进图区域文字块，续行的 bbox
            # 因而会与图注上下重叠。只有在题注本身尚未结束、续行以
            # 小写开头且文本形态像自然语言时，才允许这个受限例外。
            cap_terminal = cap.text.rstrip().endswith((".", "!", "?", "。", "！", "？"))
            overlap_caption_continuation = (
                ft.y0 < cap.y1 - 2.0
                and not cap_terminal
                and starts_lower
            )
            # 图区域 bbox 有时把题注最后一行也包进去；若文字块跨过题注
            # 的整行、以大写开头且本身是完整自然语言句子，它是题注的
            # 后续说明，而不是图内坐标/图例。真正的图内文字通常在题注
            # 之前结束，因而不会满足这个“跨过题注基线”的条件。
            overlapping_upper_continuation = (
                ft.y0 < cap.y0
                and ft.y1 >= cap.y1 - 2.0
                and not starts_lower
                and cap_terminal
            )
            if ft.y0 < cap.y1 - 2.0 and not (overlap_caption_continuation or overlapping_upper_continuation):
                continue
            overlap = min(cap.x1, ft.x1) - max(cap.x0, ft.x0)
            if overlap < 0.55 * min(max(1.0, cap.width), max(1.0, ft.width)):
                continue
            score = overlap / max(1.0, min(cap.width, ft.width))
            if starts_lower:
                score += 4.0 if not cap_terminal else -4.0
            else:
                score += 0.8
            score -= min(1.0, abs(ft.y0 - cap.y1) / 300.0)
            candidates.append((score, cap))
        if not candidates:
            continue
        score, cap = max(candidates, key=lambda item: item[0])
        if score < 0.35:
            continue
        cap.text = f"{cap.text.rstrip()} {ft.text.lstrip()}".strip()
        cap.lines = list(cap.lines or []) + list(ft.lines or [])
        cap.nlines = len(cap.lines)
        # figure_text 的 bbox 常覆盖整张图，不能把它的 y 范围并入图注 bbox，
        # 否则后续图注-图区域关联会失效。保留图注原始几何框，只合并文字/行。
        removed.add(id(ft))
    if removed:
        blocks[:] = [b for b in blocks if id(b) not in removed]

def _recover_bottom_footnotes(blocks: list[Block], pages: list[_Page], body: float) -> None:
    """把页底编号网址/注释从正文块中拆出来。

    一些 IEEE/ACL PDF 的文字层把脚注直接接在上一段最后一行，导致正文
    变成“... Next, 3We tested ...”，或者把独立的 ``1https://...`` 当普通
    段落。只在页底、以编号开头并且像脚注的文本上处理，避免误伤正文中的
    普通数字和参考文献。
    """
    page_by_no = {p.no: p for p in pages}
    foot_head = re.compile(r"^\s*\d{1,2}\s*(?=(?:https?://|www\.|[A-Z][a-z]))")
    foot_any = re.compile(r"(?<![A-Za-z0-9])(?P<num>\d{1,2})\s*(?=(?:https?://|www\.|[A-Z][a-z]))")
    out: list[Block] = []
    for b in blocks:
        pg = page_by_no.get(b.page)
        if pg is None or b.kind != "paragraph" or b.ref_page or b.y0 < 0.80 * pg.native_h:
            out.append(b)
            continue
        lines = list(b.lines or [])
        split_at = next((i for i, ln in enumerate(lines)
                         if ln.y0 >= 0.86 * pg.native_h and foot_head.match(ln.text.strip())), None)
        if split_at is not None and split_at > 0:
            main = layout._make_block(lines[:split_at], b.page, body)
            main.heading_hint = b.heading_hint
            main.ref_page = b.ref_page
            main.preserve_lines = b.preserve_lines
            foot = layout._make_block(lines[split_at:], b.page, body)
            foot.kind = "footnote"
            foot.role = "footnote"
            foot.preserve_lines = b.preserve_lines
            out.extend((main, foot))
            continue
        # 文字层也可能把正文最后一行和脚注首行合成同一个 block：
        # ``... Next, 3We tested ...``。这种情况下没有独立的 Line，
        # 但页底位置和“编号+大写单词/网址”的组合仍是可靠证据。
        inline = foot_any.search(b.text) if b.y0 >= 0.80 * pg.native_h else None
        if inline is not None and inline.start() > 8:
            main_text = b.text[:inline.start()].rstrip()
            foot_text = b.text[inline.start():].strip()
            if main_text and foot_head.match(foot_text):
                main = layout.Block(b.page, b.x0, b.y0, b.x1, max(b.y0, b.y1 - body), main_text,
                                    b.size, b.bold, max(1, b.nlines - 1), b.col, "paragraph",
                                    lines=list(b.lines or [])[:max(1, b.nlines - 1)])
                foot = layout.Block(b.page, b.x0, max(b.y0, 0.86 * pg.native_h), b.x1, b.y1,
                                    foot_text, b.size, b.bold, 1, b.col, "footnote")
                foot.role = "footnote"
                out.extend((main, foot))
                continue
        if foot_head.match(b.text.strip()) and b.y0 >= 0.86 * pg.native_h:
            b.kind = "footnote"
            b.role = "footnote"
        out.append(b)
    blocks[:] = out


def _split_merged_numeric_footnotes(blocks: list[Block], body: float) -> None:
    """拆开文字层把相邻数字脚注粘在一起的块。

    部分 PDF 会把同一页底部的两条脚注排成同一文字块：脚注标记 ``3``
    和 ``4`` 位于同一左边界，而正文文字分别在它们右侧，最终导出的块
    变成 ``34We tested ...``，下一条只剩下 ``For names ...``。这不是表格
    特例，不能按论文或脚注内容硬编码；只在已经被判为 footnote、以两个
    数字紧接大写字母开头，并且紧邻下一条同栏短块时拆分。
    """
    merged = re.compile(r"^\s*(?P<first>\d)(?P<second>\d)(?=[A-Z])(?P<body>[A-Z].*)$", re.S)

    def nearby_same_column(a: Block, b: Block) -> bool:
        if a.page != b.page:
            return False
        if b.y0 < a.y0 - 2 or b.y0 > a.y1 + max(6.0, 1.8 * body):
            return False
        return abs(a.x0 - b.x0) <= max(8.0, 0.8 * body) or min(a.x1, b.x1) - max(a.x0, b.x0) >= 0.5 * min(a.width, b.width)

    for i, block in enumerate(blocks):
        if block.kind != "footnote":
            continue
        match = merged.match((block.text or "").strip())
        if not match:
            continue
        next_block = next((candidate for candidate in blocks[i + 1:]
                           if candidate.page == block.page and candidate.y0 >= block.y0 - 2), None)
        if next_block is None or next_block.kind not in {"paragraph", "footnote"}:
            continue
        if not nearby_same_column(block, next_block):
            continue
        if not re.match(r"^[A-Z]", (next_block.text or "").lstrip()):
            continue

        block.text = f"{match.group('first')}{match.group('body')}"
        block.nlines = 1
        next_block.text = f"{match.group('second')}{(next_block.text or '').lstrip()}"
        next_block.kind = "footnote"
        next_block.role = "footnote"
        next_block.preserve_lines = True


_TABLE_FOOTNOTE_HEAD_RE = re.compile(r"^\s*(?P<mark>[a-z*†‡§])(?=\s|[A-Z(]|$)")
_TABLE_FOOTNOTE_CITATION_RE = re.compile(
    r"^\s*(?P<cite>\((?:[^()]+\b(?:19|20)\d{2}[a-z]?[^()]*)\))\s*(?P<body>.*)$",
    re.I,
)


def _repair_table_footnotes(blocks: list[Block], pages: list[_Page], body: float) -> None:
    """保留表题下方的 a/b/* 表注，并把同基线正文拆回正文流。

    许多双栏 PDF 会把表注和邻栏正文写进同一个文字块，甚至把表注的
    ``a``/``b`` 标记单独写成一个块。若按普通段落处理，表注会被正文
    续段逻辑吞掉；若按整块隐藏，又会把正文一起隐藏。这里仅依据表题、
    同栏几何位置和脚注标记处理，适用于不同论文和不同表号。
    """
    page_by_no = {p.no: p for p in pages}
    captions = [b for b in blocks if b.kind == "caption" and re.match(r"(?i)^\s*(?:table|表)\b", b.text.strip())]
    if not captions:
        return

    def same_table_column(cap: Block, b: Block) -> bool:
        overlap = min(cap.x1, b.x1) - max(cap.x0, b.x0)
        return overlap >= 0.35 * min(max(1.0, cap.width), max(1.0, b.width)) or (
            cap.x0 - 16 <= b.x0 <= cap.x1 + 16
        )

    def clone_block(src: Block, text: str, kind: str) -> Block:
        clone = layout.Block(
            src.page, src.x0, src.y0, src.x1, src.y1, text, src.size, src.bold,
            max(1, src.nlines), src.col, kind, src.level, src.run_in, src.eq_number,
            [], src.heading_hint, src.ref_page, src.role, [], src.preserve_lines,
        )
        clone.role = "footnote" if kind == "footnote" else src.role
        return clone

    replacements: dict[int, list[Block]] = {}
    removed: set[int] = set()
    for cap in captions:
        page = page_by_no.get(cap.page)
        if page is None:
            continue
        candidates = sorted(
            (
                b for b in blocks
                if b is not cap and b.page == cap.page and b.kind in {"paragraph", "figure_text"}
                and b.y0 >= cap.y1 - 1 and b.y0 <= cap.y1 + 110 and same_table_column(cap, b)
            ),
            key=lambda b: (b.y0, b.x0),
        )
        if not candidates:
            continue

        active: Block | None = None
        for b in candidates:
            text = b.text.strip()
            if not text:
                continue
            head = _TABLE_FOOTNOTE_HEAD_RE.match(text)
            if head:
                # 只有一个脚注标记的块通常是下一行脚注的孤立上标；保留它，
                # 下一次循环会把紧邻的引用说明并到同一条脚注中。
                b.kind = "footnote"
                b.role = "footnote"
                b.preserve_lines = True
                active = b
                continue
            if active is None:
                continue
            gap = b.y0 - active.y1
            # 同一基线的脚注标记和正文块可能有少量上下重叠（不同字体的
            # ascender/descender 造成约 3--5pt 的 bbox 交叠），不能因此
            # 丢失脚注与正文的切分机会。
            if gap < -8 or gap > max(14.0, 1.8 * body) or not same_table_column(cap, b):
                active = None
                continue

            # ``b`` 可能只保留了脚注标记，而同一基线的文字块从正文列开始，
            # 形如 ``(Author, 2021) search reformulation ...``。只把前面的
            # 参考文献说明归入脚注，后面的自然语言继续作为正文。
            if re.fullmatch(r"[a-z*†‡§]", active.text.strip(), re.I):
                m = _TABLE_FOOTNOTE_CITATION_RE.match(text)
                if m and m.group("body"):
                    active.text = f"{active.text.strip()} {m.group('cite')}".strip()
                    active.x1 = max(active.x1, b.x1)
                    active.y1 = max(active.y1, b.y1)
                    replacements[id(b)] = [clone_block(b, m.group("body").strip(), "paragraph")]
                    active = None
                    continue
                if m and not m.group("body"):
                    active.text = f"{active.text.strip()} {m.group('cite')}".strip()
                    active.x1 = max(active.x1, b.x1)
                    active.y1 = max(active.y1, b.y1)
                    removed.add(id(b))
                    continue

            # 有脚注首字母后紧跟的同栏短续行属于同一个表注；正文通常更长、
            # 与表题同宽或已经超出表格栏，不会满足这个窄栏条件。
            if active.kind == "footnote" and b.x1 <= cap.x1 + 20 and len(text) <= 180:
                active.text = f"{active.text.rstrip()} {text.lstrip()}".strip()
                active.x1 = max(active.x1, b.x1)
                active.y1 = max(active.y1, b.y1)
                removed.add(id(b))
                continue
            active = None

    if replacements or removed:
        out: list[Block] = []
        for b in blocks:
            if id(b) in removed:
                continue
            out.extend(replacements.get(id(b), [b]))
        blocks[:] = out


def _drop_detached_formula_fragments(blocks: list[Block], body: float) -> None:
    """丢弃被文字层从显示公式内部拆出的孤立上下标/字形。

    这类块通常只有 ``(o)``、``1 2 3 T`` 或一个短的下标字母，位于编号
    公式后一行，若作为正文入库就会产生“公式后多出半句话”。它们不是
    真实段落，也不应被当作新的公式；有些 PDF 会把矩阵公式内部的
    下半行单独标成 ``figure_text``，这类块同样必须从正文流中移除。
    只有在同页同栏、紧贴公式且文本只有数学字形时才处理，普通冠词、
    图例和正文短句不会命中。
    """
    mathish = re.compile(r"^[\s\[\]().,;:_^{}0-9A-Za-zΑ-Ωα-ω+\-*/=<>|√∑∫≤≥≈≡∈→]+$")
    formula_by_page: dict[int, list[Block]] = {}
    for candidate in blocks:
        if candidate.kind == "formula":
            formula_by_page.setdefault(candidate.page, []).append(candidate)

    def is_formula_fragment(block: Block) -> bool:
        text = block.text.strip()
        if not text or len(text) > 80 or not mathish.fullmatch(text):
            return False
        # 纯字母图例（如“Global Ours”）不是公式碎片；但含有括号、
        # 下标、运算符或数字的短数学串可以是矩阵中的被拆行。
        letters = re.findall(r"[A-Za-zΑ-Ωα-ω]", text)
        marker = bool(re.search(r"[0-9()[\]{}_^=<>+\-*/√∑∫≤≥≈≡∈→]", text))
        single_letter_tokens = re.findall(r"(?<![A-Za-zΑ-Ωα-ω])[A-Za-zΑ-Ωα-ω](?![A-Za-zΑ-Ωα-ω])", text)
        return (marker or (len(single_letter_tokens) >= 2 and len(letters) <= 8)) and len(letters) <= 32

    def inside_formula(block: Block, formula: Block) -> bool:
        # 公式内部被拆出的块通常完全落在已有公式框中；允许很小的文字
        # 层误差。部分 PDF 会把公式编号或上下标的下沿单独放到父公式
        # 框外几磅；此时只要碎片大部分与公式框重叠、横向仍在公式范围内，
        # 也应视为公式内部，而不是正文/图例。
        pad = max(2.5, 0.16 * max(body, block.size, formula.size))
        fully_inside = (
            block.x0 >= formula.x0 - pad and block.x1 <= formula.x1 + pad
            and block.y0 >= formula.y0 - pad and block.y1 <= formula.y1 + pad
        )
        ix = max(0.0, min(block.x1, formula.x1) - max(block.x0, formula.x0))
        iy = max(0.0, min(block.y1, formula.y1) - max(block.y0, formula.y0))
        block_area = max(1.0, (block.x1 - block.x0) * (block.y1 - block.y0))
        overlap_ratio = ix * iy / block_area
        horizontal_inside = block.x0 >= formula.x0 - pad and block.x1 <= formula.x1 + pad
        # 某些 PDF 的字形框会把公式下标/编号的下沿单独延伸到父框外，
        # 使面积重叠率看起来很低；只要横向完全落在公式内且纵向确实
        # 相交（或只隔很小的字形误差），它仍然是公式内部残片。这里
        # 只对已经通过 is_formula_fragment 的短数学串生效，避免吞掉
        # 正文、图例或图注中的普通数字。
        vertical_near = iy >= max(0.8, 0.08 * min(block.y1 - block.y0, formula.y1 - formula.y0))
        return fully_inside or (horizontal_inside and (overlap_ratio >= 0.45 or vertical_near))

    out: list[Block] = []
    for block in blocks:
        if block.kind == "formula" and block.eq_number is None and is_formula_fragment(block):
            # 文字层有时会把矩阵/多行公式的下半行另聚成一个“公式块”。
            # 它与带编号的父公式完全重叠时并不是第二个公式；保留它会在
            # 解析结果中造成上下两个重复公式，并在正文中显示残片。
            parent = next(
                (
                    candidate for candidate in formula_by_page.get(block.page, ())
                    if candidate is not block
                    and (candidate.eq_number is not None or candidate.y1 - candidate.y0 > 2 * (block.y1 - block.y0))
                    and candidate.x0 <= block.x0 + 2.5
                    and candidate.x1 >= block.x1 - 2.5
                    and candidate.y0 <= block.y0 + 2.5
                    and candidate.y1 >= block.y1 - 2.5
                    and (candidate.x1 - candidate.x0) * (candidate.y1 - candidate.y0)
                    > 1.6 * (block.x1 - block.x0) * (block.y1 - block.y0)
                ),
                None,
            )
            if parent is not None:
                continue
        if block.kind == "figure_text" and is_formula_fragment(block):
            if any(inside_formula(block, formula) for formula in formula_by_page.get(block.page, ())):
                # 对应的公式块已经携带完整的原始矢量框/LaTeX；再把同一
                # 片段单独入库会导致“上下两个公式重复”或公式内部残片。
                continue
        if block.kind == "paragraph" and is_formula_fragment(block):
            if any(inside_formula(block, formula) for formula in formula_by_page.get(block.page, ())):
                # 公式编号有时被版面层误标成 paragraph；必须在正文续接
                # 之前移除，否则它会和下一行的 where/说明拼成伪段落。
                continue
        text = block.text.strip()
        if block.kind != "paragraph" or not text or len(text) > 40 or not mathish.fullmatch(text):
            out.append(block)
            continue
        letters = re.findall(r"[A-Za-z]", text)
        has_math_marker = bool(re.search(r"[0-9()[\]{}_^=<>+\-*/√∑∫≤≥≈≡∈→]", text))
        if not has_math_marker or len(letters) > 3 or text.lower() in {"a", "an", "the"}:
            out.append(block)
            continue
        prev = next((candidate for candidate in reversed(out)
                     if candidate.page == block.page and candidate.kind == "formula"), None)
        if prev is None:
            out.append(block)
            continue
        gap = block.y0 - prev.y1
        overlap = min(block.x1, prev.x1) - max(block.x0, prev.x0)
        same_column = overlap > 0 or abs(block.x0 - prev.x0) < 24
        if same_column and -2.0 <= gap <= 3.2 * max(body, block.size, prev.size):
            continue
        out.append(block)
    blocks[:] = out


def _merge_adjacent_formula_blocks(blocks: list[Block], body: float) -> None:
    """合并同一基线被 PDF 横向拆开的单个显示公式。

    文字层有时把一条很宽的显示公式拆成左右两个 ``formula`` 块：左块
    是公式主体，右块只包含续写和编号（例如 ``... +`` / ``... (8)``）。
    两块的 y 坐标和基线相同，且只有一块带编号时，它们应当是一个公式。
    只在这种强几何证据下合并；两个真正并排且各自带编号的公式不会被合并。
    """
    if len(blocks) < 2:
        return

    out: list[Block] = []
    for block in blocks:
        if out and out[-1].kind == "formula" and block.kind == "formula":
            left = out[-1]
            same_page = left.page == block.page
            same_row = (
                abs(left.y0 - block.y0) <= max(2.5, 0.14 * max(left.size, block.size, body))
                and min(left.y1, block.y1) - max(left.y0, block.y0) >= 0.55 * min(left.y1 - left.y0, block.y1 - block.y0)
            )
            gap = block.x0 - left.x1
            adjacent = -2.0 <= gap <= max(12.0, 0.55 * max(left.size, block.size, body))
            one_numbered = (left.eq_number is None) != (block.eq_number is None)
            if same_page and same_row and adjacent and one_numbered:
                left.text = f"{left.text.rstrip()} {block.text.lstrip()}".strip()
                left.x0 = min(left.x0, block.x0)
                left.y0 = min(left.y0, block.y0)
                left.x1 = max(left.x1, block.x1)
                left.y1 = max(left.y1, block.y1)
                left.size = max(left.size, block.size)
                left.bold = max(left.bold, block.bold)
                left.nlines = max(left.nlines, block.nlines)
                left.lines = [*left.lines, *block.lines]
                left.eq_number = left.eq_number or block.eq_number
                continue
        out.append(block)
    blocks[:] = out


def _merge_visual_paragraph_continuations(blocks: list[Block], body: float) -> None:
    """合并被双栏、图内文字或显示对象切开的同一正文段落。

    文字层把同一条基线的左右两栏误聚成一行时，修正栏沟后仍可能留下
    ``... Chen et al.,`` / ``2019). Second ...`` 这样的相邻块；浮动图例还
    可能插在两个正文块之间。这里不按论文标题或具体词语特判，只依据
    同页几何邻接、段尾标点和下一块的续句形态判断。标题、题注、参考文献、
    算法/文本框等结构块均作为边界保留，避免把真正独立的段落合并。
    """
    terminal = set(layout.TERMINAL)

    def continuation_start(text: str) -> bool:
        t = text.lstrip()
        if not t:
            return False
        return bool(t[0].islower() or t[0].isdigit() or t[0] in ")]},.;:!?！？。，、：；")

    def unfinished(text: str) -> bool:
        t = text.rstrip()
        if not t:
            return False
        # 连字符、逗号、分号、冒号和开括号后换到下一块，几乎总是同一
        # 句子的后半；普通句号/问号/感叹号后的新段不在此范围内。
        return t[-1] not in terminal or t[-1] in ",;:([{（【"

    def append(a: Block, b: Block) -> None:
        left = a.text.rstrip()
        right = b.text.lstrip()
        if left.endswith("-") and len(left) > 1 and left[-2].isalpha() and right[:1].islower():
            last = left.split(" ")[-1]
            a.text = (left if "-" in last[:-1] else left[:-1] + layout.SOFT_HYPHEN) + right
        elif left and right and re.search(r"[一-鿿]$", left) and re.match(r"[一-鿿]", right):
            a.text = left + right
        else:
            a.text = f"{left} {right}".strip()
        a.lines = list(a.lines or []) + list(b.lines or [])
        a.nlines = len(a.lines) if a.lines else a.nlines + b.nlines
        a.x0, a.y0 = min(a.x0, b.x0), min(a.y0, b.y0)
        a.x1, a.y1 = max(a.x1, b.x1), max(a.y1, b.y1)

    removed: set[int] = set()
    for i, block in enumerate(blocks):
        if id(block) in removed or block.kind != "paragraph" or block.heading_hint or block.run_in or block.ref_page:
            continue
        if block.preserve_lines or block.role in {"heading", "caption", "formula", "footnote", "reference"}:
            continue
        j = i + 1
        # 图例/坐标轴等 figure_text 可以在视觉上落在两段正文之间；它们
        # 不构成正文边界，后续仍保留为图内文字并由 reflow 归组。
        while j < len(blocks) and blocks[j].kind == "figure_text":
            j += 1
        if j >= len(blocks):
            continue
        nxt = blocks[j]
        if id(nxt) in removed or nxt.kind != "paragraph" or nxt.heading_hint or nxt.run_in or nxt.ref_page:
            continue
        if nxt.preserve_lines or nxt.role in {"heading", "caption", "formula", "footnote", "reference"}:
            continue
        if nxt.page != block.page:
            continue
        gap = nxt.y0 - block.y1
        if gap < -4.0 or gap > 2.8 * max(body, block.size, nxt.size):
            continue
        if not unfinished(block.text):
            continue
        starts_with_continuation = continuation_start(nxt.text)
        # A PDF can split one paragraph at an interposed figure/legend block
        # even when the next visual line starts with an uppercase word (for
        # example ``Annotator`` / ``A, two other co-authors ...``).  Lowercase
        # detection alone leaves a visibly broken paragraph.  When the two
        # blocks have the same left edge, no blank-line-sized gap, and the next
        # block is not a heading/list marker, the geometry is stronger evidence
        # than the case of the first letter, so treat it as a line-wrap
        # continuation.  This remains blocked for explicit structural blocks
        # above and for indented/list-like starts.
        same_left_edge = abs(nxt.x0 - block.x0) <= max(2.5, 0.55 * max(body, block.size, nxt.size))
        has_visual_indent = nxt.x0 - block.x0 > 0.65 * max(body, nxt.size)
        starts_structural = bool(re.match(
            r"(?i)^\s*(?:\(?\d+(?:\.\d+)*[.)]|[a-z][.)]|[-*•·])\s+",
            nxt.text,
        ))
        uppercase_line_wrap = (
            len(block.text.strip()) >= 80
            and same_left_edge
            and not has_visual_indent
            and not starts_structural
            and gap <= 1.55 * max(body, block.size, nxt.size)
        )
        if not starts_with_continuation and not uppercase_line_wrap:
            continue
        # 两个块必须在同一视觉阅读带上；若中间有图内文字，图块的坐标
        # 可以在上方，正文块本身仍需几何紧邻。
        append(block, nxt)
        removed.add(id(nxt))
    if removed:
        blocks[:] = [b for b in blocks if id(b) not in removed]

    # 上面的跨对象合并可能把一个列表引导语和第一项重新拼回同一
    # Block（例如右栏正文被 PDF 文字层拆成 ``Fig. 1`` / ``1. The main
    # contributions...`` 多个块后再合并）。因此列表拆分必须在所有正文
    # 续接修复完成后再做一次。文本框/算法框明确要求保留硬换行，参考文献
    # 也不能按普通编号列表处理。
    split_blocks: list[Block] = []
    for block in blocks:
        if (
            block.kind != "paragraph"
            or block.preserve_lines
            or block.ref_page
            or block.role in {"heading", "caption", "formula", "footnote", "reference"}
        ):
            split_blocks.append(block)
            continue
        pieces = datablocks.split_bullet_text(block.text)
        if len(pieces) <= 1:
            split_blocks.append(block)
            continue
        for index, piece in enumerate(pieces):
            clone = Block(
                block.page, block.x0, block.y0, block.x1, block.y1, piece, block.size, block.bold,
                block.nlines, block.col, block.kind, block.level, block.run_in, block.eq_number,
                block.lines, block.heading_hint, block.ref_page, block.role, block.cont, block.preserve_lines,
            )
            if index:
                clone.run_in = None
            split_blocks.append(clone)
    blocks[:] = split_blocks


ACM_META_RE = re.compile(r"(?i)\s*(?:ccs concepts|keywords?|key words|acm reference format|categories and subject descriptors|general terms|additional (?:key\s*)?words|index terms|royal college of anaesthetists\s+cpd\s+matrix|cpd\s+matrix)(?![a-z])")
JOURNAL_FRONT_LABEL_RE = re.compile(
    r"(?i)^\s*(?:key\s*words?|index terms|royal college of anaesthetists\s+cpd\s+matrix|cpd\s+matrix)\s*[:：]?.*$"
)


def _author_text(b: Block) -> str:
    """作者行里的单位上标（“P. Perdikaris b,∗”“Kirkpatrick a”）是小字号的几个字符，拼进文本后粘在名字上、或被当成单词：先去掉它们。
    行首就是上标编号的（“1European Molecular…”）是单位行，原样返回。"""
    if not b.lines:
        return b.text
    out, dropped = [], False
    first = min(b.lines[0].spans, key=lambda s: s.x0)
    if first.size < 0.8 * b.lines[0].size and len(first.text.strip()) <= 4:
        return b.text
    for ln in b.lines:
        keep = [s for s in ln.spans if not (s.size < 0.8 * ln.size and len(s.text.strip()) <= 4)]
        dropped = dropped or len(keep) != len(ln.spans)
        if keep:
            out.append(layout._line_from(keep).text)
    return " ".join(out) if dropped and out else b.text


def _is_heading_block(b: Block, body: float) -> bool:
    t = b.text.strip()
    if b.kind in {"figure_text", "formula", "caption", "footnote", "table"}:
        return False
    if len(t) < 3 or len(t) > 160:
        return False
    explicit_numbered = bool(_heading_level_numbered(t)[0])
    # PDF 文字层有时丢掉了粗体/标题 hint，但保留了明确的小节编号。
    # 只在短标题、较大字号或明显加粗时恢复，避免把编号列表项当章节。
    if not b.heading_hint and not (
        explicit_numbered and b.nlines <= 3 and (b.bold >= 0.55 or b.size >= body * 1.08)
    ):
        return False
    if is_caption(t) or re.fullmatch(r"[\d\W]+", t) or JOURNAL_FRONT_LABEL_RE.fullmatch(t):
        return False  # “Keywords”是关键词行的标签，不是章节
    words = t.split()
    if t.endswith(".") and len(words) > 12:
        return False
    depth, _ = _heading_level_numbered(t)
    if not depth and not _named(t) and len(words) >= 6 and re.search(r"[a-z)][.!?]\s+[A-Z]", t) and b.size < body * 1.15:
        return False  # 句号后面还接着下一句：是正文（摘要的第一行恰好排成粗体），不是标题
    if b.bold >= 0.85 or depth or _named(t) or b.size >= body * 1.15:
        return True
    # 本篇文档专门排小节标题的字体里的单行/两行短句；以介词、连词结尾的是正文折行，项目符号开头的是列表
    return bool(
        b.lines and layout.line_font(b.lines[0]) in layout.HEADING_FONTS and b.nlines <= 2 and t[:1] not in "•·-–—*"
        and not re.search(r"(?i)\b(?:of|the|a|an|and|or|to|in|for|with|on|by|at|from|that|which)$", t)
        and sum(1 for w in t.split() if re.fullmatch(r"[-+−]?\d+(?:\.\d+)?", w)) < 2 and not t.startswith("(")
    )


def _expand_table_regions_with_headers(pages: list[_Page], passages: list[ParsedPassage], body: float) -> None:
    """把紧贴三线表上边缘的文字表头并入表格区域。

    有些 PDF 把三线表的横线画在表头文字下方，区域检测因此只得到数据行；
    文字层里的 ``Metrics``、``Cost`` 等表头就会漏到正文流，表格原图也会少
    第一行。这里只处理同页、同栏、短且无句末标点的文字块，并排除编号小节
    标题，避免把表格上方的 ``4.7 ...`` 一并吸进表格。
    """
    by_page: dict[int, list[ParsedPassage]] = collections.defaultdict(list)
    for passage in passages:
        by_page[passage.page].append(passage)

    def heading_like(text: str) -> bool:
        s = " ".join((text or "").split()).strip()
        return bool(
            NUM_HEADING_RE.match(s)
            or ROMAN_HEADING_RE.match(s)
            or LETTER_HEADING_RE.match(s)
            or APPX_NUM_HEADING_RE.match(s)
            or re.match(r"(?i)^\s*(?:abstract|introduction|discussion|conclusion|references|appendix)\b", s)
        )

    def header_candidate(passage: ParsedPassage, region: Region) -> bool:
        if passage.kind != "paragraph":
            return False
        text = " ".join((passage.text or "").split()).strip()
        if not text or len(text) > 100 or heading_like(text):
            return False
        if re.search(r"[.!?。！？；;:]\s*$", text):
            return False
        pw = max(1.0, passage.bbox[2] - passage.bbox[0])
        rw = max(1.0, region.x1 - region.x0)
        overlap = min(passage.bbox[2], region.x1) - max(passage.bbox[0], region.x0)
        if overlap < 0.45 * min(pw, rw):
            return False
        gap = region.y0 - passage.bbox[3]
        return -1.5 <= gap <= max(26.0, 2.8 * max(body, passage.bbox[3] - passage.bbox[1]))

    page_map = {p.no: p for p in pages}
    for page_no, page_passages in by_page.items():
        page = page_map.get(page_no)
        if page is None:
            continue
        for region in page.regions:
            if not region.table:
                continue
            candidates = [p for p in page_passages if header_candidate(p, region)]
            if not candidates:
                continue
            # 只取离表格最近的一组连续表头行；一旦遇到明显的空档或正文，停止向上扩展。
            candidates.sort(key=lambda p: (p.bbox[1], p.bbox[0]))
            selected: list[ParsedPassage] = []
            lower = region.y0
            for p in reversed(candidates):
                gap = lower - p.bbox[3]
                if selected and gap > max(14.0, 1.8 * max(body, p.bbox[3] - p.bbox[1])):
                    break
                selected.append(p)
                lower = p.bbox[1]
            if not selected:
                continue
            selected.reverse()
            region.x0 = min(region.x0, min(p.bbox[0] for p in selected))
            region.x1 = max(region.x1, max(p.bbox[2] for p in selected))
            region.y0 = min(region.y0, min(p.bbox[1] for p in selected))
            for p in selected:
                # 表格默认显示原图；这些表头不应再以正文段落单独出现。
                p.kind = "figure_text"


_AFFIL_RE = re.compile(r"universit|institut|department|college|school of|laborator|hospital|academy|大学|学院|研究所|实验室|e-?mail", re.I)


FRONT_NOTE_RE = re.compile(r"(?i)correspondence|licensed under|creative commons|©|\(c\)\s*\d{4}|received\s*:|accepted\s*:|published\s*:|"
                           r"corresponding author|equal contribution|these authors contributed|e-?mail\s*:|@[\w.-]+\.[a-z]{2,}|\(received\s+\d")


def _looks_like_affiliation(text: str) -> bool:
    return len(_AFFIL_RE.findall(text)) >= 2 or bool(re.match(r"\s*\d[A-Z]", text))


def _looks_like_author_header(text: str) -> bool:
    """识别“作者行 + 单位/邮箱”合在一个文本块的首部信息。

    会议论文经常把作者名单、带编号机构和群组邮箱放在同一个 PDF 文本
    块里。单独看整块时它不再满足“几乎每个词都像人名”的启发式，因此
    需要先利用作者解析器验证其中确实有多个合法姓名，再把整块归入首部。
    """
    if not text or len(text) > 1800 or re.search(r"(?i)\b(?:abstract|摘要|introduction|引言)\b", text):
        return False
    if not (_looks_like_affiliation(text) or re.search(r"\S+@\S+", text)):
        return False
    return len(guess_authors([text])) >= 2


def _assemble(doc, pages: list[_Page], blocks: list[Block], body: float, meta_raw: dict, toc, page_sizes,
              ocr_done: set[int], needs_ocr: list[int]) -> ParsedDoc:
    page_by_no = {p.no: p for p in pages}
    # 知网/万方导出的 PDF 前面带一张“引用本文 / 您可能感兴趣的其他文章”封面：真正的首页是第 2 页；封面文字只留给题录（刊名、DOI），不进正文
    cover_text = ""
    fno = 1
    if len(pages) > 1:
        c1 = " ".join(b.text for b in blocks if b.page == 1)
        if COVER_RE.search(c1):
            fno = 2
            cover_text = c1
            blocks = [b for b in blocks if b.page != 1]
    first = pages[fno - 1]

    blocks = [b for b in blocks if not (b.page == fno and re.fullmatch(r"(?i)\s*check for updates\s*", b.text or ""))]  # 期刊的“Check for updates”徽标插在摘要中间，会把摘要切成两截
    # --- 标题：首页上半部分里字号最大的非页眉段落 ---
    p1 = [b for b in blocks if b.page == fno]
    p1_sizes = sorted({round(b.size, 1) for b in p1 if b.kind == "paragraph"}, reverse=True)
    # 正文字号量得偏大时（BERT：正文 10、量出来 11，标题 14.3 < 1.35×11）：首页上最大、比第二大明显大一截的字号也当标题
    big_gap = len(p1_sizes) >= 2 and p1_sizes[0] - p1_sizes[1] >= 1.5
    # PRL 这类期刊的标题只比正文大 19%（12.5 对 10.5）：最大字号比第二大的明显大出 1.8 磅以上时，大于正文 15% 就够
    ratio = 1.15 if len(p1_sizes) >= 2 and p1_sizes[0] - p1_sizes[1] >= 1.8 else 1.25
    cand = [b for b in p1 if b.kind == "paragraph" and b.y0 < 0.5 * first.native_h and b.nlines <= 4
            and (b.size >= body * 1.35 or (big_gap and b.size >= body * ratio and round(b.size, 1) == p1_sizes[0]))]
    if not cand:
        # 标题和正文一样大（Nature Materials 预印本：整页统一 10.7pt，标题只是加粗、居中的大写字）：
        # 首页最上面的一两个段落里，加粗、没有句号结尾、下面紧跟一行很短的作者名的那个就是标题
        paras = [b for b in p1 if b.kind == "paragraph"]
        for i, b in enumerate(paras[:3]):
            nxt = paras[i + 1] if i + 1 < len(paras) else None
            if (
                b.bold >= 0.85 and b.y0 < 0.3 * first.native_h and b.nlines <= 3 and 2 <= len(b.text.split()) <= 24
                and not b.text.rstrip().endswith(layout.TERMINAL) and not _named(b.text) and not is_caption(b.text)
                and nxt is not None and nxt.nlines <= 3 and len(nxt.text.split()) <= 14 and nxt.bold < 0.85
                and 0 <= nxt.y0 - b.y1 < 3.5 * b.size
            ):
                cand = [b]
                break
    role_title = [b for b in p1 if b.role == "title" and b.kind == "paragraph"]
    if role_title:
        cand = role_title  # 视觉划分标出了标题：不再靠字号猜
    if len(cand) >= 2:
        # 标题上面的栏目标签（Cell 的 “Analysis”“Previews”，字号比标题还大）不是标题
        labels = [b for b in cand if re.fullmatch(r"(?i)analysis|previews?|reviews?|mini-?review|commentary|perspective|research article|report|letter|editorial|essay|snapshot|leading edge|brief report|opinion|news|feature", b.text.strip())]
        if labels and len(labels) < len(cand):
            cand = [b for b in cand if b not in labels]
    if len(cand) >= 2 and any(len(b.text.split()) >= 4 for b in cand):
        # 页眉里的刊名 logo（“remote sensing”，字比标题还大）不是标题：有更长的大字行（标题）时，两三个词以内的大字行不参与
        cand = [b for b in cand if len(b.text.split()) >= 4 or b.size <= max(c.size for c in cand if len(c.text.split()) >= 4) + 0.5]
    title_blocks: list[Block] = []
    if cand:
        top = max(b.size for b in cand)
        title_blocks = sorted((b for b in cand if role_title or abs(b.size - top) <= 1.0), key=lambda b: (b.y0, b.x0))
        # 同样大小的字还出现在页面更靠下的地方（中文会议论文里的作者名、小标题）：只取紧挨着的那一组，不然它们会把标题和作者之间的内容（中文摘要）都吞掉
        grouped: list[Block] = []
        for b in title_blocks:
            if grouped and b.y0 - max(g.y1 for g in grouped) > 2.5 * b.size:
                break
            grouped.append(b)
        title_blocks = grouped
    title_ids = {id(b) for b in title_blocks}

    # --- 首部信息（作者/单位）与摘要 ---
    front_ids: set[int] = set()
    side_ids = {id(b) for b in p1 if (b.col == "S" or b.role == "sidebar") and b.kind == "paragraph"}  # 首页左边的窄侧栏（Edited by / Reviewed by / 引用格式 / 版权）：都是题录信息，不是正文
    front_ids |= side_ids
    front_ids |= {id(b) for b in p1 if b.role in ("authors", "affiliation") and b.kind == "paragraph" and id(b) not in title_ids}
    abstract_block: Block | None = None
    abstract_label_block: Block | None = None
    merged_abs: set[int] = set()
    role_abs = [b for b in p1 if b.role == "abstract" and b.kind == "paragraph" and id(b) not in title_ids and len(b.text) >= 60]
    if role_abs:
        abstract_block = role_abs[0]
        for extra in role_abs[1:]:  # 同一段摘要被框成几块（分栏、跨栏）：并成一块
            abstract_block.text = abstract_block.text.rstrip() + " " + extra.text.lstrip()
            abstract_block.lines = list(abstract_block.lines or []) + list(extra.lines or [])
            abstract_block.y1 = max(abstract_block.y1, extra.y1)
            abstract_block.nlines += extra.nlines
            merged_abs.add(id(extra))
        if merged_abs:
            blocks = [x for x in blocks if id(x) not in merged_abs]
    if title_blocks:
        t_end = max(b.y1 for b in title_blocks)
        started = False
        for b in p1:
            if id(b) in title_ids:
                started = True
                continue
            if not started or b.kind != "paragraph" or id(b) in side_ids:
                continue
            if role_abs and b is abstract_block:
                break  # 摘要已由视觉划分确定
            if b.y0 < t_end - 2:
                continue
            if _looks_like_author_header(b.text) or _looks_like_affiliation(b.text):
                front_ids.add(id(b))
                continue
            if _looks_like_names(b.text) and b.y0 < 0.45 * first.native_h:
                front_ids.add(id(b))  # 几位作者并排的一行（“Jonathan Ho  Ajay Jain  Pieter Abbeel”）：不是标题或章节
                continue
            labeled = bool(re.match(r"(?i)\s*(abstract|摘\s*要)", b.text)) or bool(b.run_in and re.match(r"(?i)\s*(abstract|摘\s*要)\b", b.run_in))  # LNCS 的 “Abstract.” 是加粗的行内小标题
            # 没写“摘要”二字、但后面紧跟“关键词：”的中文长段落就是中文摘要（中文会议论文常这样排版）
            nxt_para = next((c for c in p1[p1.index(b) + 1:] if c.kind == "paragraph"), None)
            zh_abs = (
                not labeled and len(b.text) >= 100 and nxt_para is not None and bool(re.match(r"\s*关键\s*词", nxt_para.text))
                and len(re.findall(r"[一-鿿]", b.text)) / max(1, len(b.text)) > 0.5
            )
            kw_follows = nxt_para is not None and bool(re.match(r"(?i)\s*(?:key\s*words?|index terms)\b", nxt_para.text))  # 没写“Abstract”、后面紧跟“Keywords:”的长段落就是摘要（Frontiers 新版式）
            if labeled or zh_abs or (len(b.text) >= 350 and not b.run_in):
                if labeled or zh_abs or kw_follows or b.col in ("F", "W") or b.bold >= 0.6:
                    abstract_block = b
                    # “Abstract”单独占一行、正文在下一块：摘要是后面那一块，标签块只作章节标题
                    if labeled and len(re.sub(r"(?i)^\s*(abstract|摘\s*要)[\s:：.—-]*", "", b.text).strip()) < 30:
                        nxt = next((c for c in p1[p1.index(b) + 1:] if c.kind == "paragraph" and len(c.text) >= 80
                                    and not re.match(r"(?i)\s*(keywords?|关键词)", c.text)), None)
                        if nxt is not None and nxt.y0 >= b.y0 - 2:
                            abstract_label_block = b
                            abstract_block = nxt
                break
            if b.heading_hint and (_named(b.text) or (_heading_level_numbered(b.text.strip())[0] and not re.match(r"\s*\d+\s*[A-Z]", b.text))):
                break  # 常见章节名、或带编号的章节标题（“一、总则”“1 Introduction”）：正文从这里开始（没有摘要的文档，不能把整页都当首部信息）
            front_ids.add(id(b))
    # 标题上方的短横幅（REVIEW、Open Access、刊名）不是章节
    if title_blocks:
        t_top = min(b.y0 for b in title_blocks)
        for b in p1:
            if b.kind == "paragraph" and b.y1 <= t_top + 1 and len(b.text.strip()) <= 40 and id(b) not in title_ids:
                front_ids.add(id(b))
    # 首页页眉带里的横幅（刊名、SUPPLEMENTARY INFORMATION 等）不是标题或章节
    for b in p1:
        if b.kind == "paragraph" and b.y1 < 0.1 * first.native_h and id(b) not in title_ids:
            front_ids.add(id(b))
    # 页脚小字号文本（单位、通讯作者）也归入首部信息
    for b in p1:
        if b.kind == "paragraph" and b.size < 0.88 * body and b.y0 > 0.8 * first.native_h:
            front_ids.add(id(b))
        elif b.kind == "paragraph" and len(b.text) < 90 and re.match(r"\s*(?:DOI|doi)\s*:\s*\S+\s*$", b.text):
            front_ids.add(id(b))  # 摘要后面单独一行的 “DOI: 10.1103/…”（APS）
        elif b.kind == "paragraph" and b.y0 > 0.7 * first.native_h and re.match(r"\s*[∗*†‡§¶♯]\s*\S", b.text) and b.size <= body:
            front_ids.add(id(b))  # 首页底部的脚注（“∗Equal contribution.”“†Work performed while at Google Brain.”）
        elif b.kind == "paragraph" and b.y0 > 0.8 * first.native_h and len(b.text) < 200 and b.size <= body and re.search(r"(?i)(?:conference|proceedings|symposium|workshop)", b.text) and re.search(r"(?:19|20)\d\d", b.text):
            front_ids.add(id(b))  # 首页页脚的会议信息（“31st Conference on Neural Information Processing Systems (NIPS 2017)”）

    # 摘要分成几段（ACM 的 KDD 版式、Bioinformatics 的 Motivation/Results/Availability）：紧挨着摘要、同栏同字号的几段，
    # 摘要从半句话开头（小写字母起头）：前面紧挨着的几小块（被版面里的徽标/插图隔开的前半段）是它的开头，并到前面来
    if abstract_block is not None and abstract_block.kind == "paragraph" and abstract_block in blocks:
        while abstract_block.text.lstrip()[:1].islower():
            i0 = blocks.index(abstract_block)
            prev = blocks[i0 - 1] if i0 > 0 else None
            if (prev is None or prev.page != abstract_block.page or prev.kind != "paragraph" or prev.col != abstract_block.col
                    or id(prev) in title_ids or prev.run_in or abs(prev.size - abstract_block.size) > 0.6
                    or prev.text.rstrip().endswith(layout.TERMINAL) or len(prev.text.strip()) < 20):
                break
            sep = "" if prev.text.rstrip().endswith("-") else " "
            abstract_block.text = prev.text.rstrip().rstrip("-") + sep + abstract_block.text.lstrip() if sep == "" else prev.text.rstrip() + sep + abstract_block.text.lstrip()
            abstract_block.lines = list(prev.lines or []) + list(abstract_block.lines or [])
            abstract_block.y0 = min(abstract_block.y0, prev.y0)
            abstract_block.nlines += prev.nlines
            blocks = [x for x in blocks if x is not prev]
    # 一直到遇到标题、元数据小节、通讯/收稿行为止，都是摘要的后半；没遇到这样的终点就不并（可能是没认出标题的正文）
    if abstract_block is not None and abstract_block.kind == "paragraph" and abstract_block in blocks:
        i0 = blocks.index(abstract_block)
        extra_abs: list[Block] = []
        reached = False
        for nb in blocks[i0 + 1:]:
            nt = nb.text.strip()
            if nb.page != abstract_block.page or nb.kind != "paragraph" or nb.col != abstract_block.col:
                break
            if nb.heading_hint or ACM_META_RE.match(nt) or (nb.run_in and ACM_META_RE.match(nb.run_in)) or id(nb) in front_ids or FRONT_NOTE_RE.search(nt):
                reached = True
                break
            if len(extra_abs) >= 3 or len(nt) < 60 or abs(nb.size - abstract_block.size) > 0.6 or nb.run_in:
                break
            extra_abs.append(nb)
        if reached and extra_abs:
            for nb in extra_abs:
                abstract_block.text = abstract_block.text.rstrip() + " " + nb.text.lstrip()
                abstract_block.lines = list(abstract_block.lines or []) + list(nb.lines or [])
                abstract_block.y1 = max(abstract_block.y1, nb.y1)
                abstract_block.nlines += nb.nlines
            drop_ids = {id(nb) for nb in extra_abs}
            blocks = [x for x in blocks if id(x) not in drop_ids]

    # 首页底部/页边的作者信息：通讯作者、单位、版权与许可、收稿日期。它们不是正文，单独存成 front，阅读时放在“作者与版权信息”里
    front_notes: set[int] = set()
    front_notes |= side_ids
    meta_ids: set[int] = set()
    meta_next = False  # 上一块是 ACM 的元数据小节标签（CCS CONCEPTS / KEYWORDS / ACM Reference Format）：这一块是它的内容
    for b in p1:
        t = b.text.strip()
        if b.kind == "paragraph" and b is not abstract_block and id(b) not in title_ids and (ACM_META_RE.match(t) or (meta_next and len(t) <= 900)):
            label_only = bool(ACM_META_RE.match(t)) and len(t) <= 40
            front_ids.add(id(b))
            front_notes.add(id(b))
            meta_ids.add(id(b))
            meta_next = label_only
            continue
        meta_next = False
        if b.kind != "paragraph" or len(t) < 3 or id(b) in title_ids or b is abstract_block or b is abstract_label_block:
            continue
        below_abstract = abstract_block is not None and b.y0 > abstract_block.y1 + 2
        if id(b) in front_ids:
            if b.y0 > 0.8 * first.native_h or b.size < 0.88 * body or below_abstract or FRONT_NOTE_RE.search(t):
                front_notes.add(id(b))
        elif len(t) <= 600 and b.y0 > 0.5 * first.native_h and not b.heading_hint and (
                FRONT_NOTE_RE.search(t) or (b.size < 0.88 * body and b.y0 > 0.7 * first.native_h)):
            front_notes.add(id(b))

    # IEEE 的表题：“TABLE I” 一行、全大写的标题在下一行（有时被当成表格里的字，成了另一个块）：并成一条完整的表题
    merged_titles: set[int] = set()
    upper = lambda t: sum(c.isupper() for c in t) >= 0.8 * max(1, sum(c.isalpha() for c in t))  # noqa: E731
    for b in blocks:
        if b.kind != "caption" or not layout._ROMAN_TABLE.match(b.text.strip()):
            continue
        cx = (b.x0 + b.x1) / 2
        # 标题在表题下面紧挨着的一行，且在同一栏（表题和标题都居中，中线对得上）
        near = [x for x in blocks if x.page == b.page and x is not b and id(x) not in merged_titles and -2 <= x.y0 - b.y1 <= 24
                and abs((x.x0 + x.x1) / 2 - cx) < 140 and x.kind in ("paragraph", "figure_text")]
        for x in sorted(near, key=lambda x: x.y0):
            if x.nlines <= 2 and len(x.text) <= 140 and upper(x.text):
                b.text = f"{b.text.strip()} {x.text.strip()}"
                b.lines = list(b.lines or []) + list(x.lines or [])
                merged_titles.add(id(x))
                break
            first = min(x.lines or [], key=lambda l: l.y0, default=None)  # 标题成了表格文字块的第一行
            if first is not None and len(first.text) <= 140 and upper(first.text) and x.nlines > 2:
                b.text = f"{b.text.strip()} {first.text.strip()}"
                x.lines = [l for l in x.lines if l is not first]
                if x.text.startswith(first.text):
                    x.text = x.text[len(first.text):].lstrip()
                x.nlines = len(x.lines)
                break
    if merged_titles:
        blocks = [x for x in blocks if id(x) not in merged_titles]
    # 摘要被页底切断（Springer 首页：摘要、作者单位占满首页，摘要最后几句排到第 2 页最前面）：接回去
    if abstract_block is not None and not abstract_block.text.rstrip().endswith(layout.TERMINAL):
        nxt = next((x for x in blocks if x.page == abstract_block.page + 1 and id(x) not in front_ids and id(x) not in title_ids and x.kind == "paragraph"), None)
        if nxt is not None and nxt.text[:1].islower() and not _is_heading_block(nxt, body):
            abstract_block.text = abstract_block.text.rstrip() + " " + nxt.text.lstrip()
            abstract_block.lines = list(abstract_block.lines or []) + list(nxt.lines or [])
            blocks = [x for x in blocks if x is not nxt]
    # --- 标题块与章节 ---
    _drop_table_header_hints(blocks, body)
    _drop_repeated_headings(blocks)
    blocks = _merge_wrapped_headings(blocks, front_ids, title_ids)
    _demote_panel_labels(blocks, body)
    standalone_sizes = sorted({round(b.size * 2) / 2 for b in blocks if id(b) not in front_ids and id(b) not in title_ids
                               and _is_heading_block(b, body) and not _heading_level_numbered(b.text.strip())[0]}, reverse=True)
    size_rank = {s: i + 1 for i, s in enumerate(standalone_sizes)}
    heading_blocks = [b for b in blocks if id(b) not in front_ids and id(b) not in title_ids and b is not abstract_block and b is not abstract_label_block
                      and _is_heading_block(b, body)]
    max_level = 0
    style_order: list[str] = []
    for b in heading_blocks:
        depth, kind = _heading_level_numbered(b.text.strip())
        style = kind if kind != "num" or depth > 1 else "num1"
        if style in ("roman", "letter", "num1") and style not in style_order:
            style_order.append(style)
    # 同时出现多种单级编号风格（I. / A. / 1.）时，按首次出现的先后确定嵌套层级
    nested = len(style_order) > 1
    for b in heading_blocks:
        depth, kind = _heading_level_numbered(b.text.strip())
        style = kind if kind != "num" or depth > 1 else "num1"
        if nested and style in style_order:
            b.level = style_order.index(style) + 1
        elif depth and kind == "num" and depth > 1 and nested:
            b.level = min(4, len(style_order) + depth - 1)
        else:
            b.level = depth or min(3, size_rank.get(round(b.size * 2) / 2, 1))
        max_level = max(max_level, b.level)
    for b in blocks:
        if b.run_in and not b.heading_hint:
            b.level = min(4, max(max_level, 1) + 1) if heading_blocks else 2

    use_toc = len(heading_blocks) < 3 and len(toc) >= 3

    sections: list[ParsedSection] = []
    passages: list[ParsedPassage] = []
    figures: list[ParsedFigure] = []
    equations: list[ParsedEquation] = []
    outline_source = "detected"
    if use_toc:
        outline_source = "toc"
        for lvl, title, pg in toc:
            sections.append(ParsedSection(len(sections), max(1, min(lvl, 4)), clean_text(str(title)), max(1, pg), "toc"))

    front_section: int | None = None
    cur_section: int | None = None
    in_refs = False
    last_ref_open = False
    refs_sec: int | None = None
    last_num = 0
    resumed = False
    numbered_refs_mode = sum(1 for x in blocks if x.kind == "paragraph" and re.match(r"\s*(?:\[\d{1,3}\]|\d{1,3}\.)\s", x.text)) >= 10
    bracket_refs = sum(1 for x in blocks if x.kind == "paragraph" and re.match(r"\s*\[\d{1,3}\]", x.text)) >= 10
    after_abstract = False
    algo_caps = [(x.page, x.y1, x.x0, x.x1) for x in blocks if x.kind == "caption" and re.match(r"(?i)\s*algorithm\b", x.text)]
    figure_passage_of: dict[int, int] = {}

    def new_section(level: int, title: str, page: int) -> int:
        sections.append(ParsedSection(len(sections), max(1, min(level, 4)), title, page, "detected"))
        return len(sections) - 1

    def add_passage(kind: str, text: str, b: Block, section: int | None) -> int:
        bbox = _to_display(page_by_no[b.page].rot, (b.x0, b.y0, b.x1, b.y1))
        runs = bold_runs(b) if kind in ("paragraph", "caption", "footnote") else []
        itl = bold_runs(b, "italic") if kind in ("paragraph", "caption", "footnote") else []
        maths = math_runs(b, page_by_no[b.page].spans) if kind in ("paragraph", "caption", "footnote") else []
        for c in b.cont if kind == "paragraph" else []:  # 跨页接上来的那一块：它的行内公式、粗体也要算
            runs = runs + bold_runs(c)
            itl = itl + bold_runs(c, "italic")
            maths = maths + math_runs(c, page_by_no[c.page].spans)
        # PDF 文字层偶尔会把同一个长数学片段连续写入多次；如果直接
        # 入库，正文和译文渲染都会把它当成真实重复。只删除短标点/空白
        # 间隔内的长数学片段重复，保留正常的变量重复和正文内容。
        text, maths = inline_math.collapse_repeated_math_text(text, maths)
        # 最后按整段正文重新做一次位置级清理：这一步会丢弃正文里被
        # 斜体字体误标成公式的单个冠词/首字母，同时保留有数学边界或
        # 明确定义语境的变量。阅读层和翻译层共用同一份结果，避免两边
        # 对公式占位符的判断不一致。
        maths = inline_math.clean_math_runs(text, maths)
        # 一个 Block 就是版面层识别出的一个原始文本块。按字符数再切
        # 会把长摘要、长正文和带有连续语义的段落拆成多个“假段落”——
        # GSM-Symbolic 的摘要就是因此被拆成两段。翻译/检索层应自行
        # 分批，不应改变阅读层的段落边界。
        # 首页 PDF 文字层有时把“正文第一行 + 页脚作者单位”放进同一个
        # block，例如 ``... (Wooldridge 1University ... 2Lapis Labs ...)``。
        # 如果整块按 front 保存，正文会被截断，下一块又会从半句话开始；
        # 先按明确的编号机构起点拆开，后续的 interposed 修复才能把正文
        # 前后两块重新合成一个自然段。只对已经被判为 front、且左侧是
        # 足够长的完整英文句子时启用，不影响正常的作者/单位行。
        passage_parts: list[tuple[str, str]] = [(kind, text)]
        if kind == "paragraph":
            split = _find_internal_paragraph_split(text)
            if split:
                passage_parts = [(kind, split[0]), (kind, split[1])]
        if kind == "front" and len(text) >= 100:
            mixed = re.search(r"(?<![A-Za-z])\d{1,2}(?=[A-Z])", text)
            if mixed:
                left, right = text[:mixed.start()].rstrip(), text[mixed.start():].lstrip()
                if len(left) >= 60 and _looks_like_affiliation(right):
                    # A common two-column/header text-layer failure puts the
                    # author line and the numbered affiliations in one block
                    # (e.g. ``...Mehrdad Farajtabar1 1Apple 2Washington...``).
                    # The left half is still front matter when it is a name
                    # list.  Treating it as a paragraph leaks authors into
                    # the article body and makes the institution look like
                    # the author line in the reader.
                    left_kind = "front" if (_looks_like_names(left) or _looks_like_author_header(left)) else "paragraph"
                    passage_parts = [(left_kind, left), ("front", right)]
        first = len(passages)
        for part_kind, chunk in passage_parts:
            passages.append(ParsedPassage(len(passages), b.page, part_kind, chunk, bbox, section,
                                          bold=[r for r in runs if r in chunk], italic=[r for r in itl if r in chunk],
                                          math=[m for m in maths if m["src"] in chunk]))
        return first

    blocks = _join_cross_page(blocks, front_ids | title_ids | front_notes | ({id(abstract_block)} if abstract_block is not None else set()))
    for b in blocks:
        pn = b.page
        if use_toc:
            idx = [s.ord for s in sections if s.page <= pn]
            cur_section = idx[-1] if idx else None
        if id(b) in title_ids or b is abstract_label_block:
            continue
        text = b.text.strip()
        if id(b) in front_notes and id(b) not in front_ids:
            add_passage("front", text, b, -1 if not use_toc else cur_section)
            continue
        if id(b) in front_ids:
            if front_section is None and not use_toc:
                front_section = -1  # 稍后统一创建“首部信息”
            if len(text) >= 3:
                # 作者、单位和邮箱属于首部信息，不应作为正文段落出现在
                # 摘要/引言之间；其它首页题录说明仍可保留为普通首部段落。
                is_author_front = (
                    id(b) in front_notes
                    or _looks_like_author_header(text)
                    or _looks_like_affiliation(text)
                    or _looks_like_names(text)
                )
                add_passage("front" if is_author_front else "paragraph", text, b,
                            -1 if not use_toc else cur_section)
            continue
        if b.kind == "footnote":
            add_passage("footnote", text, b, cur_section)
            continue
        if b is abstract_block:
            if not use_toc:
                cur_section = new_section(1, "摘要" if len(CJK_RE.findall(text)) >= 0.3 * max(1, len(re.findall(r"\w", text))) else "Abstract", pn)  # 中文论文的摘要章节叫“摘要”
            add_passage("paragraph", re.sub(r"(?i)^\s*(abstract|摘\s*要)[\s:：.—-]*", "", text), b, cur_section)
            after_abstract = True
            in_refs = False
            continue
        if not use_toc and _is_heading_block(b, body) and b.level and not (
            in_refs and not (REFERENCES_RE.match(_heading_title(text)) or APPENDIX_RE.search(_heading_title(text)) or _appendix_head(_heading_title(text)) or BACK_MATTER_RE.match(_heading_title(text)) or _strong_heading(b, text))
        ):  # 参考文献里折行的半条（“Y. Bengio. Maxout networks. In ICML, 2013.”）不是标题，别把后面的条目都截成正文
            title = _heading_title(text)
            cur_section = new_section(b.level, title, pn)
            after_abstract = False
            resumed = False
            if REFERENCES_RE.match(title):
                in_refs = True
                refs_sec = cur_section
                last_num = 0
            elif in_refs and (APPENDIX_RE.search(title) or _appendix_head(title) or BACK_MATTER_RE.match(title) or _strong_heading(b, text)):
                in_refs = False
            continue
        if b.role == "reference" and b.kind == "paragraph":
            b.ref_page = True  # 视觉划分标出的参考文献：没有 References 标题时也从这里开始
        if b.ref_page and not in_refs and b.kind == "paragraph" and _looks_like_ref_start(text) and not use_toc:
            in_refs = True  # 按内容找到的参考文献页：第一条像参考文献的段落开始，后面都是参考文献
        if b.kind in ("formula", "figure_text") or len(text) >= 3 or b.kind == "caption":
            pass
        else:
            continue
        if not use_toc and after_abstract and not b.run_in and b.kind == "paragraph" and abstract_block is not None and b.page == abstract_block.page and b is not abstract_block                 and b.col == abstract_block.col and abstract_block.lines and b.lines and layout.line_font(b.lines[0]) == layout.line_font(abstract_block.lines[0])                 and abs(b.size - abstract_block.size) < 0.3 and b.y0 > abstract_block.y1:
            pass  # 摘要被图隔成两截（ResNet）：同栏、同字体字号的后一截仍属摘要，不另开“正文”
        elif not use_toc and after_abstract and not b.run_in:
            cur_section = new_section(1, "正文", pn)
            after_abstract = False
        # 算法框里的粗体词（Notation:、Input:）是伪代码的关键字，不是小节标题：位于“Algorithm N”表题下面一屏之内、同一栏的块
        # 算法框的 figure_text bbox 常从标题基线略微往上开始（标题本身会
        # 与框的上边重叠），不能因为 y0 比题注 y1 高十几个点就把算法隐藏。
        # 只看同页、同栏横向重叠和有限垂直范围，避免把普通图内文字误纳入正文。
        in_algo = any(c[0] == pn and -30 < b.y0 - c[1] < 420 and b.x1 > c[2] and b.x0 < c[3] for c in algo_caps)
        if b.run_in and re.fullmatch(r"(?i)(?:input|output|require|ensure|return|initialize|initialise|procedure|notation|theorem|lemma|proposition|corollary|proof|definition|remark|example|claim|conjecture|assumption|fact|property)s?(?:\s*[\dA-Z][\dA-Za-z.\-]*)?", b.run_in.strip(" .:")):
            in_algo = True  # 伪代码的关键字（Input: / Output: / Require:）不是小节标题，哪怕“Algorithm N”的表题排在框的下面
        if b.run_in and re.fullmatch(r"(?i)(?:conceptuali[sz]ation|data curation|formal analysis|funding acquisition|investigation|methodology|project administration|resources|software|supervision|validation|visuali[sz]ation|writing\s*[–-]\s*(?:original draft|review\s*(?:&|and)\s*editing))", b.run_in.strip(" .:：")):
            in_algo = True  # 作者贡献里的 CRediT 角色（“Conceptualization: 姓名, 姓名.”）不是小节标题
        if b.run_in and re.fullmatch(r"(?i)(?:key\s*words?|index terms)", b.run_in.strip(" .:：")):
            in_algo = True  # “Keywords:” 是关键词行的标签，不是小节标题
        # 行首粗体短语后面紧接实质正文时，它是 run-in 小标题，不是独立章节。
        # 保留在同一段里，既不污染目录，也不会把原文/译文拆成“标题 + 半句话”。
        if b.run_in and not in_refs and not in_algo and _prose_like(text):
            # 某些 PDF 的 run-in 标题已经包含在 b.text 的第一行里；
            # 再补一次会生成“Finding 3: Finding 3: …”这类重复标题。
            # 只有标题尚未出现在正文文本开头时才补回。
            already_has_run_in = text.casefold().startswith(b.run_in.strip().casefold())
            if already_has_run_in:
                b.run_in = ""
            else:
                first_line = b.lines[0].text.strip() if b.lines else ""
                suffix = first_line[len(b.run_in):].lstrip() if first_line.startswith(b.run_in) else ""
                punctuation = suffix[:1] if suffix[:1] in ".:：" else "."
                text = f"{b.run_in}{punctuation} {text}".strip()
        if text == "" or (re.fullmatch(r"[\d\W]+", text) and b.kind != "formula"):
            continue
        if b.kind == "figure_text" and in_refs and text[:1].islower():
            # 参考文献页底的续行偶尔会随图片/区域文字一起返回成
            # figure_text。若它紧贴同页上一条参考文献，就先恢复为正文块，
            # 让下面的“未结束参考文献续行”逻辑把它并回原条目；不要把
            # 这类作者/标题续行丢进隐藏的图内文字。
            previous_ref = next((q for q in reversed(passages) if q.kind == "reference" and q.page == pn), None)
            if previous_ref is not None and b.y0 - previous_ref.bbox[3] <= 2.5 * max(body, b.size):
                b.kind = "paragraph"
                b.ref_page = True
        if b.kind == "formula":
            o = add_passage("formula", text, b, cur_section)
            equations.append(ParsedEquation(pn, _to_display(page_by_no[pn].rot, (b.x0, b.y0, b.x1, b.y1)), b.eq_number, text, o))
        elif b.kind == "figure_text":
            # 有些 PDF（尤其 IEEE 双栏论文）把算法框整体标成 figure_text，
            # 结果阅读器按“图内文字”隐藏，算法明明在 PDF 里却不出现在识别内容。
            # 通过位置上的 Algorithm 题头或算法标题本身识别，转为正文结构；
            # 不依赖具体算法名称，也不把普通图例/图内文字放进正文。
            block_cx = (b.x0 + b.x1) / 2
            block_cy = (b.y0 + b.y1) / 2
            in_detected_algorithm = any(
                r.kind == "algorithm" and r.contains_point(block_cx, block_cy, pad=5.0)
                for r in page_by_no[pn].regions
            )
            is_algorithm_block = (
                in_algo
                or re.match(r"(?i)^\s*(?:algorithm|算法)\s+(?:\d+|[IVXLCDM]+)\s*[:：.]", text) is not None
            )
            # 有明确算法区域时，伪代码保留为图内文字并由 Algorithm 实体展示，
            # 不能再把它和区域下方的正文合并成一个普通段落。没有检测到区域
            # 时才沿用旧的保底策略，把算法文字恢复到正文流，避免丢内容。
            if is_algorithm_block and not in_detected_algorithm:
                add_passage("paragraph", text, b, cur_section)
            else:
                figure_passage_of[id(b)] = add_passage("figure_text", text, b, cur_section)
        elif b.kind == "caption":
            add_passage("caption", layout.clean_caption_text(text), b, cur_section)
        else:
            m_num = re.match(r"\s*\[?(\d{1,3})[\].]\s", text)
            author_year_again = (
                not in_refs and refs_sec is not None and not last_num and not m_num and len(text) > 40
                and bool(_AUTHOR_YEAR_START.match(text)) and bool(re.search(r"\((?:19|20)\d{2}[a-z]?\)|[;.,]\s*(?:19|20)\d{2}[a-z]?\s*[;.:]|\b(?:19|20)\d{2}\s*;\s*\d", text))
            )  # 作者-年份体：“Tricomi, E., Balleine, B. W., … (2009).”
            cont_again = not in_refs and refs_sec is not None and last_ref_open and text[:1].islower() and len(text) > 40  # 上一条没写完、这一段小写开头：右栏顶上被说明挤开的续行
            if cont_again or author_year_again or (not in_refs and refs_sec is not None and last_num and m_num and int(m_num.group(1)) == last_num + 1 and len(text) > 40):
                # Frontiers 两栏页：参考文献前半在左栏底部，右栏顶上是“伦理声明、基金”等文末说明，后半在它们下面。
                # 编号接着上一条往下数的，仍是参考文献，挂回“参考文献”那一节
                in_refs = True
                resumed = True
            if in_refs and (BACK_MATTER_RE.match(text) or BIO_RE.match(text)):
                in_refs = False  # 参考文献到此为止
            label = in_refs and (len(text) < 40 or len(_SCORE_LABEL.findall(text)) >= 2) and not _YEAR_ANY.search(text)
            if in_refs and ((last_ref_open and (text[:1].islower() or numbered_refs_mode)) or (numbered_refs_mode and text[:1] == "(")) and not label and not _looks_like_ref_start(text):
                # 上一条参考文献没写完（没有年份、没有句号结尾），这一段小写开头：它折到下一页的续行，并回上一条
                prev_ref = next((q for q in reversed(passages) if q.kind == "reference"), None)
                if prev_ref is not None:
                    prev_ref.text = prev_ref.text.rstrip() + " " + text
                    last_ref_open = _ref_unfinished(prev_ref.text)
                    continue
            if in_refs and (bracket_refs or not _YEAR_ANY.search(text)) and not _looks_like_ref_start(text):
                # 方括号编号的参考文献里，不以 [n] 开头的段落（续行已在上面并回）就不是条目：图里的句子再带着年份也一样。参考文献之间、之后夹着的图（IEEE 把图放在文末；Attention 的附录是注意力可视化，里面全是词）里的检测标签
                # （“person : 0.998”）、图内文字、附录页的标题行，都不是参考文献条目
                add_passage("figure_text" if label or len(text.split()) >= 8 else "paragraph", text, b, cur_section)
                continue
            if in_refs:
                last_ref_open = _ref_unfinished(text)
                if m_num:
                    last_num = int(m_num.group(1))
            add_passage("reference" if in_refs else "paragraph", text, b, refs_sec if (in_refs and resumed and refs_sec is not None) else cur_section)

    # 参考文献页的文字偶尔会被区域模型单独标成 figure_text/paragraph，
    # 尤其是超长作者表、URL 续行和跨文本块的参考文献。没有真实图/表
    # 占位区域时，这些内容不可能是图内文字；统一恢复为 reference，
    # 让参考文献解析器按版面边界继续拼接，避免作者、标题或页码被隐藏。
    ref_visual_pages: set[int] = set()
    ref_visual_boxes: dict[int, list[tuple[float, float, float, float]]] = {}
    for fig in figures:
        if fig.kind not in {"figure", "table"}:
            continue
        ref_visual_pages.add(fig.page)
        ref_visual_boxes.setdefault(fig.page, []).append(fig.bbox)

    def overlaps_visual(passage: ParsedPassage) -> bool:
        for x0, y0, x1, y1 in ref_visual_boxes.get(passage.page, []):
            ix = max(0.0, min(passage.bbox[2], x1) - max(passage.bbox[0], x0))
            iy = max(0.0, min(passage.bbox[3], y1) - max(passage.bbox[1], y0))
            area = ix * iy
            p_area = max(1.0, (passage.bbox[2] - passage.bbox[0]) * (passage.bbox[3] - passage.bbox[1]))
            if area / p_area >= 0.2:
                return True
        return False

    if refs_sec is not None:
        for passage in passages:
            if passage.section_ord != refs_sec or not passage.text.strip():
                continue
            if passage.kind in {"figure_text", "paragraph", "footnote"} and not overlaps_visual(passage):
                passage.kind = "reference"

    # 参考文献页仍可能存在少量残留的 figure_text。它会紧贴上一条
    # reference，下面再按坐标恢复 section，并保留原有的续行逻辑。
    for passage_index, passage in enumerate(passages):
        if passage.kind != "figure_text" or not passage.text[:1].islower():
            continue
        previous = next((q for q in reversed(passages[:passage_index])
                         if q.kind == "reference" and q.page == passage.page), None)
        if previous is None:
            continue
        gap = passage.bbox[1] - previous.bbox[3]
        horizontal = min(passage.bbox[2], previous.bbox[2]) - max(passage.bbox[0], previous.bbox[0])
        passage_height = max(1.0, passage.bbox[3] - passage.bbox[1])
        if gap <= 2.5 * max(body, passage_height) and horizontal > 0:
            passage.kind = "reference"
            passage.section_ord = previous.section_ord

    # 首部信息章节（放在最前，序号整体后移）
    if any(p.section_ord == -1 for p in passages):
        for s in sections:
            s.ord += 1
        sections.insert(0, ParsedSection(0, 1, "首部信息", 1, "detected"))
        for p in passages:
            if p.section_ord == -1:
                p.section_ord = 0
            elif p.section_ord is not None:
                p.section_ord += 1

    # 三线表的表头可能被 PDF 文字层排在上边线外：先把它并入表格区域，
    # 再创建 figure/table 实体，保证默认显示的表格原图包含完整表头。
    _expand_table_regions_with_headers(pages, passages, body)

    # 图/表实体：把图区域与最近的图注关联
    cap_passages =[p for p in passages if p.kind == "caption"]
    for pg in pages:
        # 绘图对象的内部顺序不稳定；关联题注时也必须先按页面视觉顺序
        # 处理，否则底部大图可能先“借走”上方小图的题注。
        region_items = sorted(
            enumerate(pg.regions),
            key=lambda item: (
                round(_to_display(pg.rot, (item[1].x0, item[1].y0, item[1].x1, item[1].y1))[1], 2),
                round(_to_display(pg.rot, (item[1].x0, item[1].y0, item[1].x1, item[1].y1))[0], 2),
            ),
        )
        caption_claims: dict[int, list[tuple[float, float, float, float]]] = {}
        for ri, reg in region_items:
            disp = _to_display(pg.rot, (reg.x0, reg.y0, reg.x1, reg.y1))
            best, best_d = None, 80.0
            for p in cap_passages:
                if p.page != pg.no:
                    continue
                # 同一题注可以服务同一水平带的多个子图（例如 (a)(b)(c)），
                # 但不能被上下两个独立图重复使用。后者会把 Figure 16
                # 错挂到下方的 Figure 17 区域，产生重复编号。
                previous_claims = caption_claims.get(p.ord, [])
                if previous_claims:
                    rh = max(1.0, disp[3] - disp[1])
                    shared_row = any(
                        max(0.0, min(disp[3], old[3]) - max(disp[1], old[1]))
                        >= 0.5 * min(rh, max(1.0, old[3] - old[1]))
                        for old in previous_claims
                    )
                    if not shared_row:
                        continue
                # 一个页面上的表格后面常紧接另一张图。若已经检测出明确的
                # table 区域，普通图形区域不能再“借用”上方的 Table 题注，
                # 否则同一个 Table N 会生成两个实体，图内文字也会挂错表。
                caption_is_table = bool(re.match(r"(?i)\s*(?:table|表)\b", p.text))
                if caption_is_table != reg.table:
                    # 表格题注有时位于表格下方，而 MinerU/矢量区域检测把
                    # 真实表格区域标成普通 figure。允许这个明确的“表格在上、
                    # 表注在下”的几何关系参与匹配；其它类型不放宽，避免
                    # 普通正文把题注借走。
                    table_above_caption = (
                        caption_is_table
                        and not reg.table
                        and p.bbox[1] >= disp[3] - 2
                        and p.bbox[1] - disp[3] <= 28
                    )
                    if not table_above_caption:
                        continue
                # 图区域和图注紧挨着时，边界可能差零点几个点甚至略有重叠（Springer 的图注就贴在图下沿），留 8pt 容差
                below = p.bbox[1] - disp[3]
                above = disp[1] - p.bbox[3]
                overlap = min(p.bbox[2], disp[2]) - max(p.bbox[0], disp[0])
                # 有些论文把 Figure/Table 题注放在带底色的矢量文本框内部，
                # 例如附录中的提示词模板。此时题注既不在图框下方也不在上方，
                # 但它仍是该视觉实体的正式锚点；只在题注与区域水平重叠且
                # 题注中心落入区域时关联，避免把普通正文引用误挂到图片上。
                caption_center_y = (p.bbox[1] + p.bbox[3]) / 2
                inside_caption = (
                    overlap > 20
                    and disp[1] - 1 <= caption_center_y <= disp[3] + 1
                    and p.bbox[0] >= disp[0] - 2
                    and p.bbox[2] <= disp[2] + 2
                )
                if inside_caption:
                    d = 0.0
                else:
                    d = max(below, 0.0) if -8.0 <= below < best_d else (max(above, 0.0) if -8.0 <= above < best_d else None)
                if d is not None and overlap > 20 and d < best_d:
                    best, best_d = p, d
            # 算法框的题注常常位于框的上边界内部（IEEE 模板把
            # “Algorithm N: …” 作为算法框第一行），而不是像普通图注一样
            # 排在图片下方。它仍然是该图块的唯一锚点；不关联会让算法
            # 题注单独出现在正文里，而真正的算法区域被隐藏成 figure_text。
            # 只对明确的 Algorithm/算法题注启用，且要求同页、水平重叠、
            # 题注基线落在区域内，避免普通正文误挂到图片上。
            if best is None:
                algo_candidates = []
                for p in cap_passages:
                    if p.page != pg.no or not re.match(r"(?i)\s*(?:algorithm|算法)\b", p.text):
                        continue
                    overlap = min(p.bbox[2], disp[2]) - max(p.bbox[0], disp[0])
                    inside_y = disp[1] - 4 <= (p.bbox[1] + p.bbox[3]) / 2 <= disp[3] + 4
                    if overlap > 20 and inside_y:
                        area = max(0.0, min(p.bbox[2], disp[2]) - max(p.bbox[0], disp[0])) * max(
                            0.0, min(p.bbox[3], disp[3]) - max(p.bbox[1], disp[1])
                        )
                        algo_candidates.append((area, p))
                if algo_candidates:
                    best = max(algo_candidates, key=lambda x: x[0])[1]
            kind = "table" if best and re.match(r"(?i)\s*(table|表)", best.text) else "figure"
            label = None
            if best:
                m = re.match(r"(?i)\s*((?:extended data |supplementary )?(?:fig(?:ure)?\.?|table|algorithm|图|表)\s*[\dA-Z一二三四五六七八九十]+)", best.text)
                label = m.group(1).strip() if m else None
                caption_claims.setdefault(best.ord, []).append(disp)
            figures.append(ParsedFigure(pg.no, disp, kind, label, best.ord if best else None))

    # 一个页面上的多个图/表不能使用 PDF 绘图对象的内部顺序：对象流常常
    # 先写底部图，导致阅读器侧栏出现 Figure 6、Figure 5 的倒序。按显示
    # 坐标稳定排序；同一行的子图再按从左到右排列，保持 (a)(b)(c) 顺序。
    figures.sort(key=lambda f: (f.page, round(f.bbox[1], 2), round(f.bbox[0], 2)))
    collapse_duplicate_labeled_figures(figures)
    drop_table_caption_shadow_regions(figures, passages)

    # 图版面里的数字堆砌/标签堆砌/子图标题不是正文：改成 figure_text（不进入正文阅读流，也不参与正文检索）
    datablocks.filter_equations(
        equations, passages, figures, lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v)
    )
    datablocks.reclassify(passages, figures, lambda o, k: getattr(o, k), lambda o, v: setattr(o, "kind", v))
    # 图、表不切断正文，并紧跟在首次提到它的段落后面（会重新编号：ord 就是阅读顺序）
    reflow.reflow(passages, figures, equations)
    # 第一次重排可能只改变了图表组的相对位置；位置改变后，原本隔着图表组
    # 的正文续段才会相邻。再跑一遍纯阅读流收敛，覆盖“图表已经在正确位置、
    # 但正文仍被切开”的情况，同时由 reflow 同步公式/图表引用序号。
    reflow.reflow(passages, figures, equations)
    # Keep the final parser result consistent even when an earlier reflow pass
    # has already changed the object stream: publication metadata and abstract
    # continuations are classified once more immediately before serialization.
    if reflow._repair_caption_and_front_fragments(passages, figures):
        reflow.reflow(passages, figures, equations)

    # 自动补出的“正文”章节里一个段落也没有（摘要之后第一块被丢掉/归进了别处）：目录里多一行点不到内容的条目，去掉并重排序号
    used = {p.section_ord for p in passages if p.section_ord is not None}
    empty_body = {s.ord for s in sections if s.title == "正文" and s.ord not in used}
    if empty_body:
        sections[:] = [s for s in sections if s.ord not in empty_body]
        remap = {s.ord: i for i, s in enumerate(sections)}
        for s in sections:
            s.ord = remap[s.ord]
        for p in passages:
            if p.section_ord is not None:
                p.section_ord = remap.get(p.section_ord, p.section_ord)

    normalize_section_hierarchy(sections)
    full_text = " ".join(p.text for p in passages[:200])
    title_text = " ".join(b.text for b in sorted(title_blocks, key=lambda b: (b.y0, b.x0)))
    title_text = re.sub(r"(?<=[一-鿿，、：；！？）》」”])\s+(?=[一-鿿（《「“])", "", title_text)  # 标题折行处，汉字之间不该有空格
    # 作者解析需要保留原始单位编号（如 ``1Apple 2Washington...``）来判断
    # 作者名单与机构的边界。此前先删掉小字号上标再交给 metadata.py，
    # 会抹掉唯一的结构证据，导致机构首词被误当成作者。
    author_texts = [b.text for b in p1 if id(b) in front_ids and id(b) not in side_ids
                    and not (b.run_in or '').lower().startswith('editor') and id(b) not in meta_ids
                    and not re.search(r"(?i)\(\s*received\s+\d", b.text)
                    # 混合首部块本身含有 Department/University 等机构词，
                    # 但其中仍有完整作者名单；不能用机构词把它排掉。
                    and (not _looks_like_affiliation(b.text) or _looks_like_author_header(b.text))
                    and not re.search(r"(?i)\b(?:proceedings|conference|copyright|pmlr|symposium|workshop)\b", b.text)
                    and (b.size >= 0.88 * body or _looks_like_names(b.text)
                         or (bool(title_blocks) and 0 <= b.y0 - max(t_.y1 for t_ in title_blocks) <= 80
                             and re.match(r"[A-Z][A-Z.\-']+(?:\s+[A-Z][A-Z.\-']+){1,3}\s", b.text) is not None))
                    and len(b.text) <= 2500][:40]
    abstract = None
    if abstract_block is not None:
        abstract = re.sub(r"(?i)^\s*(abstract|摘\s*要)[\s:：.—-]*", "", abstract_block.text).strip()[:3000]
    else:
        abstract = _find_abstract(passages, sections)
    # 摘要常被排成每行一个“段落”（居中、窄栏的 arXiv 版式）：只取到一行就太短了，改用“摘要”章节下全部的段落
    if abstract_block is not None:
        alt = _find_abstract(passages, sections)
        zh = lambda t: len(re.findall(r"[一-鿿]", t)) / max(1, len(t))  # noqa: E731
        keep_zh = bool(abstract) and zh(abstract) > 0.5 and zh(alt or "") < 0.2  # 中文摘要已经取到：别被后面更长的英文摘要顶掉
        if alt and not keep_zh and (len(alt) > len(abstract or "") + 40 or _looks_like_names((abstract or "")[:400])):
            abstract = alt
    if abstract and _looks_like_names(abstract[:400]):
        abstract = None  # 取到的是作者名单：宁可没有摘要，也不把名单当摘要
    md = extract_metadata(
        meta_raw, title_text, author_texts, cover_text + " " + " ".join(p.text for p in passages if p.page <= fno + 1), abstract,
    )
    # 题目使用 small caps 时，PDF 文字层常把它保存成全大写字符串；从
    # 首页字形大小恢复可见的大小写，真正的全大写标题没有两级字形模式，
    # 因而保持原样。
    md.title = restore_small_caps_title(md.title, doc[fno - 1])
    for p in passages:
        if p.page in ocr_done:
            p.source = "ocr"
    warnings = []
    if ocr_done:
        warnings.append(f"其中 {len(ocr_done)} 页的文字由本地 OCR 识别，可能有识别错误，请以原文为准。")
    if needs_ocr:
        warnings.append(f"另有 {len(needs_ocr)} 页是没有文字层的扫描页，尚未识别。")
    return ParsedDoc(
        page_count=doc.page_count, pages=page_sizes, sections=sections, passages=passages, metadata=md,
        language=detect_language(full_text), has_text_layer=True,
        outline_source=outline_source if sections else "none", figures=figures, equations=equations,
        needs_ocr=needs_ocr, ocr_pages=sorted(ocr_done), warnings=warnings,
    )


def _looks_like_names(text: str) -> bool:
    """一段文字是不是作者名单/单位/邮箱：几乎每个词都大写开头、没有小写开头的普通词，或者含邮箱。"""
    # 作者名后的单位上标可能是独立数字（“Chi Wang 6”），也可能紧贴词尾
    # （“Wang6”）。先去掉这类标记再判断大小写，不能让它把第二行作者误判成正文。
    clean = re.sub(r"(?<![A-Za-z])\d{1,2}(?![A-Za-z])", " ", text)
    clean = re.sub(r"(?<=[A-Za-z])\d{1,2}(?=(?:\s|$))", " ", clean)
    words = clean.split()
    if "@" in clean and len(words) <= 40:
        return True
    if re.search(r"\bet\s+al\b\.?", clean) and len(words) <= 12:
        return True  # “B. P. Abbott et al.*”：合作组论文只写第一作者加 et al.
    if len(words) < 4:
        return False
    # 逗号隔开的一串姓名（“Jack W. Rae, Sebastian Borgeaud, Diego de Las Casas, …”）：每一段 2-5 个词、首尾词大写开头
    parts = [p.strip() for p in re.split(r"\s*(?:,|;|\band\b|&)\s*", re.sub(r"[∗*†‡§¶⋆★☯✉]+", "", clean)) if p.strip()]
    if len(parts) >= 4:
        ok = sum(1 for p in parts if 2 <= len(p.split()) <= 5 and p.split()[0][:1].isupper() and p.split()[-1][:1].isupper())
        if ok / len(parts) >= 0.85:
            return True
    words = [w for w in words if w.lower() not in ("and", "&", "und", "et", "y", "und")]  # 作者之间的连接词不算普通词（“T. Kalewicz and V. Bommier”）
    if len(words) < 3:
        return False
    cap = sum(1 for w in words if w[:1].isupper() or w[:1] in "∗†‡*&")
    return cap / len(words) > 0.8 and not re.search(r"[a-z]{3,} [a-z]{3,} [a-z]{3,}", clean)


def _repair_author_front_passages(passages: list[ParsedPassage]) -> None:
    """Keep author-line continuations in the header, even in magazine layouts.

    Nature/IEEE layouts can interleave a left metadata column (Received /
    Accepted / Published) with a right author column.  The final one or two
    author lines then look like ordinary short paragraphs to the block
    classifier.  Use the first long page-one paragraph as the abstract/body
    boundary and promote only short, name-like lines before it.
    """
    page_one = [p for p in passages if p.page == 1]
    if not page_one:
        return
    body_start = next(
        (p.bbox[1] for p in page_one if p.kind == "paragraph" and len((p.text or '').strip()) >= 220),
        None,
    )
    if body_start is None:
        return
    author_tail = re.compile(
        r"(?i)^\s*(?:&\s*)?[A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){1,4}\s*\d{0,2}\s*$"
    )
    for p in page_one:
        text = (p.text or '').strip()
        if p.kind != "paragraph" or p.bbox[1] >= body_start or not text or len(text) > 260:
            continue
        if _looks_like_names(text) or author_tail.fullmatch(text):
            p.kind = "front"
        elif re.fullmatch(r"(?i)(?:article|https?://\S+)", text):
            p.kind = "front"


def _find_abstract(passages: list[ParsedPassage], sections: list[ParsedSection]) -> str | None:
    for s in sections:
        if re.fullmatch(r"(?:\d+\.?\s*)?(abstract|摘\s*要)\s*", s.title.strip().lower()):
            texts = [p.text for p in passages if p.section_ord == s.ord and p.kind == "paragraph"
                     and not re.match(r"(?i)\s*(keywords?|key\s*words|index terms|关键词|关键字)\b", p.text)]
            while texts and _looks_like_names(texts[0]):  # 摘要前面混进来的作者名单、单位、邮箱不是摘要
                texts = texts[1:]
            if texts:
                joined = " ".join(texts)
                joined = re.sub(r"(?<=[a-z])- (?=[a-z])", "", joined)  # 行末连字符的折行接回去
                return joined[:3000]
    for p in passages:
        if p.page <= 2 and p.kind == "paragraph" and re.match(r"(?i)(abstract[\s.:—-]|摘\s*要)", p.text):
            return re.sub(r"(?i)^(abstract[\s.:—-]*|摘\s*要[\s:：.]*)", "", p.text)[:3000]
    for s in sections:  # 没有摘要、正文以 Summary 开头（JOSS）：Summary 下第一段当摘要
        if s.page <= 2 and re.fullmatch(r"(?i)(?:\d+\.?\s*)?(?:executive\s+)?summary\s*", s.title.strip()):
            texts = [p.text for p in passages if p.section_ord == s.ord and p.kind == "paragraph" and len(p.text) >= 120]
            if texts:
                return texts[0][:3000]
    return None
