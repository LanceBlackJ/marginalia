from __future__ import annotations

from paperdesk.parsing.inline_math import is_renderable_inline_math


def test_renderable_keeps_balanced_structured_formula_visible():
    assert is_renderable_inline_math(
        r"V(s_i)=\frac{V(s_{i-1})N(s_{i-1})+r}{N(s_i)}",
        r"V(s_i)=\frac{V(s_{i-1})N(s_{i-1})+r}{N(s_i)}",
    )


def test_renderable_does_not_turn_article_or_lone_variable_into_math():
    # 纯英文词 / 孤立单字母 / 不完整 TeX 均不是可渲染公式。
    assert not is_renderable_inline_math("a", "a")
    assert not is_renderable_inline_math("theta", "theta")
    assert not is_renderable_inline_math("warmup", "warmup")
    assert not is_renderable_inline_math(r"\frac{a", r"\frac{a")


def test_renderable_keeps_explicit_greek_tex_visible():
    assert is_renderable_inline_math(r"\theta", r"\theta")


def test_renderable_keeps_short_function_notation_visible():
    assert is_renderable_inline_math("N(s)", "N(s)")
    assert is_renderable_inline_math(r"V_{\mathrm{old}}(s)", r"V old(s)")


def test_renderable_rejects_pdf_noise_and_bare_parens():
    # PDF 文字层噪声 / 裸括号对 / 纯数字不应渲染成公式。
    assert not is_renderable_inline_math("(x)", "(x)")
    assert not is_renderable_inline_math("s, w", "s, w")
    assert not is_renderable_inline_math("50", "50")
    # 未闭合左括号的残片（如 ``p\theta (``）不可靠，拒绝渲染。
    assert not is_renderable_inline_math(r"y \sim p\theta (", "y ~ pθ(")


def test_renderable_is_data_independent_not_reviewed_gated():
    # 不依赖任何 ai_checked 视觉复核标记：结构上像公式的候选即可渲染，
    # 对 LATS / Corridor / FINDER 及任何论文一视同仁。
    assert is_renderable_inline_math(r"p_{\theta}(x)=\prod_{i=1}^{l_x}p_{\theta}(x[i]|x[1\ldots i-1])", "pθ(x) = Qli x=1 pθ(x[i]|x[1 ... i-1])")
    assert is_renderable_inline_math(r"z_i \sim p_{\theta}^{\text{CoT}}(x,z_{1\ldots i-1})", "zi ~ p CoTθ (x, z 1···i-1)")
    assert is_renderable_inline_math(r"s_{0}", "s 0")
    # 杂志里被当成公式的普通英文词仍被拒。
    assert not is_renderable_inline_math("configuration", "configuration")
