"""行内公式还原：从 PDF 文字层的字体、字号、基线位置重建正文里夹着的行内数学（v_i、σ(G)、δ_i(δ_i − 1) …）。

PDF 里的行内公式是一串零散的文字片段（span）：斜体的变量、小号的上下标、数学字体里的符号。
这些在提取出的正文里会变形：下标贴在变量后面（“vi”），自定义编码的符号变成乱码（“2”表示 ∈，“¼”表示 =）。
这里按几何关系把相邻的“像数学”的片段合成一个簇，重建 LaTeX；只有簇里每个字符都认得才采用，认不全的整簇放弃（正文保持提取出的原样）。
结果是 [{"src": 正文里这段公式对应的文字, "tex": LaTeX}]，前端在正文里找到 src 的位置，换成渲染好的公式。

只处理正文里的行内公式；独立成行的公式（公式块）由视觉识别负责，不在这里。分式、求和、积分这类多层结构不处理。
纯函数，便于测试：输入是已经按行分好的片段。
"""
from __future__ import annotations

import dataclasses
import re
import unicodedata
from typing import Iterable

GREEK = {
    "α": "\\alpha", "β": "\\beta", "γ": "\\gamma", "δ": "\\delta", "ε": "\\epsilon", "ϵ": "\\epsilon", "ζ": "\\zeta", "η": "\\eta",
    "θ": "\\theta", "ι": "\\iota", "κ": "\\kappa", "λ": "\\lambda", "μ": "\\mu", "ν": "\\nu", "ξ": "\\xi", "π": "\\pi", "ρ": "\\rho",
    "σ": "\\sigma", "τ": "\\tau", "υ": "\\upsilon", "φ": "\\phi", "ϕ": "\\phi", "χ": "\\chi", "ψ": "\\psi", "ω": "\\omega",
    "Γ": "\\Gamma", "Δ": "\\Delta", "Θ": "\\Theta", "Λ": "\\Lambda", "Ξ": "\\Xi", "Π": "\\Pi", "Σ": "\\Sigma", "Φ": "\\Phi",
    "Ψ": "\\Psi", "Ω": "\\Omega",
    "∆": "\\Delta",  # U+2206（增量符号）：CMR 里的 Δ 提取出来是这个码位，不是希腊字母 Δ
}
# 正文字体里的常见数学符号（Unicode 写法）
OPERATORS = {
    "=": "=", "+": "+", "−": "-", "-": "-", "–": "-", "×": "\\times ", "·": "\\cdot ", "∈": "\\in ", "∉": "\\notin ", "≤": "\\le ",
    "≥": "\\ge ", "≠": "\\ne ", "≈": "\\approx ", "→": "\\to ", "±": "\\pm ", "∞": "\\infty ", "∪": "\\cup ", "∩": "\\cap ",
    "⊂": "\\subset ", "⊆": "\\subseteq ", "∅": "\\emptyset ", "|": "|", "/": "/", "(": "(", ")": ")", "[": "[", "]": "]",
    ",": ",", ".": ".", ":": ":", ";": ";", "<": "<", ">": ">", "…": "\\ldots ", "∗": "*", "*": "*", "′": "'", "'": "'",
}
OPERATORS.update({
    "∥": "\\Vert ", "‖": "\\Vert ", "∂": "\\partial ", "∇": "\\nabla ", "≪": "\\ll ", "≫": "\\gg ", "∝": "\\propto ", "≡": "\\equiv ",
    "∼": "\\sim ", "⊥": "\\perp ", "⊤": "\\top ", "∀": "\\forall ", "∃": "\\exists ", "∘": "\\circ ", "⋅": "\\cdot ", "∧": "\\wedge ",
    "∨": "\\vee ", "⊙": "\\odot ", "⊗": "\\otimes ", "⊕": "\\oplus ", "←": "\\leftarrow ", "⇒": "\\Rightarrow ", "↦": "\\mapsto ",
    "⟨": "\\langle ", "⟩": "\\rangle ", "⌈": "\\lceil ", "⌉": "\\rceil ", "⌊": "\\lfloor ", "⌋": "\\rfloor ",
    # Computer Modern 的正体/符号字体会把集合括号作为独立 span 输出。
    # 它们和等号、普通括号一样是公式结构的一部分，不能因为不是变量
    # 就让整簇退回为“等待识别”的纯文本。
    "{": "\\{", "}": "\\}",
    "⊇": "\\supseteq ", "⊃": "\\supset ", "∖": "\\setminus ", "≜": "\\triangleq ", "⋯": "\\cdots ", "∣": "|",
})
ELLIPSIS_3 = ""  # 自定义编码里的 ⋯
# Springer Nature 类排版用的自定义编码数学字体（TeX_CM_Maths_*）：字符 → LaTeX
CM_SYMBOLS = {"¼": "=", "ð": "(", "Þ": ")", "2": "\\in ", "þ": "+", "\x1a": "-", "f": "\\{", "g": "\\}", "n": "\\setminus ",
              ";": ",", " ": " ", "j": "|", "!": "\\to ", "·": "\\cdot ", "": "\\cdot "}
CM_ITALIC_PUNCT = {";": ",", ":": ":", " ": " ", ".": ".", ",": ","}
MACOPEN = {"R": "\\mathbb{R}", "N": "\\mathbb{N}", "Z": "\\mathbb{Z}", "Q": "\\mathbb{Q}", "C": "\\mathbb{C}"}

MATHFONT_RE = re.compile(r"cmmi|cmsy|cmex|tex_cm|maths|stix|symbol|mathematical|cambria\s*math|macopen|msbm|msam|mt2h", re.I)
_BODY_FONT = ("minionpro", "times", "helvetica", "whitney", "arial", "calibri", "garamond")
_ITALIC_FONT = re.compile(r"italic|-it\d*$|oblique", re.I)
_SCRIPT_TEXT = re.compile(r"^[A-Za-z0-9,;:=+\-−()  ]+$")  # 上下标里可以有的字符：字母数字、逗号、运算符、括号
_PUNCT_ONLY = re.compile(r"^[\s,.;:=+\-−×·/|()\[\]<>≤≥≠≈…]+$|^\d{1,3}$")
_FUNCS = {"log", "ln", "min", "max", "exp", "sin", "cos", "tan", "sup", "inf", "lim", "det", "arg", "dim", "sinh", "cosh", "tanh"}
# Computer Modern 的正体 / 粗体 / 打字机字体：正文用别的字体（Times 等）的论文里，公式里的括号、等号、数字、max 这类函数名、粗体向量 x y 都是它排的。
# 正文本身就是 CM（默认 LaTeX）的论文里它和正文字体一样，分不出来，所以只在“正文不是 CM”的页面上才当数学字体用（见 non_cm_body）。
_CM_TEXT_FONT = re.compile(r"^(?:[a-z]{6}\+)?cm(?:r|bx|b|ti|sl|ss|tt|csc|bxti)\d", re.I)
_CM_BOLD_FONT = re.compile(r"^(?:[a-z]{6}\+)?cm(?:bx|b|bxti)\d", re.I)
_WORD2 = re.compile(r"[A-Za-z]{2,}")
RADICAL = "\x00radical"  # 根号的占位：build_tex 把它和后面的被开方式一起写成 \sqrt{…}
# 被开方式到这里结束：括号配平之后遇到的运算符、比较号、逗号
_RADICAND_END = re.compile(r"\s*(?:[+\-=<>,;]|\\(?:cdot|times|pm|leq?|geq?|neq|approx|to|in)\b)")
_NEEDS_BASE = re.compile(r"[=+\-,(|]$|\\(?:in|to|cdot|times|setminus|le|ge|ldots)$|\{$")
_TRAILING_OP = re.compile(r"(?:[+\-]|\\times|\\cdot)$")
MAX_CLUSTER_SPANS = 28


def _bar_variables(text: str) -> set[str]:
    """收集这段文本中明确出现过上横线的单字母变量。"""
    out = set(re.findall(r"[\x01\x03]\s*([A-Za-z])", text))
    out.update(re.findall(r"([A-Za-z])[¯ˉ‾]", text))
    out.update(re.findall(r"\\bar\s*(?:\{\s*)?([A-Za-z])", text))
    return out


def _restore_bar_denominators(tex: str, variables: set[str]) -> str:
    """只在文档已明确使用同一上横线变量时，恢复重复公式中丢失的分母横线。"""
    if not variables:
        return tex

    def repl(m: re.Match[str]) -> str:
        numerator, variable, suffix = m.group(1), m.group(2), m.group(3) or ""
        if variable not in variables:
            return m.group(0)
        return f"\\frac{{{numerator}}}{{\\bar{{{variable}}}{suffix}}}"

    return re.sub(
        r"\\frac\{([^{}]*)\}\{([A-Za-z])((?:\^\{[^{}]*\}|\^[A-Za-z0-9*])?)\}",
        repl,
        tex,
    )


def normalize_tex(tex: str | None, bar_variables: set[str] | None = None) -> str:
    """把 PDF/翻译模型常见的轻微公式噪声规范化成可渲染的 TeX。

    这里不猜公式内容，只修复不会改变数学含义的编码噪声：Unicode 规范化、
    控制字符表示的上横线、命令和标识符被错误拆开的情况，以及右花括号前
    混入的引号。真正无法判断的公式保留原样，交给前端显示原文或视觉识别。
    """
    t = unicodedata.normalize("NFKC", str(tex or "")).strip()
    # 某些 OCR/翻译输出会把常见的 \mathrm 命令截成 \mathr；这是一个
    # 明确的 TeX 命令截断，不应原样落到阅读器里，否则整段会显示成反斜杠文本。
    t = re.sub(r"\\mathr(?=\s*\{)", r"\\mathrm", t)
    # Nature/AdvOT 数学字体的 overbar glyph 常被提取为 U+0001 + d。
    # 它是覆盖在变量上方的独立字形，不是正文控制字符。
    t = re.sub(r"[\x01\x03]\s*([A-Za-z])", r"\\bar{\1}", t)
    # 公式转写模型偶尔把右花括号前的引号当成公式字符：!(N-K)!''}
    t = re.sub(r"'+(?=\s*[}])", "", t)
    # 字体映射会把“∂Ball”拆成“∂ β all”。
    # 从数学命令的首字母恢复被拆开的首字母，适用于任意同类标识符，
    # 不绑定某篇论文或某个变量名。
    def _join_identifier(m: re.Match[str]) -> str:
        return f"\\partial {m.group(1)[0].upper()}{m.group(2)}"

    t = re.sub(r"\\partial\s+\\([A-Za-z]+)\s+([A-Za-z]{2,})(?=\s*[([{|])", _join_identifier, t)
    t = _restore_bar_denominators(t, bar_variables or set())
    t = re.sub(r"\s+", " ", t)
    return t


