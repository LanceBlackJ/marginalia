"""Canonical reading data used by the text reader.

The parser may produce several *candidates* for one piece of text (native PDF
text, MinerU, local formula recognition and visual review).  The UI must not
guess again from the final plain text: doing so is what made articles render
different formulas in the source and translated paragraphs.  This module is
the small boundary between candidates and display data.

Only a formula carrying the current review marker is promoted to a ``math``
node.  Everything else remains text and can be sent to the review queue or
shown as the original PDF/vector fallback by the reader.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable

from .parsing import inline_math


@dataclass(frozen=True)
class InlineNode:
    kind: str
    text: str
    tex: str | None = None
    status: str = "plain"
    start: int | None = None
    end: int | None = None

    def as_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {"kind": self.kind, "text": self.text, "status": self.status}
        if self.tex is not None:
            value["tex"] = self.tex
        if self.start is not None and self.end is not None:
            value["start"] = self.start
            value["end"] = self.end
        return value


def _span(text: str, src: str, tex: str | None, start: int = 0) -> tuple[int, int] | None:
    """在正文里定位公式片段，容忍 LaTeX↔Unicode/空白/脚本表示差异。

    只使用阅读器已经复核/认可的候选（调用方已做安全过滤），在表示不一致
    （``\\theta`` ↔ ``θ``、``s_i`` ↔ ``s_{i}``、``V(s)`` ↔ ``V (s)`` 等）
    时仍把它精确映射回正文原位置；映射基于字符级对应，不凭空扩到无关文字，
    也不会把普通正文当成公式。找不到才返回 None。
    """
    if not src:
        return None
    return inline_math.locate_math_span(text, src, tex, start)


# 候选里能表明“这是公式”的结构信号：下标/上标、LaTeX 命令、希腊字母、运算符。


def _looks_like_prose_word(span_text: str) -> bool:
    """该跨度里的原文是否像“普通英文单词/数字”，而没有真实数学结构。

    定位容忍 ``_``/``^``/命令 被指纹折叠（``d^i`` → ``di``），但一团纯字母数字
    在正文里更像英文单词而不是公式。当候选本身带有数学结构时，命中的跨度必须是
    ``d^i``/``s_i``/``\\hat{A}`` 这种带结构的形态，不能是 “di”/“si” 这类纯单词。
    """
    if not span_text:
        return False
    for ch in span_text:
        if ch == "_" or ch == "^" or ch == "\\":
            return False
        if ch.isalpha() and not ch.isascii():
            return False  # 非 ASCII：可能是希腊字母/数学符号
    return all(ch.isalnum() for ch in span_text) and any(ch.isascii() for ch in span_text)


# 单字母公式候选的逐处语境判定：lorcid 单字母候选（``src``/``tex`` 是一个字母，
# 可能是 ``s``/``w``/``p``/``V``，也可能是希腊 ``θ``/``γ``）既可能是真公式变量
# （``where x``、``x is ...``、``V(s)``、``x = ...`` 定义/数学语境），也可能是
# 正文字母（冠词 ``a``、词内字母）。这类候选数量少、歧义高，逐处用项目已有的
# 语境规则 ``_likely_plain_single_letter`` 判断该处该不该渲染，避免把它们一刀切
# 当成噪声丢掉（丢掉了 ``V(s)`` 里的变量、也避免了把 ``a node`` 的冠词渲染掉）。
# ``_likely_plain_single_letter`` 返回 True 表示“只是正文”，False 表示“是变量”。
_SINGLE_LETTER_CTX = None  # 延迟初始化：正则边界符


def _require_single_letter_ctx(text: str) -> None:
    global _SINGLE_LETTER_CTX
    if _SINGLE_LETTER_CTX is None:
        _SINGLE_LETTER_CTX = re.compile(
            r"(?<![A-Za-z0-9_\u0370-\u03ff])([A-Za-z\u0370-\u03ff])(?![A-Za-z0-9_\u0370-\u03ff])"
        )


# 跟在歧义字母（``a``/``A``/``I``）后面不构成“变量”的前置词：若歧义字母后紧跟
# 一个普通英文单词（而不是数学标点/运算符/定义动词），那它是英文冠词/代词，
# 不是变量。真正作为变量的 ``a`` 后面只会接数学边界（``,``/``)``/``=``/运算符）
# 或定义动词（``where a is``、``let a be``）。
_DEF_VERB_AFTER = frozenset({"is", "are", "was", "were", "be", "being",
                             "denote", "denotes", "denoting", "represent",
                             "represents", "representing", "as", "a", "an"})


def _risky_followed_by_plain_word(text: str, a: int, b: int, letter: str) -> bool:
    """歧义字母（a/A/I）后紧跟普通英文名词 → 是冠词/代词，不渲染。

    视觉模型对整段裁剪图会把斜体词（如 ``a backpropagation`` 里斜体的
    ``backpropagation``）误判成变量，连带把冠词 ``a`` 也判成变量。此时按“变量
    后面不直接跟普通英文名词”这一事实兜底：``a backpropagation``、``a model``、
    ``a node`` 里 ``a`` 是冠词。
    """
    rest = text[b:]
    m = re.match(r"\s*([A-Za-z]{2,})", rest)
    if not m:
        return False
    word = m.group(1).lower()
    return word not in _DEF_VERB_AFTER


def _single_letter_occurrences(text: str, letter: str, verified: bool = False) -> list[tuple[int, int]]:
    """返回正文中 `letter` 作为“孤立单字母”出现的所有位置（每个都是变量语境）。

    只匹配没有被其它字母/数字包裹的单字母（``(?<!.)x(?!.)``），这样 ``process``
    里的 ``s``、``a node`` 的冠词 ``a`` 不会被命中；命中的每个位置再用项目既有的
    语境规则 ``_likely_plain_single_letter`` 复核——它是专门判定“孤立字母是正文
    还是变量”的函数（``where x`` / ``let x`` / ``x is`` / 紧邻数学边界符算变量）。

    ``verified=True`` 表示这个单字母已被视觉模型确认为数学变量（``ai_checked``）：
    视觉是比规则更可靠的判定（规则对 ``original input x`` 这类“名词 + 变量”歧义
    判不准），因此直接按变量渲染所有孤立出现，跳过 ``_likely_plain_single_letter``
    的“正文”否决。``a``/``I`` 这类本身也是英文冠词/代词的字母除外——它们歧义最高，
    即使视觉说像变量也仍走规则把关，避免把 ``a node`` 的冠词渲染成公式。
    """
    if not text or not letter:
        return []
    _require_single_letter_ctx(text)
    pat = _SINGLE_LETTER_CTX
    # 既是变量又常当英文冠词/代词的字母：视觉确认也不能绕过正文守卫。
    risky = letter in ("a", "A", "I")
    out: list[tuple[int, int]] = []
    for m in pat.finditer(text):
        if m.group(1) != letter:
            continue
        a, b = m.span()
        if verified and not risky:
            out.append((a, b))  # 视觉已确认是变量：全部按变量渲染
            continue
        if verified and risky and _risky_followed_by_plain_word(text, a, b, letter):
            continue  # 视觉误判冠词（``a backpropagation``）：后接普通英文名词，按正文
        if not inline_math._likely_plain_single_letter(text, a, b):
            out.append((a, b))  # 语境判定为“变量”，渲染
    return out


# 自动补齐用的定义动词：``x is ...`` / ``x denotes ...`` / ``x represents ...``。
_DEF_VERBS = frozenset({"is", "are", "was", "were", "denote", "denotes", "denoting",
                        "represent", "represents", "representing", "being", "be"})
# 自动补齐用的前置定义词：``where x ...`` / ``let x ...`` / ``denote x ...``。
# 只保留“直接引出变量”的强定义词；``with``/``given``/``for``/``as``/``consider``
# 等词在正文里常见于普通短语（``with a ...``、``given a ...``、``as a ...``），
# 会把冠词 ``a`` 误判成变量（如 ``provided it with a diverse set``），故不使用。
_DEF_PREFIX = frozenset({"where", "let", "denote", "denotes", "define",
                         "defines", "variable", "parameter"})
# 自动补齐时必须排除的限定词/冠词：``where a node``、``let the``、``define this``
# 里紧跟定义词的 ``a``/``the``/``this`` 是冠词，不是变量。这些只有在“已有候选”
# 背书时才值得渲染，无候选的自动补齐一律跳过，避免 ``where a susceptible node``
# 把冠词 ``a`` 误判成变量。
_DETERMINERS = frozenset({
    "a", "an", "the", "this", "that", "these", "those", "each", "every", "both",
    "either", "neither", "some", "any", "no", "all", "many", "much", "few",
    "several", "other", "another", "such", "which", "what", "its", "our", "their",
})
# “名词引出变量”的强信号词：``original input x`` / ``a state s`` / ``action a`` /
# ``observation o`` 这类“专有名词+孤立单字母”是论文里引入/命名变量的最常见句式。
# 紧跟这类名词的孤立字母即便后接逗号（如 ``… original input x, action sequence …``）
# 也几乎总是变量；冠词、普通正文不会这样命名变量，因此这条规则即使后接逗号也
# 认定是变量，避免 ``input x`` 被 ``_DEF_PREFIX`` 漏判而丢成纯文本。
_VARIABLE_NOUNS = frozenset({
    "input", "state", "action", "observation", "number", "node", "sequence",
    "token", "parameter", "variable", "feature", "label", "position", "dimension",
    "index", "vector", "matrix", "component", "term", "step", "weight", "score",
    "embedding", "sentence", "word", "name", "id", "rate", "threshold",
})


def _auto_complete_variable(text: str, a: int, b: int) -> bool:
    """更严格的“无候选自动补齐”判定：只认清楚的定义语境，避免误伤普通散文。

    普通候选版本（``_likely_plain_single_letter``）允许“紧邻逗号”（``s, w`` 里
    的 ``w``）算变量——那是给“已有候选”的公式用的，够安全。但自动补齐是凭空
    生成变量（没有候选背书），必须更保守：逗号不算数学边界，否则 ``a, b and c``
    这种枚举里的冠词/词头会被误渲染。这里只认：数学运算符紧邻、或明显的定义
    动词（``x is``/``x denotes``）、或前置定义词（``where x``/``let x``）。
    """
    letter = text[a:b].strip()
    if len(letter) != 1 or not letter.isalpha():
        return False
    # “名词引出变量”：紧接 _VARIABLE_NOUNS 专有名词的孤立单字母（即使后接逗号）
    # 认定为变量。这是论文里引入/命名变量的最常见句式（``original input x`` /
    # ``each node v``），且该字母不是限定词，所以安全。
    m_left_word = re.search(r"([A-Za-z]{2,})\s*$", text[:a])
    if m_left_word and m_left_word.group(1).lower() in _VARIABLE_NOUNS and letter.lower() not in _DETERMINERS:
        return True
    left = next((c for c in reversed(text[:a]) if not c.isspace()), "")
    right = next((c for c in text[b:] if not c.isspace()), "")
    # 连字符序列里的字母（``Section II-I-B``、``a-b-c`` 章节号/复合编号）是
    # 英文连字符连接的一组字母，不是数学变量表达式：只要字母的任一侧是 ``-``/``–``/
    # ``−`` 且连字符的另一侧仍是字母/数字（如 ``I-B``、``II-I`` 里的 ``I``/``B``），
    # 就不自动渲染。真正的数学连字符（``x-y``）两侧通常是数字或已带数学结构，不
    # 会是“字母-字母-…-字母”的纯连字符编号。
    def _hyphen_other_side_is_letter(idx: int, side: str) -> bool:
        if side == "left":
            # text[:idx] 以连字符结尾，看连字符前是否紧跟字母/数字（回退跳过空格）
            i = idx - 1
            while i >= 0 and text[i].isspace():
                i -= 1
            if i >= 0 and text[i] in "-–−":
                i2 = i - 1
                while i2 >= 0 and text[i2].isspace():
                    i2 -= 1
                return i2 >= 0 and text[i2].isalnum()
            return False
        else:
            i = idx
            while i < len(text) and text[i].isspace():
                i += 1
            if i < len(text) and text[i] in "-–−":
                i2 = i + 1
                while i2 < len(text) and text[i2].isspace():
                    i2 += 1
                return i2 < len(text) and text[i2].isalnum()
            return False
    if (left in "-–−" and _hyphen_other_side_is_letter(a, "left")) or (
        right in "-–−" and _hyphen_other_side_is_letter(b, "right")
    ):
        return False
    # 紧邻数学运算符/括号（真正的公式边界）。left/right 为空表示在文本开头/结尾，
    # 空串是任意字符串的子串，直接对运算符串做 ``in`` 会误判为 True，故先判非空。
    if left and left in "=+-−*/<>∈∑∫^_([{":
        return True
    if right and right in "=+-−*/<>∈∑∫^_)]}":
        return True
    if left == ",":
        # 逗号后的单字母不自动补齐变量（``a, b and c`` 的枚举），除非后面是定义动词。
        pass
    # 文本定义语境（``w is`` / ``where w``）里的单字母不能是冠词/限定词，否则
    # ``where a susceptible node`` 里的冠词 ``a`` 会被误判成变量。``a``/``an``/``the``
    # 等只有“已有候选”背书时才值得渲染，无候选的自动补齐一律跳过。
    if letter.lower() in _DETERMINERS:
        return False
    # 后面紧跟定义动词：``w is`` / ``s denotes``
    m_right = re.match(r"\s*([A-Za-z]+)", text[b:])
    if m_right and m_right.group(1).lower() in _DEF_VERBS:
        return True
    # 前面是定义词：``where w`` / ``let w`` / ``for w``
    m_left = re.search(r"([A-Za-z]+)\s*$", text[:a])
    if m_left and m_left.group(1).lower() in _DEF_PREFIX:
        return True
    return False



def _src_has_math_structure(src: str) -> bool:
    """候选 src 里是否含有公式结构信号（下标/上标/命令/希腊/运算符）。"""
    if not src:
        return False
    if "_" in src or "^" in src or "\\" in src:
        return True
    return any(ch.isalpha() and not ch.isascii() for ch in src) or any(
        ch in "=<>≤≥≠∈∪∩∑∏∫√≈±×÷·−…" for ch in src
    )


def canonical_inline_nodes(text: str, runs: Iterable[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return non-overlapping text/math nodes in source order.

    ``runs`` is already the reader's gated list.  In particular, callers must
    not pass raw parser candidates here.  A missing or empty ``tex`` value is
    deliberately treated as ordinary text, never as a formula.
    """
    value = str(text or "")
    # 收集所有候选的定位跨度。逐个从头定位（不依赖处理顺序），避免“碎片先于
    # 完整公式”时被前移的 cursor 挡住容器：无论碎片还是容器先出现在 runs 里，
    # 都能各自定位到正确位置，重叠关系留到最后统一解决。
    located: list[tuple[int, int, str, bool]] = []
    for run in runs or ():
        src = str(run.get("src") or "")
        tex = str(run.get("tex") or "").strip()
        if not src or not tex or str(run.get("status") or "verified") not in {"verified", "ok", ""}:
            continue
        # 同一候选可能在正文里出现多次（如 ``l_x`` 在一句里出现两遍），应
        # 每处都渲染成公式。逐个从头定位后，再向后扫描后续出现，收集全部
        # 相互不重叠的跨度；重叠关系统一交给下面的 max-wins 去解决。
        is_single_letter = len(tex) == 1 and tex.isalpha()
        if is_single_letter:
            # 孤立单字母公式候选（``s``/``w``/``p``/``V``/``θ`` 等）：歧义高，
            # 不能拿整条去定位全文（会命中词内字母）。改为逐处扫描“孤立单字母”，
            # 每处用语境规则判断是变量（渲染）还是正文（跳过）。
            for sa, sb in _single_letter_occurrences(value, tex, bool(run.get("ai_checked"))):
                located.append((sa, sb, tex, bool(run.get("ai_checked"))))
            continue
        first = _span(value, src, tex)
        if first is None:
            continue
        cursor = first[0]
        has_struct = _src_has_math_structure(src)
        while True:
            hit = _span(value, src, tex, cursor)
            if hit is None:
                break
            # 结构化的数学候选（带下标/上标/命令/希腊）命中了一个“纯英文单词”跨度，
            # 说明是 ``d^i``→``di``、``s_i``→``si`` 这种指纹折叠误配到了普通散文，
            # 而不是真公式，跳过。真正带结构的公式跨度（d^i/s_i/\\hat{A}）不含
            # 纯字母数字，不会命中此守卫。
            if has_struct and _looks_like_prose_word(value[hit[0]:hit[1]]):
                nxt = hit[1]
                if nxt <= cursor:
                    break
                cursor = nxt
                continue
            located.append((hit[0], hit[1], tex, bool(run.get("ai_checked"))))
            # 前进到本次命中之后，继续找下一次出现
            nxt = hit[1]
            if nxt <= cursor:
                break  # 无进展，防止空转
            cursor = nxt
    # “最大公式胜出”：按起点升序、同起点长者优先；完全被更长公式包含的碎片
    # 丢弃，严格更长且完整包含冲突碎片的公式覆盖它们（与是否视觉复核无关）。
    located.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    matches: list[tuple[int, int, str, bool]] = []
    for start, end, tex, verified in located:
        conflicts = [i for i, (a, b, _t, _v) in enumerate(matches) if start < b and end > a]
        if not conflicts:
            matches.append((start, end, tex, verified))
            continue
        incoming_len = end - start
        covers_all = all(start <= matches[i][0] and end >= matches[i][1] for i in conflicts)
        longer_than_all = all(incoming_len > matches[i][1] - matches[i][0] for i in conflicts)
        if not (covers_all and longer_than_all):
            continue
        for i in sorted(conflicts, reverse=True):
            del matches[i]
        matches.append((start, end, tex, verified))
    matches.sort()
    # —— 自动补齐“定义语境”的孤立单字母变量 ——
    # 某些论文的 math_json 里没有给这类单字母建候选（如 ``w is the exploration
    # weight`` 里的 ``w`` 只有合并候选 ``s, w``，没有独立的 ``w``）。当本段已经
    # 有真实数学节点（证明这段正文确有公式）时，对正文里**定义语境**（``where x`` /
    # ``let x`` / ``x is`` / 紧邻数学边界符）的孤立单字母，即便没有候选也自动渲染，
    # 让 ``V(s)`` 的变量、``w is``/``p is``/``m is`` 这类变量定义补齐。纯文字段落
    # （matches 为空）不触发，避免把普通正文的单字母乱渲染成公式。
    if matches:
        _require_single_letter_ctx(value)
        covered = set()
        for ms, me, _t, _v in matches:
            covered.add((ms, me))
        covered_intervals = sorted((a, b) for a, b, _t, _v in matches)

        def _covered_by_math(idx: int) -> bool:
            for a, b_ in covered_intervals:
                if a <= idx < b_:
                    return True
                if a > idx:
                    break
            return False

        extra: list[tuple[int, int, str, bool]] = []
        for m in _SINGLE_LETTER_CTX.finditer(value):
            a, b = m.span()
            if _covered_by_math(a):
                continue
            letter = value[a:b]
            if _auto_complete_variable(value, a, b):
                extra.append((a, b, letter, False))
        if extra:
            matches.extend(extra)
            matches.sort()
    out: list[InlineNode] = []
    pos = 0
    for start, end, tex, _verified in matches:
        if start > pos:
            out.append(InlineNode("text", value[pos:start], start=pos, end=start))
        out.append(InlineNode("math", value[start:end], tex, "verified", start=start, end=end))
        pos = end
    if pos < len(value) or not out:
        out.append(InlineNode("text", value[pos:]))
    if not out:
        out.append(InlineNode("text", ""))
    return [node.as_dict() for node in out if node.text or node.kind == "math" or len(out) == 1]


def canonical_passage(text: str, math_runs: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build the stable display contract for one passage."""
    nodes = canonical_inline_nodes(text, math_runs)
    return {
        "version": 1,
        "nodes": nodes,
        "formula_count": sum(node["kind"] == "math" for node in nodes),
        "has_unresolved_candidates": any(
            str(run.get("tex") or "").strip() == "" for run in (math_runs or ())
        ),
    }