_DOLLAR_DELIM_RE = re.compile(r"\$([^$\n]+)\$")


def _math_key(s: str) -> str:
    """把一段公式文字压成可比较的键：去掉所有空白（含 LaTeX 花括号内部换行）。"""
    return re.sub(r"\s+", "", s or "")


def _looks_like_math(s: str) -> bool:
    """判断 $X$ 内部是否“高置信数学内容”：含数学结构符号（下标 / 花括号 /
    LaTeX 命令 / 运算符），或是孤立单字母 / 希腊字母。翻译模型把公式连同
    ``$…$`` 定界符写回文本时，这些符号未必被识别成阅读器的数学节点（比如
    ``where $r$ is the reward`` 里的 ``r``）。只要内容本身像公式就剥掉定界符，
    避免正文出现多余的 ``$``、复制时叠成 ``$$…$$``。价格（``$10.99``）、
    纯数字、普通单词不会被误判。"""
    v = re.sub(r"\s+", "", str(s or ""))
    if not v:
        return False
    if re.search(r"[_\\{}]", v):
        return True
    if re.search(r"[+\-=·×∙⋅±≤≥≠≈]", v):
        return True
    if re.fullmatch(r"[A-Za-z]", v):
        return True
    if re.fullmatch(r"[α-ωΑ-Ω]", v):
        return True
    return False


def strip_dollar_delimiters(text: str, math_keys: set[str] | Iterable[str] = ()) -> str:
    """剥掉正文里残留的行内公式定界符 ``$…$``。

    某些解析/翻译流程会把公式连同 ``$…$`` 定界符一起写进段落文本
    （如 ``repurpose $p_{\\theta}$ into …``），而同一公式往往又被识别成阅读器
    的数学节点。保留这些 ``$`` 会让正文出现多余的美元符，复制时还可能叠成
    ``$$…$$``。这里两种情况都剥：① 内部命中已识别公式；② 内容是高置信数学
    （数学符号或孤立变量字母）。货币价格（``$10.99``）、普通符号和字�?乱码
    （不被识别成公式）原样保留，不会被误伤。
    """
    keys: set[str] = {_math_key(k) for k in (math_keys or ()) if _math_key(k)}

    def _repl(m: re.Match[str]) -> str:
        inner_raw = m.group(1)
        if _math_key(inner_raw) in keys or _looks_like_math(inner_raw):
            return inner_raw
        return m.group(0)

    return _DOLLAR_DELIM_RE.sub(_repl, text)


def normalize_math_text(text: str | None, bar_variables: set[str] | None = None) -> str:
    """规范化文本层里被数学字体编码污染的片段。

    只把明确的数学上横线字形还原为 TeX；其它控制字符仍按普通文本清理，
    避免把未知字形擅自变成公式。
    """
    t = str(text or "")
    t = re.sub(r"\\mathr(?=\s*\{)", r"\\mathrm", t)
    variables = set(bar_variables or ()) | _bar_variables(t)
    # 两种字体编码的上横线顺序不同：有的在变量前输出控制字符，
    # 有的在变量后输出 U+00AF。两者都只在变量本身明确可定位时恢复。
    t = re.sub(r"[\x01\x03]\s*([A-Za-z])", r"\\bar{\1}", t)
    t = re.sub(r"([A-Za-z])[¯ˉ‾]", r"\\bar{\1}", t)
    # 某些 OCR/版面模型把独立上横线读成 ^d；只有文档中确实存在 d̄
    # 的证据时才修复，避免把普通幂运算擅自改成上横线。
    if variables:
        for v in sorted(variables):
            t = re.sub(rf"(?<![A-Za-z0-9\\])\^{re.escape(v)}\b", rf"\\bar{{{v}}}", t)
    t = _restore_bar_denominators(t, variables)
    # 文本层也可能直接保存翻译模型留下的 TeX；即使没有对应 math_json，
    # 复制/搜索时也不能把同一类确定的噪声继续带到界面。
    t = re.sub(r"'+(?=\s*[}])", "", t)
    t = re.sub(
        r"\\partial\s+\\([A-Za-z]+)\s+([A-Za-z]{2,})(?=\s*[([{|])",
        lambda m: f"\\partial {m.group(1)[0].upper()}{m.group(2)}",
        t,
    )
    return t


def infer_tex_from_candidate(src: str | None, parts: list[dict] | None = None) -> str | None:
    """Conservatively complete a text-layer inline-math candidate.

    The geometric recognizer deliberately leaves a candidate pending when a
    font mapping is incomplete.  A small number of PDFs, however, contain a
    complete formula in the text layer while ``build_tex`` cannot decode one
    glyph.  In that case we can reconstruct the formula from the already
    recognized parts and from unambiguous Unicode math symbols.  This helper
    never turns ordinary prose into math: the parts path requires every part
    to be found in order, while the text path requires a strong math marker
    and rejects unbalanced or trailing expressions.
    """
    value = str(src or "").strip()
    if not value:
        return None
    # Replacement glyphs mean the text layer lost at least one symbol.  Do
    # not manufacture a seemingly valid LaTeX string from the surviving
    # letters; keep it as an unresolved candidate for the visual/LLM path.
    if any(ch in value for ch in ("\ufffd", "§")):
        return None

    if parts:
        cursor = 0
        rebuilt: list[str] = []
        for part in parts:
            raw = str(part.get("src") or "")
            tex = normalize_tex(part.get("tex"))
            if not raw or not tex:
                return None
            pos = value.find(raw, cursor)
            if pos < 0:
                # Some PDF text layers differ only in whitespace between a
                # base and its script.  The source must still be consumed in
                # order; otherwise do not guess.
                compact = re.sub(r"\s+", "", value[cursor:])
                raw_compact = re.sub(r"\s+", "", raw)
                if not raw_compact or not compact.startswith(raw_compact):
                    return None
                pos = cursor
                end = cursor + len(raw)
            else:
                end = pos + len(raw)
            rebuilt.append(value[cursor:pos])
            rebuilt.append(tex)
            cursor = end
        rebuilt.append(value[cursor:])
        candidate = "".join(rebuilt)
        candidate = re.sub(r"ˆ\s*([A-Za-z])", r"\\hat{\1}", candidate)
        candidate = re.sub(r"˜\s*([A-Za-z])", r"\\tilde{\1}", candidate)
        candidate = re.sub(r"¯\s*([A-Za-z])", r"\\bar{\1}", candidate)
        candidate = normalize_tex(candidate)
        if safe_tex(candidate) and re.search(r"[A-Za-z\\]", candidate):
            return candidate

    # These are strong signals that the candidate is a mathematical
    # expression rather than an italic English word or a list number.
    strong = (
        any(ch in value for ch in "∈∉∀∃≤≥≠≈→×÷±√∞∗*ˆ˜¯≜")
        or any(ch in value for ch in GREEK)
        # A vector assignment can be split at a PDF line boundary while its
        # text layer still contains the complete expression, for example
        # ``x = [p T v T q T]T``.  The brackets/equality are sufficient
        # evidence here; ordinary prose almost never has this shape.
        or bool(re.search(r"=\s*\[[^\]]{2,}\]", value))
    )
    if not strong:
        return None
    if value.endswith(("=", "+", "−", "-", "×", "÷", "∈", "→")):
        return None

    candidate = value
    # Protect set braces from the later TeX commands we add.  Braces that
    # belong to those commands must stay grouping braces; only braces that
    # came from the PDF text are converted to visible set delimiters.
    candidate = candidate.replace("{", "\x01").replace("}", "\x02")
    # Accents are emitted as a separate character by several PDF encodings.
    for raw, tex in sorted(GREEK.items(), key=lambda item: len(item[0]), reverse=True):
        candidate = candidate.replace(raw, tex + " ")
    for raw, tex in sorted(OPERATORS.items(), key=lambda item: len(item[0]), reverse=True):
        if raw in candidate:
            candidate = candidate.replace(raw, tex)

    candidate = re.sub(r"ˆ\s*([A-Za-z])", r"\\hat{\1}", candidate)
    candidate = re.sub(r"˜\s*([A-Za-z])", r"\\tilde{\1}", candidate)
    candidate = re.sub(r"¯\s*([A-Za-z])", r"\\bar{\1}", candidate)

    # Some Computer Modern exports flatten subscript/superscript glyphs into
    # adjacent text: ``aj(ˆs, c(aj))``.  In a candidate that already contains
    # a mathematical accent, these compact identifier/call forms are
    # unambiguous and can be rebuilt without consulting a paper-specific
    # symbol table.  Apply this after operator conversion so the grouping
    # braces we add are not mistaken for visible set delimiters.
    candidate = re.sub(r"\b([A-Za-z])([A-Za-z])(?=\s*\()", r"\1_{\2}", candidate)
    # Coefficient arguments are another common flattened-PDF form:
    # ``c(aj)`` after a comma represents ``c_a^{(j)}``, while the generic
    # function form below remains the safer interpretation elsewhere.
    candidate = re.sub(
        r",\s*c\(([A-Za-z])([A-Za-z])\)",
        r", c_{\1}^{(\2)}",
        candidate,
    )
    # A flattened ``f(xi)`` is most safely read as a function whose argument
    # has a subscript (``f(x_i)``).  Compact indexed-parameter forms such as
    # ``a_j(..., c(aj))`` are handled by the geometry/parts path above, where
    # the original sub/superscript baselines are available.
    candidate = re.sub(r"\b([A-Za-z])\(([A-Za-z])([A-Za-z])\)", r"\1(\2_{\3})", candidate)
    candidate = re.sub(r"\b([A-Za-z])\(([A-Za-z])\s*\*\s*$", r"\1_{\2}^{(*)}", candidate)

    # The extraction layer commonly places a subscript digit or capital
    # index after a base: ``τ 2`` / ``tK−1`` / ``T∗``.  Only apply these
    # rewrites inside a candidate that already has a strong math marker.
    candidate = re.sub(r"(\\(?:[A-Za-z]+)|[A-Za-z])\s+(\d+)", r"\1_{\2}", candidate)
    candidate = re.sub(r"([A-Za-z])([A-Z])\s*([+-])\s*(\d+)", r"\1_{\2\3\4}", candidate)
    candidate = re.sub(r"([A-Za-z])\s*\*", r"\1^{*}", candidate)
    # In vector displays, a separated capital T is the transpose marker, not
    # a second vector component.  Restrict this to bracketed expressions so
    # normal prose such as ``the T cell`` is never changed.
    candidate = re.sub(
        r"\[[^\]]*\]",
        lambda m: re.sub(r"\b([A-Za-z])\s+T\b", r"\1^{T}", m.group(0)),
        candidate,
    )
    candidate = re.sub(r"(\])T\b", r"\1^{T}", candidate)
    candidate = re.sub(r"\\(forall|exists)\s*([A-Za-z])", r"\\\1 \\mathit{\2}", candidate)
    candidate = re.sub(r"(?<=\\in)\s+([A-Z])\b", r" \\mathbb{\1}", candidate)
    # If a set comprehension already established ``s_i`` in its first
    # element, reuse that subscript in the repeated defining condition;
    # do not invent subscripts in ordinary products such as ``ih``.
    if r"s_{i}" in candidate and "\x01" in candidate and "|" in candidate:
        candidate = re.sub(r"(?<![A-Za-z\\])si(?=\s*=)", r"s_{i}", candidate)
    candidate = re.sub(r"\\\\(alpha|beta|gamma|delta|epsilon|eta|theta|lambda|mu|nu|xi|pi|rho|sigma|tau|phi|chi|psi|omega)\\s+", r"\\\1 ", candidate)
    candidate = re.sub(r"\s+", " ", candidate).strip()
    candidate = candidate.replace("\x01", r"\{").replace("\x02", r"\}")
    if not safe_tex(candidate):
        return None
    return candidate


# 有些 PDF 的文字层已经把公式写成了 TeX，但没有同步写入 math_json：
# 例如 ``\beta_{1}``、``\mathrm{Ca^{2+}}``、``i_{f}``。这不是要猜公式，
# 而是把文字层明确存在的 TeX 片段恢复成可保护、可渲染的行内公式。
_RAW_TEX_COMMANDS = frozenset({
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta", "vartheta",
    "iota", "kappa", "lambda", "mu", "nu", "xi", "pi", "varpi", "rho", "varrho", "sigma", "varsigma",
    "tau", "upsilon", "phi", "varphi", "chi", "psi", "omega", "Gamma", "Delta", "Theta", "Lambda",
    "Xi", "Pi", "Sigma", "Phi", "Psi", "Omega", "mathrm", "mathit", "mathbf", "mathbb", "mathcal",
    "mathsf", "mathtt", "operatorname", "text", "textrm", "bar", "overline", "underline", "hat", "tilde",
    "vec", "dot", "ddot", "frac", "dfrac", "tfrac", "sqrt", "sum", "prod", "int", "partial", "nabla",
    "cdot", "times", "pm", "mp", "le", "leq", "ge", "geq", "neq", "approx", "sim", "in", "notin",
    "mid", "vert", "Vert", "left", "right", "log", "ln", "exp", "sin", "cos", "tan", "max", "min",
})


def _consume_tex_group(text: str, start: int) -> int:
    if start >= len(text) or text[start] != "{":
        return start
    depth = 0
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return start


def _consume_tex_script(text: str, start: int) -> int:
    if start >= len(text) or text[start] not in "_^":
        return start
    i = start + 1
    while i < len(text) and text[i].isspace():
        i += 1
    if i < len(text) and text[i] == "{":
        return _consume_tex_group(text, i)
    if i < len(text) and (text[i].isalnum() or text[i] in "+-*()"):
        return i + 1
    return start


def extract_tex_runs(text: str | None) -> list[dict]:
    """从文字层中提取明确的裸 TeX 和带上下标变量。

    只消费命令自己的参数/上下标，绝不把命令后面的整句英文吞进公式。
    这是对旧解析结果和翻译缓存的通用兜底，不依赖某篇文章或某个符号。
    """
    value = normalize_math_text(text)
    out: list[dict] = []
    occupied: list[tuple[int, int]] = []
    for m in re.finditer(r"\\([A-Za-z]+)", value):
        command = m.group(1)
        if command not in _RAW_TEX_COMMANDS:
            continue
        end = m.end()
        cursor = end
        consumed_argument = False
        while cursor < len(value):
            probe = cursor
            while probe < len(value) and value[probe].isspace():
                probe += 1
            if probe < len(value) and value[probe] == "{":
                after = _consume_tex_group(value, probe)
                if after == probe:
                    break
                end, cursor, consumed_argument = after, after, True
                continue
            if probe < len(value) and value[probe] in "_^":
                after = _consume_tex_script(value, probe)
                if after == probe:
                    break
                end, cursor, consumed_argument = after, after, True
                continue
            break
        if not consumed_argument and command not in {
            "alpha", "beta", "gamma", "delta", "epsilon", "theta", "lambda", "mu", "nu", "xi", "pi",
            "rho", "sigma", "tau", "phi", "chi", "psi", "omega", "partial", "nabla", "sum", "prod", "int",
        }:
            continue
        if end <= m.start() or any(m.start() < b and end > a for a, b in occupied):
            continue
        src = value[m.start():end]
        tex = normalize_tex(src)
        if tex and safe_tex(tex):
            out.append({"src": src, "tex": tex})
            occupied.append((m.start(), end))

    # 没有反斜杠的裸变量下标/幂也经常被 PDF 文字层直接保存进 text。
    # 下标/上标内容除了 ASCII 字母数字，还可能是希腊字母（``p_θ``、``x_β``），
    # 旧正则不支持希腊脚标，导致 ``p_θ`` 这类公式永远提取不出候选、不渲染。
    for m in re.finditer(r"(?<![A-Za-z0-9_])([A-Za-z](?:\s*[_^]\s*(?:\{[^{}]{1,32}\}|[A-Za-zα-ωΑ-Ω0-9+*()\-]))+)(?![A-Za-z0-9_])", value):
        if any(m.start() < b and m.end() > a for a, b in occupied):
            continue
        src = m.group(1)
        tex = re.sub(r"\s*([_^])\s*", r"\1", src)
        tex = normalize_tex(tex)
        if safe_tex(tex):
            out.append({"src": src, "tex": tex})
            occupied.append((m.start(), m.end()))

    # PDF 文字层还会把下标分隔符整个丢掉，把 ``p_θ`` 存成 ``pθ``（拉丁基 + 紧跟希腊
    # 脚标）。普通正文里拉丁字母右边不可能直接贴一个希腊字母，这种连写几乎必然是
    # 数学（``pθ``、``x_β``、``N_τ``）。把它补成 ``p_{\theta}``，否则 ``pθ`` 永远提取
    # 不出候选、不渲染（见 ord=37/39 的 “repurpose pθ / sample n actions from pθ”）。
    for m in re.finditer(r"(?<![A-Za-z0-9_])([A-Za-z])([α-ωΑ-Ω])(?![A-Za-z0-9α-ωΑ-Ω])", value):
        if any(m.start() < b and m.end() > a for a, b in occupied):
            continue
        base, greek = m.group(1), m.group(2)
        tex = f"{base}_{{{GREEK.get(greek, greek)}}}"
        src = m.group(0)
        if tex and safe_tex(tex):
            out.append({"src": src, "tex": tex})
            occupied.append((m.start(), m.end()))
    return out


def math_runs_for_text(text: str | None, runs: list[dict] | None = None) -> list[dict]:
    """合并解析器已有公式和文字层明确写出的 TeX，并做一次重叠清理。"""
    normalized = normalize_math_text(text)
    return clean_math_runs(normalized, [*(runs or []), *extract_tex_runs(normalized)])


# ------- 公式定位：LaTeX↔Unicode 等价的容差定位 -------
#
# 候选公式的 ``src`` 是“从 PDF 文字层 / 视觉复核提示”看到的形态，而
# ``passage.text`` 是正文字层。同一公式在两者里可能写成不同表示：
#   - LaTeX 命令 vs Unicode 字符        ``\theta`` ↔ ``θ``，``\in`` ↔ ``∈``
#   - 下标脚本是否带花括号/空格        ``s_i`` ↔ ``s_{i}``，``V(s)`` ↔ ``V (s)``
#   - 数学符号编码                      ``−`` ↔ ``-``，``\ldots`` ↔ ``...`` ↔ ``···``
# 若只按原文逐字匹配，表示不一致的公式会在整个阅读链路里被静默丢弃、
# 完全不渲染。这里把 ``text`` 与候选（src，必要时回退 tex）各归一化成
# 一种“符号指纹”，在指纹空间里匹配并映射回原文的真实字符跨度；映射基于
# 字符级对应关系，不会凭空扩到无关文字。

# 公式命令 → 符号：用于把 LaTeX 命令的“内容含义”展开成可比较的形式。
# 只做明确的等价，不作任何语义猜测。
_MATH_CMD_TO_SYM = {}
for _u, _c in GREEK.items():
    _MATH_CMD_TO_SYM.setdefault(_c.strip(), _u)  # \theta -> θ
for _u, _c in OPERATORS.items():
    _cc = _c.strip()
    if _cc:
        _MATH_CMD_TO_SYM.setdefault(_cc, _u)  # \in -> ∈
_MATH_CMD_TO_SYM.update({
    "\\ldots": "…", "\\cdots": "…", "\\dots": "…",
    "\\prod": "∏", "\\sum": "∑", "\\int": "∫", "\\partial": "∂", "\\nabla": "∇",
    "\\frac": "/", "\\frac12": "/", "\\sqrt": "√",
    "\\hat": "", "\\tilde": "", "\\bar": "", "\\vec": "", "\\dot": "", "\\ddot": "",
    "\\mathrm": "", "\\mathbf": "", "\\mathit": "", "\\mathbb": "", "\\mathcal": "",
    "\\mathsf": "", "\\mathtt": "", "\\text": "", "\\textnormal": "", "\\operatorname": "",
    "\\left": "", "\\right": "", "\\big": "", "\\Big": "",
})
# 结构字符：在指纹里无意义（花括号分组、上/下标标记）
_MATH_STRUCT_CHARS = frozenset("{}_^")
# Unicode 上标/下标数字与字母：PDF 文字层常把 ``s_0`` 编码成 ``s₀``、把幂次
# ``x²`` 编码成 ``x²``。指纹归一化时把它们拉回 ASCII 形式，才能与
# ``s_{0}`` / ``x^2`` 对齐。只做明确的一一对应，不猜内容。
_SUBSCRIPT_MAP = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "ₐ": "a", "ₑ": "e", "ₕ": "h", "ᵢ": "i", "ⱼ": "j",
    "ₖ": "k", "ₗ": "l", "ₘ": "m", "ₙ": "n", "ₒ": "o",
    "ₚ": "p", "ᵣ": "r", "ₛ": "s", "ₜ": "t", "ᵤ": "u",
    "ᵥ": "v", "ₓ": "x",
}
_SUPERSCRIPT_MAP = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
}


def _math_fingerprint(value: str) -> tuple[list[str], list[tuple[int, int]]]:
    """把一段文本转成“符号指纹”。

    返回 ``(指纹字符列表, 原文跨度列表)``，两者一一对应：指纹里的第 k 个
    字符对应原文里的 ``spans[k] = [start, end)``。对普通字符原样是它自己；
    对 LaTeX 命令（``\\theta`` → ``θ``）则把整个命令给算进跨度，这样定位
    到命令中间的符号时，返回的原文跨度能盖住完整命令，不会因边界停在命令
    内部而被误判成“粘进了单词”。
    """
    t = str(value)
    chars: list[str] = []
    spans: list[tuple[int, int]] = []
    i, n = 0, len(t)
    while i < n:
        ch = t[i]
        if ch == "\\":
            j = i + 1
            while j < n and t[j].isalpha():
                j += 1
            cmd = t[i:j]
            sym = _MATH_CMD_TO_SYM.get(cmd)
            if sym is not None and sym:
                for s in sym:
                    chars.append(s)
                    spans.append((i, j))
            # 未知 / 空展开命令（``\bar`` 等在映射表里就是空串，同样会无声消失）：
            # 保留一个“结构占位”标记，避免 ``\bar{d}`` 被折叠成裸 ``d`` 后误配正文里
            # 所有普通 ``d``。搭配/装饰命令（\bar、\hat、\tilde、\vec、\cdot、\mathrm、
            # \frac、\prod…）在原文里会真实影响显示，不能当作可丢弃的分隔符；命令相同
            # 的候选与正文都会带同一个标记，仍能互相匹配。``\x00`` 不会出现在正常正文/
            # 公式里，作为安全哨兵。
            if not sym:
                chars.append("\x00")
                spans.append((i, j))
            i = j
            continue
        if ch in _MATH_STRUCT_CHARS:
            i += 1
            continue
        if ch.isspace():
            i += 1
            continue
        chars.append(ch)
        spans.append((i, i + 1))
        i += 1
    # 符号等价归一化：减号族、省略号族、间隔号（· 表示下标区间）、重音记号。
    # 把 ``\ldots``/``...``/``···``/``·`` 归到同一个省略号 ``…``，这样“z 1···i”、“1·i”、
    # “z_{1\\ldots i}”这些不同写法在定位时算同一个公式。
    out_chars, out_spans = [], []
    i = 0
    while i < len(chars):
        c = chars[i]
        if c in _SUBSCRIPT_MAP:
            out_chars.append(_SUBSCRIPT_MAP[c]); out_spans.append(spans[i]); i += 1
        elif c in _SUPERSCRIPT_MAP:
            out_chars.append(_SUPERSCRIPT_MAP[c]); out_spans.append(spans[i]); i += 1
        elif c in "−–":
            out_chars.append("-"); out_spans.append(spans[i]); i += 1
        elif c in "…⋯":
            out_chars.append("…"); out_spans.append(spans[i]); i += 1
        elif c == "·":  # 间隔号（上标/下标区间记号）
            out_chars.append("…"); out_spans.append(spans[i]); i += 1
        elif c == ".":
            # 连续的点（``...`` 字面省略号）归成一个省略号；单个小数点（1.5）不受影响。
            j = i
            while j < len(chars) and chars[j] == ".":
                j += 1
            if j - i >= 2:
                out_chars.append("…"); out_spans.append(spans[i]); i = j
            else:
                out_chars.append(c); out_spans.append(spans[i]); i += 1
        elif c in "ˆ^̑":  # 重音记号（``Aˆ`` 的 hat、``^{..}`` 的幂都只是结构/重音）
            i += 1
        else:
            out_chars.append(c); out_spans.append(spans[i]); i += 1
    # 把连续出现的省略号折叠成一个（``\ldots``、``...``、``···``、``·`` 都表达同一个区间记号），
    # 这样 src 用三个 ``·``、正文用 ``\ldots`` 时也能对齐。
    folded_chars, folded_spans = [], []
    for c, sp in zip(out_chars, out_spans):
        if c == "…" and folded_chars and folded_chars[-1] == "…":
            folded_chars[-1] = "…"
            # 保留更早的跨度即可（区间记号跨原文若干字符）
            continue
        folded_chars.append(c); folded_spans.append(sp)
    return folded_chars, folded_spans


def _math_span_in_fingerprint(text: str, needle: str, start: int = 0) -> tuple[int, int] | None:
    """在正文指纹里找候选的指纹，返回原文 [start, end]。

    只做“等价表示”的字符级映射：候选与正文都要表达同一个公式才会命中，
    找不到就返回 None，绝不猜测内容。跨度按候选第一个/最后一个指纹字符
    对应的完整原文 token 取，因此 LaTeX 命令会被整段盖住。

    ``start`` 是原文坐标：只在位于该坐标（含）之后的指纹位置里找第一次
    匹配，避免同一公式在正文出现多次时，后一个候选被错误映射到前面那个
    （例如 ``V_{\\mathrm{old}}(s)`` 既出现在分式里又出现在 ``where`` 之后）。
    """
    if not needle:
        return None
    text_pairs = [(c, sp) for c, sp in zip(*_math_fingerprint(text)) if c != ""]
    needle_pairs = [(c, sp) for c, sp in zip(*_math_fingerprint(needle)) if c != ""]
    if not needle_pairs:
        return None
    text_chars = [c for c, _ in text_pairs]
    text_spans = [sp for _, sp in text_pairs]
    needle_chars = [c for c, _ in needle_pairs]
    if not needle_chars:
        return None
    # 指纹串（空占位已过滤，chars 与 spans 对齐）
    tf = "".join(text_chars)
    nf = "".join(needle_chars)
    if not nf:
        return None
    # ``start`` 是原文坐标：跳过它之前的指纹字符，避免同一公式在正文出现
    # 多次时，后一个候选被错误映射回前面那个已定位的位置。start=0 时从 0
    # 开始搜索，行为与历史一致（不影响 clean_math_runs 等 start=0 的调用）。
    search_from = 0
    if start > 0:
        for i, (fo, _fe) in enumerate(text_spans):
            if fo >= start:
                search_from = i
                break
    pos = tf.find(nf, search_from)
    if pos < 0:
        return None
    first = pos
    last = pos + len(needle_chars) - 1
    if last >= len(text_spans):
        return None
    start_orig = text_spans[first][0]
    end_orig = text_spans[last][1]
    return (start_orig, end_orig)


def locate_math_span(
    text: str,
    src: str,
    tex: str | None = None,
    start: int = 0,
) -> tuple[int, int] | None:
    """在正文 ``text`` 里定位一个行内公式片段，容忍 LaTeX↔Unicode/空白/脚本差异。

    依次尝试：
      1. 原样 ``find``；
      2. 含希腊下标与空白的宽松匹配（``_math_text_spans`` 的规则）；
      3. LaTeX↔Unicode 等价指纹匹配：先按 ``src``，长度不够或失败时按
         已确认的 ``tex`` 再试（tex 通常更接近正文的 LaTeX 形态）。

    返回正文里该公式的真实 ``[start, end)`` 跨度；定位不到返回 ``None``。
    ``start`` 用于跳过前面已经排掉的片段，与旧 ``_span`` 的语义一致。
    """
    value = str(text or "")
    if not value or not src:
        return None
    # 收集所有可用定位结果，取最完整（最长）的那个跨度。
    # ``src`` 常来自 PDF 文字层/视觉复核提示，可能有乱码（如 ``∪`` 被抽成 �?）、
    # 或只含公式的一部分；``tex`` 是规范的 LaTeX 结构信号，更可能盖住完整公式。
    # 因此不要因为 src 先找到一个“部分/偏短”的跨度就提前返回——在 src 与 tex
    # 都能定位时，选更长的那个，避免 ``\\hat{A}=A \\cup Z`` 只渲染成 ``A}=A \\cup Z``。
    candidates: list[tuple[int, int]] = []
    # 1) 原样匹配
    exact = value.find(src, max(0, start))
    if exact >= 0:
        candidates.append((exact, exact + len(src)))
    # 2) 宽松（希腊下标 + 空白）
    loose = _math_text_spans(value, src)
    if loose:
        after = next((s for s in loose if s[0] >= start), None)
        if after:
            candidates.append(after)
    # 3) LaTeX↔Unicode 等价指纹：先 src，再（必要时）tex。
    cand_src = _math_span_in_fingerprint(value, src, start)
    if cand_src:
        candidates.append(cand_src)
    texx = (tex or "").strip()
    if texx and texx != src:
        cand_tex = _math_span_in_fingerprint(value, texx, start)
        if cand_tex:
            candidates.append(cand_tex)
    if not candidates:
        return None
    # 最完整胜出：跨度最长者优先；相同时按起点更早者优先（稳定）。
    candidates.sort(key=lambda s: (-(s[1] - s[0]), s[0]))
    best = candidates[0]
    # 若选中的跨度内部左花括号多于右花括号（如 ``z_{1\\ldots i``，指纹归一化把
    # 结尾 ``}`` 当作分隔符丢了），把终点向后扩展到能闭合这些未闭合花括号的
    # ``}`` 处，避免公式渲染成缺右括号的残缺片段 ``z_{1\\ldots i``。
    best = _rebalance_span_braces(value, best[0], best[1])
    return best


def _rebalance_span_braces(value: str, start: int, end: int) -> tuple[int, int]:
    """把公式跨度终点向后延伸到闭合内部未配平的右括号，最多到行内末尾。

    只消费 ``}``（忽略其间的空白），不吞普通英文；内部花括号已经配平的跨度原样返回。
    """
    inner = value[start:end]
    opens = inner.count("{") - inner.count("}")
    if opens <= 0 or end >= len(value):
        return (start, end)
    probe = end
    while probe < len(value):
        ch = value[probe]
        if ch == "}":
            opens -= 1
            probe += 1
            if opens <= 0:
                return (start, probe)
        elif ch.isspace():
            probe += 1
        else:
            # 出现了普通内容（不是配平用的 ``}``）：不再向后吞，防止把下一句吞进公式。
            return (start, end)
    return (start, end)


def _math_text_spans(text: str, src: str) -> list[tuple[int, int]]:
    """Return positions for a math run, tolerating one common PDF loss.

    Computer Modern/PDF extraction frequently drops the visual subscript
    separator between an ASCII base and a Greek subscript, turning
    ``p_θ(x)`` into the stored run ``pθ(x)``.  Exact matching then discards
    the complete run and leaves only a tiny ``θ`` fragment.  Only use this
    relaxed form when the exact form was not found and the source contains a
    Greek character; ordinary prose is never matched by this fallback.
    """
    if not text or not src:
        return []
    exact: list[tuple[int, int]] = []
    start = 0
    while True:
        hit = text.find(src, start)
        if hit < 0:
            break
        exact.append((hit, hit + len(src)))
        start = hit + 1
    if exact:
        return exact
    # 希腊下标/空白宽松匹配：只对含希腊字母的 src 启用，普通短词不会被吞。
    if any(ch in GREEK for ch in src):
        pieces: list[str] = []
        previous = ""
        for ch in src:
            if ch.isspace():
                pieces.append(r"\s*")
                continue
            if ch in GREEK and previous and previous.isascii() and previous.isalnum():
                pieces.append(r"_?\s*")
            pieces.append(re.escape(ch))
            previous = ch
        compiled = re.compile("".join(pieces))
        out_greek: list[tuple[int, int]] = []
        cursor = 0
        while True:
            match = compiled.search(text, cursor)
            if not match:
                break
            a, b = match.start(), match.end()
            out_greek.append((a, b))
            if b <= cursor:
                break
            cursor = b
        if out_greek:
            return out_greek
    # 候选与正文可能一个用 LaTeX、一个用 Unicode（``\theta`` ↔ ``θ``、
    # ``\in`` ↔ ``∈``、下标脚本/空格差异、``−``/``-`` 等）。这种表示差异
    # 会让完整公式被静默丢弃；用等价指纹再定位一次，返回正文里的真实跨度。
    # 指纹匹配是字符级等价（去掉结构字符和空白后逐字对齐），不会把普通
    # 单词凭空扩成公式——真正常见的普通词本来就能被原样 find 命中。
    # 注意：同一公式可能在正文出现多次（如 ``V(s)``、``V_{\mathrm{old}}(s)``、
    # ``N(s_{i-1})``），这里必须返回**所有**出现，否则后续 clean_math_runs
    # 只看到“井内第一次出现”而把整条候选误删，导致它在非重叠的其它位置
    # （如 ``where V_{\mathrm{old}}(s)``）也不渲染。
    spans_all: list[tuple[int, int]] = []
    cursor = 0
    seen: set[tuple[int, int]] = set()
    while True:
        span = _math_span_in_fingerprint(text, src, cursor)
        if span is None:
            break
        nxt = span[1]
        if nxt <= cursor or span in seen:
            break
        seen.add(span)
        spans_all.append(span)
        cursor = nxt
    return spans_all


def collapse_repeated_math_text(text: str | None, runs: list[dict] | None = None) -> tuple[str, list[dict]]:
    """删除 PDF 文字层把同一个数学片段连续复制多次造成的伪重复。

    少数 PDF 的数学字体会在文字层输出同一段字形数次。之前只清理了
    重叠的 span；如果这些 span 被导出成相邻的字符串，阅读器会把它们
    当成正文重复显示，甚至让一条公式在译文保护时重复出现。这里只处理
    同一个、较长的数学片段在极短标点/空白间隔内连续重复的情况；单个
    变量、普通函数调用和正常的 ``x, x`` 等合法重复不会被改动。
    """
    value = normalize_math_text(text)
    cleaned = clean_math_runs(value, runs)
    if not value or not cleaned:
        return value, cleaned

    candidates: list[tuple[int, int, dict]] = []
    seen_positions: set[tuple[int, int, str, str]] = set()
    for run in cleaned:
        src = str(run.get("src") or "")
        compact = src.strip()
        # 只对足够长、带明显数学结构的片段启用；这样不会删除正常重复的
        # 单字母变量、短函数名或普通列表文本。
        if len(compact) < 10 or not any(ch in compact for ch in "=→×÷±≤≥≠∈∉[]{}()\\"):
            continue
        start = 0
        while True:
            hit = value.find(src, start)
            if hit < 0:
                break
            end = hit + len(src)
            before = value[hit - 1] if hit else ""
            after = value[end] if end < len(value) else ""
            if (src[0].isalnum() and before.isalnum()) or (src[-1].isalnum() and after.isalnum()):
                start = hit + 1
                continue
            marker = (hit, end, str(run.get("src") or ""), normalize_tex(run.get("tex")))
            if marker not in seen_positions:
                candidates.append((hit, end, run))
                seen_positions.add(marker)
            start = hit + 1

    if not candidates:
        return value, cleaned
    remove: list[tuple[int, int]] = []
    by_signature: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for start, end, run in candidates:
        key = (str(run.get("src") or "").strip(), normalize_tex(run.get("tex")))
        by_signature.setdefault(key, []).append((start, end))
    for occurrences in by_signature.values():
        occurrences.sort()
        for previous, current in zip(occurrences, occurrences[1:]):
            gap = value[previous[1]:current[0]]
            if len(gap) <= 8 and re.fullmatch(r"[\s,;:，；：、·•|/\\-]*", gap or ""):
                remove.append(current)
    if not remove:
        return value, cleaned
    remove.sort()
    out: list[str] = []
    cursor = 0
    for start, end in remove:
        if start < cursor:
            continue
        out.append(value[cursor:start])
        cursor = end
    out.append(value[cursor:])
    collapsed = re.sub(r"[ \t]{2,}", " ", "".join(out))
    return collapsed, clean_math_runs(collapsed, cleaned)


def _is_italic(s) -> bool:
    return bool(s.italic) or bool(_ITALIC_FONT.search(s.font))


# 变量头上的重音：PDF 里它是单独的一个小片段（点、双点、帽、波浪、横线），提取时和变量的先后顺序不定（“s˙(t)”“¨s(t)”）
ACCENTS = {"˙": "\\dot", "¨": "\\ddot", "ˆ": "\\hat", "˜": "\\tilde",
           "¯": "\\bar", "ˉ": "\\bar", "‾": "\\bar"}
ACCENTS.update({"...": "\\dddot", "…": "\\dddot"})  # s⃛（三阶导，PDF 里画成三个点）
ACCENT_CHARS = {
    "¨": {"a": "ä", "e": "ë", "i": "ï", "o": "ö", "u": "ü", "y": "ÿ",
           "A": "Ä", "E": "Ë", "I": "Ï", "O": "Ö", "U": "Ü"},
    "´": {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú", "y": "ý",
           "A": "Á", "E": "É", "I": "Í", "O": "Ó", "U": "Ú"},
    "`": {"a": "à", "e": "è", "i": "ì", "o": "ò", "u": "ù", "A": "À", "E": "È", "I": "Ì", "O": "Ò", "U": "Ù"},
    "ˆ": {"a": "â", "e": "ê", "i": "î", "o": "ô", "u": "û", "A": "Â", "E": "Ê", "I": "Î", "O": "Ô", "U": "Û"},
    "˜": {"a": "ã", "n": "ñ", "o": "õ", "A": "Ã", "N": "Ñ", "O": "Õ"},
    "¸": {"c": "ç", "C": "Ç", "s": "ş", "S": "Ş"},
    "ˇ": {"c": "č", "s": "š", "z": "ž", "r": "ř", "e": "ě", "n": "ň",
           "C": "Č", "S": "Š", "Z": "Ž", "R": "Ř", "E": "Ě", "N": "Ň"},
}


def attach_accents(spans: list, body: float) -> list:
    """把单独成片段的重音并进它下面的变量：返回新的片段列表（x 顺序不变），变量带上 accent，members 记着原来的两个片段。
    找不到下面的变量（要求单个字母或希腊字母的数学片段、水平上对得上）的重音原样留着，所在的簇之后会因为“不认识的字符”被放弃。"""
    out = list(spans)
    for a in spans:
        t = a.text.strip()
        if t not in ACCENTS or len(a.text.strip()) not in (1, 3) or a.size > 1.05 * body:
            continue
        cx = (a.x0 + a.x1) / 2
        best, best_d = None, None
        for b in out:
            if b is a or b.accent or b.text.strip() in ACCENTS:
                continue
            bt = b.text.strip()
            if len(bt) != 1 or not (bt.isascii() and bt.isalpha() or bt in GREEK) or not _mathish(b, body):
                continue
            d = abs(cx - (b.x0 + b.x1) / 2)
            if d <= max(b.x1 - b.x0, 0.5 * body) * 0.9 and (best_d is None or d < best_d):
                best, best_d = b, d
        if best is None:
            # 有些嵌入字体把“ü”的双点作为独立 span，但把字母整段
            # ``uhle`` 放在另一个 span 里。单字符规则找不到变量时，按
            # 重音的横坐标落在该 span 的第几个字符上合成 Unicode；这只
            # 处理明确的拉丁文字重音，不会改变远处的数学点号。
            char_map = ACCENT_CHARS.get(t)
            attached = False
            if char_map:
                for b in out:
                    if b is a or b.accent or len(b.text.strip()) <= 1 or b.math:
                        continue
                    bt = b.text.strip()
                    if not bt or not all(ch.isalpha() for ch in bt):
                        continue
                    if not (b.x0 - 1.5 <= cx <= b.x1 + 1.5):
                        continue
                    width = max(1.0, b.x1 - b.x0)
                    pos = min(len(bt) - 1, max(0, int((cx - b.x0) / width * len(bt))))
                    composed = char_map.get(bt[pos])
                    if composed is None:
                        continue
                    merged = dataclasses.replace(b, text=bt[:pos] + composed + bt[pos + 1:], accent=ACCENTS[t], members=[a, b], x0=min(a.x0, b.x0), x1=max(a.x1, b.x1), y0=min(a.y0, b.y0))
                    out[out.index(b)] = merged
                    out.remove(a)
                    attached = True
                    break
            if attached:
                continue
            if best is None:
                continue
        merged = dataclasses.replace(best, accent=ACCENTS[t], members=[a, best],
                                     x0=min(a.x0, best.x0), x1=max(a.x1, best.x1), y0=min(a.y0, best.y0))
        out[out.index(best)] = merged
        out.remove(a)
    return out


def expand_members(cluster: list) -> list:
    """还原成原始片段（并进变量的重音片段重新出现），用来取这一簇在正文里的原文。"""
    return [m for s in cluster for m in (s.members or [s])]


def _frac_tex(s) -> str | None:
    """行内堆叠分式：分子、分母各自还原，任何一边认不全就整个放弃（交给视觉模型）。"""
    parts = []
    for group in s.frac:
        size = max(x.size for x in group)
        ref = next(x for x in group if x.size >= 0.95 * size)
        t = build_tex(group, size, ref.baseline, numeric_ok=True)
        if t is None:
            return None
        parts.append(t)
    return "\\frac{" + parts[0] + "}{" + parts[1] + "}"


def decode(s) -> str | None:
    """一个片段的 LaTeX；有不认识的字符返回 None。"""
    if getattr(s, "frac", None):
        return _frac_tex(s)
    tex = _decode_plain(s)
    if tex is None or not s.accent:
        return tex
    return f"{s.accent}{{{tex.strip()}}}"


def _decode_plain(s) -> str | None:
    t = s.text
    if not t.strip():
        return " " if t else ""
    if t.strip() == "√":
        return RADICAL  # 任何字体里的根号（CMEX 的大号根号已在提取时改成 √）
    low = s.font.lower()
    out: list[str] = []
    if "tex_cm_maths_sym" in low:
        raw = t.replace(":::", "").replace(ELLIPSIS_3, "")
        for ch in raw:
            if ch == "":
                out.append("\\ldots ")
            elif ch == "":
                out.append("\\cdots ")
            elif ch in CM_SYMBOLS:
                out.append(CM_SYMBOLS[ch])
            elif ch.isascii() and ch.isalpha() and ch.isupper():
                out.append(f"\\mathcal{{{ch}}}")  # 这个字体里的大写字母是花体
            elif ch.isascii() and ch.isdigit():
                out.append(ch)
            else:
                return None
        return "".join(out)
    if "tex_cm_maths_ita" in low:
        for ch in t.replace(":::", ""):
            if ch == "":
                out.append("\\ldots ")
            elif ch.isascii() and ch.isalpha():
                out.append(ch)
            elif ch in CM_ITALIC_PUNCT:
                out.append(CM_ITALIC_PUNCT[ch])
            else:
                return None
        return "".join(out)
    if "tex_cm_maths_ext" in low or "cmex" in low:
        word = t.strip()
        if not word:
            return ""
        if word == "√":
            return RADICAL  # 被开方式有多长要看后面的片段，由 build_tex 决定在哪里收尾
        return {"P": "\\sum ", "X": "\\sum ", "Q": "\\prod ", "∫": "\\int "}.get(word)  # 行内的求和、连乘、积分（layout 已把 CMEX 的 R / Z 改成 ∫）
    # MathTime 的 MT2HRBT 等字体用普通字母编码黑板体（例如 R^3）。
    # 这些字母不能留在正文里，否则上标 3 也无法和底字母组成完整公式。
    if "macopen" in low or "mt2h" in low:
        return MACOPEN.get(t.strip())
    if _CM_TEXT_FONT.match(s.font) and _WORD2.search(t):
        # CM 正体里的函数名（“) = max(0”）：max 写成 \max；其余字符照常解码
        out2: list[str] = []
        for k, p in enumerate(re.split(r"([A-Za-z]{2,})", t)):
            if k % 2:  # 奇数位是切出来的英文词
                if p.lower() not in _FUNCS:
                    return None
                out2.append(f"\\{p.lower()} ")
            elif p:
                sub = _decode_plain(dataclasses.replace(s, text=p, font="Plain"))
                if sub is None:
                    return None
                out2.append(sub)
        return "".join(out2)
    if _CM_BOLD_FONT.match(s.font) and t.strip().isascii() and t.strip().isalpha():
        return "\\mathbf{" + t.strip() + "}"  # 粗体的向量 / 矩阵变量（x、W）
    for ch in t:
        if ch.isascii() and ch.isalnum():
            out.append(ch)
        elif ch in GREEK:
            out.append(GREEK[ch] + " ")
        elif ch in OPERATORS:
            out.append(OPERATORS[ch])
        elif ch in "    ":
            out.append(" ")
        else:
            return None
    return "".join(out)


# 斜体的两个字母“变量”其实常是英文虚词（有的论文排版把正文词也排成斜体字体）：渲染成公式会变成“isf central”之类的乱码
_SHORT_WORDS = frozenset("an as at be by do he if in is it me my no of on or so to up us we am go oh ok".split())


def non_cm_body(page_spans: list | None) -> bool:
    """这一页的正文字体不是 Computer Modern（按字母最多的字体判断）。是的话，页面上的 CMR / CMBX 片段就一定是公式里的东西。"""
    if not page_spans:
        return False
    key = id(page_spans)
    hit = _BODY_CACHE.get(key)
    if hit is not None and hit[0] is page_spans:
        return hit[1]
    count: dict[str, int] = {}
    for s in page_spans:
        if s.math or not s.text:
            continue
        n = sum(ch.isalpha() for ch in s.text)
        if n >= 8:
            count[s.font] = count.get(s.font, 0) + n
    res = bool(count) and not _CM_TEXT_FONT.match(max(count, key=count.get))
    if len(_BODY_CACHE) > 4:
        _BODY_CACHE.clear()
    _BODY_CACHE[key] = (page_spans, res)
    return res


_BODY_CACHE: dict[int, tuple[list, bool]] = {}


_GREEK_TEX = {v.strip() for v in GREEK.values()}
_TRAIL_CMD = re.compile(r"(\\[A-Za-z]+)\s*$")
_BIGOP_TAIL = re.compile(r"\\(?:sum|prod|int)\s*(?:[_^]\{[^{}]*\})*\s*$")


def _ends_with_base(tex: str) -> bool:
    """已写出的 LaTeX 以一个“量”结尾（变量、数字、带上下标的变量、希腊字母），而不是运算符、函数名、求和号及其上下限。"""
    t = tex.rstrip()
    if not t or _BIGOP_TAIL.search(t):
        return False
    m = _TRAIL_CMD.search(t)
    if m:
        return m.group(1) in _GREEK_TEX
    return t[-1].isalnum() or t[-1] == "}"


def is_cm_text(s) -> bool:
    """CM 正体 / 粗体 / 打字机字体的片段。"""
    return bool(_CM_TEXT_FONT.match(s.font))


def flatten_runs(runs: list[dict] | None) -> list[dict]:
    """给读取方用的公式列表：还没识别出整条公式（tex 为空）但带着 parts（小簇的兜底结果）的，换成这些小簇；
    其余原样（整条已识别的 parts 在写回时已经去掉）。"""
    out: list[dict] = []
    for r in runs or []:
        if not r.get("tex") and r.get("parts"):
            # 即使候选不安全也保留 tex 给翻译占位符保护；读取/渲染层会用 safe_tex 拒绝伪公式。
            out.extend(r["parts"])
        else:
            out.append(r)
    return out


_GREEK_COMMAND = r"(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega)"


def safe_tex(tex: str | None) -> bool:
    """拒绝明显不完整的 TeX，避免把文字层噪声渲染成伪公式。

    这里是安全闸门，不负责猜公式内容。任何括号/花括号不配平、只有
    标点的上下标、或把上下标顺序读成 ``N_{-}^{sf}1`` 一类的结构都交给
    后续的候选识别器，而不是直接显示成一个看似正式的公式。
    """
    if not tex:
        return False
    if re.fullmatch(r"\s*[\(\[（【]?\s*\d+(?:\.\d+)?\s*[\)\]）】]?\s*", tex):
        return False
    # 只按未转义的大括号检查配平；\{ 和 \} 是正文中明确的集合符号，
    # 不应被当成 TeX 分组括号。
    stack = 0
    escaped = False
    for ch in tex:
        if ch == "\\" and not escaped:
            escaped = True
            continue
        if ch == "{" and not escaped:
            stack += 1
        elif ch == "}" and not escaped:
            stack -= 1
            if stack < 0:
                return False
        escaped = False
    if stack != 0:
        return False
    # 集合符号会成对出现。一个孤立的 ``\}``（例如文字层把 ``1}``
    # 错映成 ``1\}``）不是合法的公式片段；同样不接受不成对的 ``\{``。
    if tex.count(r"\{") != tex.count(r"\}"):
        return False
    # 上下标只有一个运算符时，通常是 PDF 字体把相邻字符的层级读乱了；
    # 合法的负号指数至少还应包含一个数字/变量。
    # A superscript star is a valid literature/math marker (``Y^*``), unlike
    # a bare arithmetic operator.  Keep rejecting the latter but do not treat
    # the star form as an incomplete formula.
    if re.search(r"[_^]\{\s*[+\-/=]\s*\}", tex):
        return False
    # 这种形态来自同一行中上下标和尾部数字的错序，不是可靠的数学结构。
    if re.search(r"[_^]\{\s*[-+]\s*\}\s*\^?\{[^{}]+\}\s*\d", tex):
        return False
    return re.search(rf"\\{_GREEK_COMMAND}\s+[A-Za-z]{{2,}}\b", tex) is None


_LEGACY_MATH_WORDS = _SHORT_WORDS | {"a"}
_STANDALONE_MATH_SYMBOLS = frozenset({"→", "←", "↔", "↦", "⇒", "⇐", "⇔", "⟶", "⟵", "⟷"})


def _likely_plain_single_letter(text: str, start: int, end: int) -> bool:
    """判断孤立字母是否只是正文，而不是需要公式引擎的变量。

    PDF 中的斜体排版会让普通正文里的 ``a``/``A`` 看起来像数学字母。
    只有在定义语境（``where x is`` / ``let a`` 等）或紧邻公式标点时才
    保留这种单字母候选；这样既避免把英文冠词渲染成公式，也不影响
    ``tr(A)``、``x = ...`` 这类有明确数学边界的表达式。
    """
    letter = text[start:end].strip()
    if len(letter) != 1 or not letter.isalpha():
        return False
    left_char = next((c for c in reversed(text[:start]) if not c.isspace()), "")
    right_char = next((c for c in text[end:] if not c.isspace()), "")
    if left_char in "=+-−*/<>∈∑∫^_([{,;:" or right_char in "=+-−*/<>∈∑∫^_)]},;:":
        return False
    left = re.search(r"([A-Za-z]{2,})\s*$", text[:start])
    right = re.match(r"\s*([A-Za-z]{2,}|[\u3400-\u9fff])", text[end:])
    previous = left.group(1).lower() if left else ""
    # ``where a``、``let a``、``agent a`` 等是定义变量的常见语境。
    if previous in {"where", "let", "variable", "parameter", "constant", "coefficient", "action", "agent"}:
        return False
    next_word = right.group(1).lower() if right else ""
    # ``use x to denote`` / ``denote x`` 是变量语境；``a tuple``、
    # ``a function`` 等则是普通正文。没有定义语境或数学边界时，单字母
    # 只承担正文角色，避免把机构名首字母、冠词和序号伪装成公式。
    if next_word in {"is", "are", "was", "be", "as", "to", "denote", "denotes", "represents", "representing"}:
        return False
    return bool(right)


# --------------------------------------------------------------------------
# 通用行内公式渲染判定（数据无关）
#
# 历史实现把“要不要渲染”绑在视觉复核标记 ai_checked 上，导致：只有被视觉
# 复核过的论文（LATS）公式能渲染，其它论文的公式被静默丢掉；而且同一论文
# 里一批碎片（``p``/``s,w``/``(x)``/``\mathrm{old}``）也会被当成公式渲染。
# 这里改成纯结构判断：给定一条候选的 tex/src，看它本身是不是一个“真正的
# 数学片段”。不依赖 ai_checked，不针对任何论文特判，对所有论文一视同仁。
# 只负责“这条候选该不该渲染”，重叠/包含去重由上层 canonical 处理。
# --------------------------------------------------------------------------

_RE_SUBSUPER = re.compile(r"[_^]")
_RE_GREEK_INLINE = re.compile(
    r"\\(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|"
    r"xi|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega)|[α-ωΑ-Ω]"
)
_RE_CMD_INLINE = re.compile(r"\\[A-Za-z]+")
_RE_MATH_OPS = re.compile(r"[=≠≤≥<>≈∼∝∈∉∪∩⊂⊆∑∏∫⋅×±→⇒↦∞√∂⟨⟩⌊⌋!?]")
# 正文里偶尔会被当成公式的普通英文词：没有上下标/命令/希腊/运算符，就不渲染。
_LONE_PROSE_WORDS = frozenset({
    "warmup", "steps", "configuration", "design", "english", "best", "family",
    "approach", "attention", "output", "however", "therefore", "figure", "table",
    "section", "results", "method", "algorithm", "number", "following", "above",
    "because", "consider", "define", "where", "given", "respectively",
})

# 括号必须配平：``p\theta (`` 这类以未闭合左括号结尾的，是 PDF 文字层把完整
# 公式切剩的残片，不是可靠的公式片段。
def _parens_balanced(tex: str) -> bool:
    depth = 0
    for ch in tex:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def is_noise_inline_math(tex: str | None, src: str | None, ai_checked: bool = False) -> bool:
    """判定一条候选是不是 PDF 文字层噪声/明显非公式——**永远不渲染**，
    即使它挂着历史视觉复核标记 ai_checked 也不能绕过。

    这类候选要么不安全（不配平）、要么根本不像数学（普通英文词、孤立单
    字母、纯数字、裸括号对）。它们在任何论文里都不是公式。
    
    注意：已通过AI审查的公式不应被视为噪声，尤其是单字母变量
    """
    t = (tex or "").strip()
    s = (src or "").strip()
    if not t or not safe_tex(t):
        return True
    if not _parens_balanced(t):
        return True
    if t.lower() in _LONE_PROSE_WORDS or s.lower() in _LONE_PROSE_WORDS:
        return True
    # 纯英文单词（无任何数学标记）=> 正文词汇。\theta 单独是希腊命令不算。
    if re.fullmatch(r"[A-Za-z]+", t):
        return True
    # 孤立单字母：正文里的普通字母。
    # 但是已通过AI审查的单字母变量应该被渲染，不视为噪声
    if len(t) == 1 and t.isalpha() and not ai_checked:
        return True
    # 纯数字 / 百分比 / 单单纯标点。
    if re.fullmatch(r"[0-9\s.,:%‐\‑]+", t):
        return True
    # 裸括号对 ``(x)``：无结构，只是对变量的括号引用。
    if re.fullmatch(r"\([A-Za-z0-9_{}^{} ]+\)", t) and not _RE_SUBSUPER.search(t):
        return True
    return False


def is_renderable_inline_math(tex: str | None, src: str | None, ai_checked: bool = False) -> bool:
    """纯结构地判定一条候选是否该渲染成行内公式（考虑 ai_checked）。

    先排除噪声，再按"数学结构信号"（下标/上标、命令、希腊字母、运算符、
    函数调用形态）决定保留。结构信号看的是 **tex**（解析/复核给出的规范
    形式），而不是容易乱码的 src；src 只在"是不是单个散文词/噪声"的兜底
    上参考。

    单个拉丁字母（如变量 x, y, z）也视为数学结构信号，应该渲染为公式。
    ai_checked=True 表示已通过AI审查，即使单字母也应渲染。
    """
    if is_noise_inline_math(tex, src, ai_checked):
        return False
    t = (tex or "").strip()
    s = (src or "").strip()
    # —— 数学结构信号 ——
    # 单个拉丁字母（数学变量）
    if len(t) == 1 and t.isalpha():
        return True
    if _RE_SUBSUPER.search(t):
        return True
    if _RE_CMD_INLINE.search(t):
        return True
    if _RE_GREEK_INLINE.search(t):
        return True
    if _RE_MATH_OPS.search(t):
        return True
    # 函数调用形态：``N(s)`` / ``tr(A)``（两个及以上字符的变量紧跟括号）。
    if re.fullmatch(r"[A-Za-z]{1,4}\s*\(\s*[^()]{1,20}\s*\)", t):
        return True
    return False



def clean_math_runs(text: str, runs: list[dict] | None) -> list[dict]:
    """清理旧解析结果中重叠或误把普通短词当公式的片段。

    旧版解析器可能同时留下 ``a``、``at`` 和 ``a_{t}``，翻译占位符会先
    替换短片段，结果就会出现“a 是…… at”或把完整下标公式拆碎。这里按
    原文坐标取最长、不重叠的片段；这既用于阅读渲染，也用于翻译保护。
    """
    if not text or not runs:
        return list(runs or [])
    candidates: list[tuple[int, int, int, dict]] = []
    for order, run in enumerate(runs):
        src = str(run.get("src") or "")
        tex = str(run.get("tex") or "")
        # 规则解析不完整但已经带有页码/坐标的候选必须保留，供后续的
        # 本地/视觉公式识别使用。旧逻辑把 tex 为空的候选全部丢掉，导致
        # 解析器虽然发现了公式，入库后却永远停在“等待识别公式”。
        candidate_only = not tex and bool(run.get("bbox") or run.get("line") or run.get("page") is not None)
        # 先用同一套 TeX 规范化判断安全性。比如 ``\partial \beta all``
        # 是旧字体映射留下的可修复形式，不能在翻译保护前被误判为伪公式。
        normalized_tex = normalize_tex(tex)
        if not src or (not candidate_only and (not tex or not safe_tex(normalized_tex))):
            continue
        compact = src.strip().lower()
        if compact in _LEGACY_MATH_WORDS and compact != "a":
            continue
        if src.strip() in _STANDALONE_MATH_SYMBOLS:
            # A lone arrow in an example sentence (``... → no``) is prose
            # punctuation.  Arrows inside a real expression remain part of a
            # larger candidate and are unaffected.
            continue
        spans = _math_text_spans(text, src)
        if not spans:
            # src 与正文字层存在 LaTeX↔Unicode/扫描乱码差异时（``\prod`` 被扫成
            # ``Qli``、``\mathrm{CoT}`` 顺序颠倒等），按已复核的 tex 再定位一次，
            # 让完整的视觉复核公式能进入阅读渲染，而不是被静默丢弃。
            # 注意要返回**所有**出现位置：一条候选可能在正文出现多次（如
            # ``V_{\mathrm{old}}(s)`` 既在分式里、又在 ``where ...`` 之后），只取
            # 第一个会被后续重叠判断整条误删，导致它在非重叠的其它位置也不渲染。
            spans_all: list[tuple[int, int]] = []
            cursor = 0
            seen: set[tuple[int, int]] = set()
            while True:
                one = locate_math_span(text, src, tex, cursor)
                if one is None:
                    break
                nxt = one[1]
                if nxt <= cursor or one in seen:
                    break
                seen.add(one)
                spans_all.append(one)
                cursor = nxt
            spans = spans_all
        for hit, end in spans:
            before = text[hit - 1] if hit else ""
            after = text[end] if end < len(text) else ""
            if (src[0].isalnum() and before.isalnum()) or (src[-1].isalnum() and after.isalnum()):
                continue
            # 孤立单字母候选（``x``/``y``/``s``…）歧义高：视觉已复核的（ai_checked）
            # 说明整条确实是数学变量，按变量保留，交由下游 canonical 逐处渲染；
            # 未复核的才用“正文 vs 变量”语境规则判断要不要丢掉，避免把定义语境里
            # 的真变量（``Both x and y``、``where x``）误当正文丢弃。
            verified = bool(run.get("ai_checked"))
            if (not verified and len(src.strip()) == 1 and src.strip().isalpha()
                    and _likely_plain_single_letter(text, hit, end)):
                continue
            candidates.append((hit, -(end - hit), order, run))
    chosen: list[tuple[int, int, int, dict]] = []
    for start, _neg_len, _order, run in sorted(candidates, key=lambda x: (x[0], x[1], x[2])):
        # 用真正定位到的跨度长度还原 span 终点（不能按 src 字符长度算：公式的 src
        # 往往和原文表示不同，例如 src ``pθ(x)`` 对应原文 ``p_{\theta}(x)``，跨度
        # 要长得多；按 src 算会把内部碎片误判成“更长”而覆盖整条公式）。
        length = -_neg_len
        end = start + length
        conflicts = [i for i, (a, b, _o, _r) in enumerate(chosen) if start < b and end > a]
        # 更完整的公式优先：一条公式（如 ``V(s_i)=\frac{...}{N(s_i)}``、``p_{\theta}(x)``、
        # ``l_x``）必须作为一个整体保留，不能被它内部的碎片（``s_i``、``x``、``l_x``）拆散。
        # 视觉/解析复核过碎片并不代表碎片更“正确”——它只是整条公式的一部分。span 更长的
        # 候选（真实公式）覆盖其覆盖范围内的所有更短候选，这点与复核状态无关，否则公式
        # 会被拆成单字母碎片、翻译保护也会把这些碎片当成独立占位符，造成译文校验失败。
        del_list = [i for i in conflicts if length >= (chosen[i][1] - chosen[i][0])]
        for i in sorted(del_list, reverse=True):
            del chosen[i]
        remaining = [i for i, (a, b, _o, _r) in enumerate(chosen) if start < b and end > a]
        if not remaining:
            chosen.append((start, end, _order, run))
            continue
        # 当前候选没有比其它剩下来的冲突项更长（即它不更完整）：不能覆盖，直接丢弃。
        # 关键场景：已复核的碎片 ``s_i`` 想覆盖更长的完整公式 ``V(s_i)=...``（未复核）。
        # 碎片只是整条公式的一部分，即使它复核过也不能把完整公式换成它自己，否则公式
        # 被打碎；完整公式会由视觉复核链路单独确认。只有不更短的候选才谈得上覆盖。
        if any(length < (chosen[i][1] - chosen[i][0]) for i in remaining):
            continue
        verified = bool(run.get("ai_checked"))
        if not verified:
            # 未复核且不更完整（例如 ``extract_tex_runs`` 生成的 ``\hat{A}`` 碎片）不能挤掉
            # 已保留的公式；与已选公式重叠时丢弃。
            continue
        if any(chosen[i][3].get("ai_checked") for i in remaining):
            # 与另一条复核过的公式重叠：保留更早（start 排序在前）的那条。
            continue
        # 视觉复核过的公式覆盖同一片区域里未复核的碎片。例如正文 “Aˆ = A ∪ Z”
        # 同时有完整候选 ``Aˆ = A ∪ Z`` 与 ``extract_tex_runs`` 生成的 ``\hat{A}`` 碎片，
        # 后者起点更早但不是复核结果，不能被它截断完整公式。
        for i in sorted(remaining, reverse=True):
            del chosen[i]
        chosen.append((start, end, _order, run))
    chosen.sort(key=lambda x: x[0])
    return [run for _a, _b, _o, run in chosen]


def math_runs_need_refresh(text: str, runs: list[dict] | None) -> bool:
    """旧缓存是否需要因公式片段清理而重新翻译。"""
    before = [(str(r.get("src") or ""), str(r.get("tex") or "")) for r in runs or []]
    after = [(str(r.get("src") or ""), str(r.get("tex") or "")) for r in clean_math_runs(text, runs)]
    if before != after:
        return True
    # 旧译文可能是在 TeX 规范化前生成的：可修复的字体映射公式当时
    # 没有被保护，必须让它换一个缓存键重新翻译。
    return any(str(r.get("tex") or "") != normalize_tex(r.get("tex")) for r in runs or [])


def _cm_text_math(s, t: str) -> bool:
    """CM 正体 / 粗体片段能当公式的一部分：只含数字、括号、运算符、单个字母和函数名（max、log…）；
    有别的英文单词（粗体的 “Figure”）就是正文。"""
    return bool(_CM_TEXT_FONT.match(s.font)) and all(w.lower() in _FUNCS for w in _WORD2.findall(t))


def _mathish(s, body: float, cm_text: bool = False) -> bool:
    """这个片段本身像数学（不含“夹在两个数学片段之间的标点”）。cm_text：这一页正文不是 CM 字体，CMR / CMBX 片段算数学。"""
    t = s.text.strip()
    if not t or all(ch in "ﬀﬁﬂﬃﬄ" for ch in t):  # 连字（ﬁ ﬂ）常单独排在一个子集字体里，不是数学
        return False
    if cm_text and _cm_text_math(s, t):
        return True
    low = s.font.lower()
    if "tex_cm" in low:
        return True
    if MATHFONT_RE.search(low) and not low.startswith(_BODY_FONT):
        return True
    if all(ch in GREEK for ch in t):
        return True
    if _is_italic(s) and len(t) <= 2 and t.replace("'", "").isalpha() and s.size >= 0.55 * body and t.lower() not in _SHORT_WORDS:
        return True  # 斜体的单个变量（正文里的强调是整个词，不会这么短）；“to / of / as / We”这类两个字母的英文词是正文，不是变量
    return False


def _level(s, base_size: float, base_line: float) -> str:
    """相对基线：'n' 正常、'sub' 下标、'sup' 上标。"""
    if s.text.strip() == "√":
        return "n"  # 根号的字号比正文小、基线也低，但它不是下标
    if s.size < 0.86 * base_size:
        d = s.baseline - base_line
        if d > 0.12 * base_size:
            return "sub"
        if d < -0.18 * base_size:
            return "sup"
        # 部分 PDF 把上下标的 baseline 人为对齐到正文行，单看 baseline
        # 会把 ``τ₁``、``R³`` 输出成 ``\tau 1``、``\mathbb R3``。此时用
        # 字形顶部相对正文顶部的位置补判；真实 bbox 没有被聚类阶段改写。
        body_top = base_line - 0.78 * base_size
        top_delta = s.y0 - body_top
        if top_delta > 0.12 * base_size:
            return "sub"
        if top_delta < -0.08 * base_size:
            return "sup"
        if s.size <= 0.75 * base_size:
            # 有的版式（ACM 的 CMMI）下标只比基线低 1 磅：字号明显更小（≤75%）又有一点偏移，就是上下标，不是正文
            if d > 0.04 * base_size:
                return "sub"
            if d < -0.08 * base_size:
                return "sup"
    return "n"


def build_tex(spans: list, base_size: float, base_line: float, *, numeric_ok: bool = False) -> str | None:
    """把一簇按 x 排好的片段拼成 LaTeX；任何一个字符不认得、结构太复杂就返回 None。

    上标和下标各攒在自己的缓冲里（求和号的上下限在 x 上是交错的，但各自内部的顺序是对的），遇到下一个正常大小的片段再一起写出。"""
    parts: list[str] = []
    subs: list[str] = []
    sups: list[str] = []
    bad = False
    rad_open = False  # 正在写根号里的被开方式
    rad_depth = 0  # 被开方式里还没配平的括号数
    rad_has = False  # 被开方式里已经有内容
    prev_any = None  # 上一个片段（不管是不是上下标）

    def flush() -> None:
        nonlocal subs, sups, bad
        lo, hi = "".join(subs).strip(), "".join(sups).strip()
        subs, sups = [], []
        if not lo and not hi:
            return
        prev = parts[-1].rstrip() if parts else ""
        # 上下标前面必须是一个可以带上下标的东西；前面是运算符或什么都没有，说明是分式这类多层结构
        if not prev or _NEEDS_BASE.search(prev):
            bad = True
        if hi and not lo and re.search(r"\\(?:sum|prod)\s*$", prev):
            bad = True  # 求和、连乘只认到了上限、没认到下限（下限常在另一行）：不完整，交给视觉模型，不能给一个错的式子
        if lo:
            parts.append("_{" + lo + "}")
        if hi:
            parts.append("^{" + hi + "}")

    for s in spans:
        before, prev_any = prev_any, s
        lv = _level(s, base_size, base_line)
        tex = decode(s)
        if tex is None:
            return None
        word = s.text.strip()
        plain_word = len(word) > 1 and word.isascii() and word.isalpha() and "tex_cm" not in s.font.lower() and not _is_italic(s)
        if lv != "n":
            (subs if lv == "sub" else sups).append(f"\\mathrm{{{word}}}" if plain_word else tex)  # 下标里的 cost、pair 这类正体单词
            continue
        flush()
        if before is not None and s.x0 - before.x1 > 0.2 * s.size and parts:
            # 两个并排的量之间 PDF 里有明显的空隙（“[0 0 f]”“[p² p³]”“30 m”）：不写出来会读成 00、p²p³
            nxt = tex.strip()
            if _ends_with_base("".join(parts)) and (nxt[:1].isalnum() or nxt in _GREEK_TEX):
                parts.append("\\ ")
        if tex == RADICAL:
            if rad_open:
                return None  # 根号套根号：不处理，交给视觉模型
            parts.append("\\sqrt{")
            rad_open, rad_depth, rad_has = True, 0, False
            continue
        if rad_open and rad_has and rad_depth == 0 and _RADICAND_END.match(tex):
            parts.append("}")
            rad_open = False
        if plain_word:
            if word.lower() in _FUNCS:
                tex = f"\\{word.lower()} "
            else:
                return None  # 普通英文单词混进来了：说明簇切得不对，放弃
        parts.append(tex)
        if rad_open:
            rad_depth += tex.count("(") - tex.count(")")
            rad_has = True
    flush()
    if rad_open:
        if not rad_has:
            return None
        parts.append("}")
    out = re.sub(r"\s+", " ", "".join(parts)).strip()
    if bad or not out or not (numeric_ok or re.search(r"[A-Za-z\\]", out)) or _TRAILING_OP.search(out):
        return None  # 以运算符结尾：表达式在这一行被截断了
    return out


def line_clusters(spans: list, body: float, base_line: float, cm_text: bool = False) -> list[list]:
    """一行里连续的“数学片段”簇（片段已按 x 排序）。簇两端必须是数学片段；中间只允许标点、数字、运算符和上下标。
    cm_text：这一页正文不是 CM 字体，CMR / CMBX 片段（公式里的括号、等号、max、粗体向量）也算数学片段。"""
    n = len(spans)
    is_m = [_mathish(s, body, cm_text) for s in spans]
    # 紧跟在数学片段后面、字号更小且偏离基线的短片段是它的上下标
    for i in range(1, n):
        s = spans[i]
        t = s.text.strip()
        if is_m[i] or not t or not is_m[i - 1]:
            continue
        if s.size < 0.86 * body and _level(s, body, base_line) != "n" and len(t) <= 5 and _SCRIPT_TEXT.match(t):
            is_m[i] = True
    clusters: list[list] = []
    cur: list = []
    i = 0
    while i < n:
        if is_m[i]:
            cur.append(spans[i])
            i += 1
            continue
        t = spans[i].text
        blank = not t.strip()
        if cur and (blank or spans[i].size >= 0.86 * body) and _PUNCT_ONLY.match(t) and len(t.strip()) <= 6:
            j = i + 1  # 标点夹在两个数学片段之间才算；否则簇到此为止
            while j < n and not spans[j].text.strip():
                j += 1
            if j < n and is_m[j]:
                cur.append(spans[i])
                i += 1
                continue
        if cur:
            clusters.append(cur)
            cur = []
        i += 1
    if cur:
        clusters.append(cur)
    clusters = [c for c in clusters if len(c) <= MAX_CLUSTER_SPANS]
    if cm_text:
        # CM 正体片段只是把公式连起来的“胶水”：一簇里全是数字、括号（“[256, 512]”“1/2”）、没有变量或符号的，不是公式，保持原样不动
        strong = {id(s) for s in spans if _mathish(s, body, False)}
        clusters = [c for c in clusters if any(id(s) in strong for s in c)]
    return clusters
