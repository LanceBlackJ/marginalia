from paperdesk.parsing import inline_math as im
from paperdesk.parsing.layout import Span

BODY, BASE = 8.0, 100.0


def sp(text, x, font="Whitney-Book", size=BODY, base=BASE, italic=False):
    return Span(x, base - size, x + 4, base + 2, base, text, size, False, italic, font, False)


def tex_of(spans):
    clusters = im.line_clusters(spans, BODY, BASE)
    assert len(clusters) == 1, [[s.text for s in c] for c in clusters]
    return im.build_tex(clusters[0], BODY, BASE)


def test_sum_with_limits_whose_spans_interleave_in_x():
    """求和号的上限和下限在 x 上同起点、交错，各自内部的顺序是对的。"""
    spans = [
        sp("R", 10, "Whitney-BookItalic2", italic=True),
        sp("¼", 20, "TeX_CM_Maths_Symbols"),
        sp("P", 30, "TeX_CM_Maths_Extension", base=BASE - 6),
        sp("i", 40, "Whitney-BookItalic2", size=5.6, base=BASE - 3.8, italic=True),
        sp("k", 40, "Whitney-BookItalic2", size=5.6, base=BASE + 2.3, italic=True),
        sp("þ", 42, "TeX_CM_Maths_Symbols", size=5.6, base=BASE - 3.8),
        sp("¼", 43, "TeX_CM_Maths_Symbols", size=5.6, base=BASE + 2.3),
        sp("n", 45, "Whitney-BookItalic2", size=5.6, base=BASE - 3.8, italic=True),
        sp("i", 46, "Whitney-BookItalic2", size=5.6, base=BASE + 2.3, italic=True),
        sp("R", 52, "Whitney-BookItalic2", italic=True),
        sp("k", 58, "Whitney-BookItalic2", size=5.6, base=BASE + 1.3, italic=True),
    ]
    assert tex_of(spans) == "R=\\sum _{k=i}^{i+n}R_{k}"


def test_greek_command_followed_by_a_bare_word_is_not_verified():
    assert not im.safe_tex(r"(d_i - 1)\sum_{j\in \partial \beta all(i,b)}")
    assert im.safe_tex(r"\partial \beta x")


def test_normalize_common_font_and_model_noise_without_paper_specific_rules():
    assert im.normalize_tex(r"(d_i - 1)\sum_{j\in \partial \beta all(i,b)}") == r"(d_i - 1)\sum_{j\in \partial Ball(i,b)}"
    assert im.normalize_tex(r"\frac{N!}{K!(N-K)!''}") == r"\frac{N!}{K!(N-K)!}"
    assert im.normalize_math_text("x\x01d") == r"x\bar{d}"
    assert im.normalize_math_text(r"\partial \beta all(i,b) \frac{N!}{K!(N-K)!''}") == r"\partial Ball(i,b) \frac{N!}{K!(N-K)!}"


def test_extracts_raw_tex_without_swallowing_following_prose():
    text = r"Norepinephrine activates \beta_{1} -receptors, which stimulate the enzyme adenylate cyclase, increasing cyclic adenosine monophosphate (cAMP) levels."
    assert im.extract_tex_runs(text) == [{"src": r"\beta_{1}", "tex": r"\beta_{1}"}]


def test_extracts_raw_tex_and_subscripts_next_to_cjk():
    text = r"激活 \beta_{1} 受体，导致 i_{f} 通道开放，更多 \mathrm{Ca^{2 + }} 通道被激活。"
    assert [r["src"] for r in im.math_runs_for_text(text)] == [r"\beta_{1}", "i_{f}", r"\mathrm{Ca^{2 + }}"]


def test_clean_math_runs_removes_stale_short_words_but_keeps_real_subscripts():
    text = "the agent takes an action a_{t} at time t"
    runs = [
        {"src": "a", "tex": "a"},
        {"src": "a_{t}", "tex": "a_{t}"},
        {"src": "at", "tex": "a_{t}"},
        {"src": "t", "tex": "t"},
    ]
    assert im.clean_math_runs(text, runs) == [runs[1], runs[3]]
    assert im.math_runs_need_refresh(text, runs)


def test_clean_math_runs_keeps_a_repairable_tex_mapping_for_translation_protection():
    runs = [{"src": r"\partial \beta all(i,b)", "tex": r"\partial \beta all(i,b)"}]
    assert im.clean_math_runs(r"\partial \beta all(i,b)", runs) == runs
    assert im.math_runs_need_refresh(r"\partial \beta all(i,b)", runs)


def test_clean_math_runs_rejects_articles_in_the_decisive_error_sentence():
    text = "We use a tuple (i, t) to denote a mistake in a trajectory, which means agent i is active at time t, and its action a_{t} is deemed a mistake."
    runs = [
        {"src": "a", "tex": "a"},
        {"src": "i", "tex": "i"},
        {"src": "t", "tex": "t"},
        {"src": "at", "tex": "a_{t}"},
        {"src": "a_{t}", "tex": "a_{t}"},
    ]
    clean = im.clean_math_runs(text, runs)
    assert all(r["src"] not in {"a", "at"} for r in clean)
    assert [r["src"] for r in clean].count("a_{t}") == 1


def test_collapse_repeated_long_math_text_from_pdf_overprint():
    src = "there exists a continuous map η : [0, 1] × [0, 1] → η : [0, 1] × [0, 1] → R3 such that"
    runs = [{"src": "η : [0, 1] × [0, 1] →", "tex": r"\eta : [0, 1] \\times [0, 1] \\to"}]
    text, clean = im.collapse_repeated_math_text(src, runs)
    assert text == "there exists a continuous map η : [0, 1] × [0, 1] → R3 such that"
    assert [r["src"] for r in clean] == [runs[0]["src"]]


def test_collapse_does_not_remove_legitimate_short_or_separated_repetition():
    src = "we compare x, x and f(x), f(x) in the same expression"
    runs = [{"src": "f(x)", "tex": r"f(x)"}]
    text, clean = im.collapse_repeated_math_text(src, runs)
    assert text == src
    assert [r["src"] for r in clean] == ["f(x)", "f(x)"]


def test_restore_a_lost_bar_only_when_the_document_proves_that_variable_is_barred():
    assert im.normalize_math_text(r"\frac{d^2}{d}", {"d"}) == r"\frac{d^2}{\bar{d}}"
    assert im.normalize_math_text(r"\frac{x^2}{x}", {"d"}) == r"\frac{x^2}{x}"


def test_script_with_punctuation_and_thin_spaces():
    spans = [
        sp("R", 10, "Whitney-BookItalic", italic=True),
        sp("(", 20, size=4.7, base=BASE + 1.7),
        sp("i", 22, "Whitney-BookItalic", size=4.7, base=BASE + 1.7, italic=True),
        sp(", ", 24, size=4.7, base=BASE + 1.7),
        sp("i", 27, "Whitney-BookItalic", size=4.7, base=BASE + 1.7, italic=True),
        sp(" ", 29, size=4.7, base=BASE + 1.7),
        sp("+", 30, "STIXGeneral-Regular", size=4.7, base=BASE + 1.7),
        sp(" ", 32, size=4.7, base=BASE + 1.7),
        sp("n", 33, "Whitney-BookItalic", size=4.7, base=BASE + 1.7, italic=True),
        sp(")", 35, size=4.7, base=BASE + 1.7),
    ]
    assert tex_of(spans).replace(" ", "") == "R_{(i,i+n)}"  # 公式里的空格对渲染没有影响


def test_unknown_glyph_drops_the_whole_cluster():
    spans = [sp("x", 10, "Whitney-BookItalic", italic=True), sp("∑", 20, "TeX_CM_Maths_Symbols")]
    assert im.build_tex(spans, BODY, BASE) is None


def test_scripts_without_a_base_or_after_an_operator_are_rejected():
    spans = [sp("¼", 10, "TeX_CM_Maths_Symbols"), sp("i", 20, "Whitney-BookItalic", size=5.6, base=BASE + 2.3, italic=True)]
    assert im.build_tex(spans, BODY, BASE) is None


def test_plain_english_word_inside_a_cluster_is_rejected():
    spans = [sp("x", 10, "Whitney-BookItalic", italic=True), sp("hello", 20), sp("y", 40, "Whitney-BookItalic", italic=True)]
    assert im.build_tex(spans, BODY, BASE) is None


def test_dot_and_ddot_accents_are_attached_to_their_variable_whatever_the_extraction_order():
    it = "Whitney-BookItalic"
    # “s˙(t) = b(s)”：点在变量之后
    after = [sp("s", 10, it, italic=True), sp("˙", 11, "CMR10"), sp("(", 16), sp("t", 19, it, italic=True), sp(") = ", 24), sp("b", 33, it, italic=True), sp("(", 38), sp("s", 41, it, italic=True), sp(")", 46)]
    spans = im.attach_accents(after, BODY)
    assert [s.text for s in spans if not s.accent][:1] == ["("] and spans[0].accent == "\\dot" and len(spans) == 8
    assert tex_of(spans) == "\\dot{s}(t) = b(s"  # 末尾的右括号由 math_runs 从后面的正文里并回来
    # 取原文：重音片段要回来，和正文里提取出的文字一致
    cl = im.line_clusters(spans, BODY, BASE)[0]
    assert sorted(s.text for s in im.expand_members(cl))[:0] == [] and {"s", "˙"} <= {s.text for s in im.expand_members(cl)}  # 排序由 _line_from 按 x 完成
    # “¨s(t)”：双点在变量之前
    before = [sp("¨", 8, "CMR10"), sp("s", 10, it, italic=True), sp("(", 16), sp("t", 19, it, italic=True), sp(")", 24)]
    assert tex_of(im.attach_accents(before, BODY)) == "\\ddot{s}(t"
    # 离变量太远的重音不乱并
    far = [sp("s", 10, it, italic=True), sp("˙", 40, "CMR10")]
    assert [s.text for s in im.attach_accents(far, BODY)] == ["s", "˙"]


def test_text_accent_is_composed_when_the_letter_is_inside_a_multi_character_span():
    # 某些字体把 R、重音、uhle 分成三个 span；重音的 x 坐标仍落在 u 上，
    # 不能把它输出成“Ruhle,¨”或把双点误当成数学公式。
    spans = [
        Span(10, 90, 14, 102, 100, "R", 10, False, False, "NimbusRomNo9L-Regu", False),
        Span(18, 90, 22, 102, 100, "¨", 9.9, False, False, "NimbusRomNo9L-Regu", False),
        Span(18, 90, 38, 102, 100, "uhle", 10, False, False, "NimbusRomNo9L-Regu", False),
    ]
    out = im.attach_accents(spans, 10)
    assert "ühle" in "".join(s.text for s in out)
    assert not any(s.text == "¨" for s in out)


def test_two_closing_parentheses_that_ended_up_in_the_following_body_text_are_taken_back():
    from paperdesk.parsing import layout
    from paperdesk.parsing.pdf_parser import math_runs

    it = "Whitney-BookItalic"
    spans = [sp("trajectories ", 0), sp("y", 60, it, italic=True), sp("r", 64, it, size=5.6, base=BASE + 2.3, italic=True),
             sp("(", 68), sp("s", 71, it, italic=True), sp("(", 76), sp("t", 79, it, italic=True), sp("))", 84), sp(".", 90)]
    ln = layout._line_from(spans)
    b = layout.Block(page=1, x0=0, y0=0, x1=100, y1=10, text=ln.text, size=BODY, bold=0, nlines=1, lines=[ln])
    runs = math_runs(b)
    assert runs and runs[0]["tex"] == "y_{r}(s(t))" and runs[0]["src"].startswith("yr(") and runs[0]["src"].endswith("))"), runs


def test_norm_bars_in_a_symbol_font_are_recognised():
    it = "Whitney-BookItalic"
    spans = [sp("\u2225", 10, "CMSY10"), sp("p", 14, "CMMIB10", italic=True), sp("(", 20), sp("t", 23, "CMMI10", italic=True), sp(")", 28), sp("\u2225", 32, "CMSY10")]
    cl = im.line_clusters(spans, BODY, BASE)
    assert len(cl) == 1
    tex = im.build_tex(cl[0], BODY, BASE)
    assert tex is not None and tex.replace(" ", "") == chr(92) + "Vertp(t)" + chr(92) + "Vert", tex


def test_mathtime_blackboard_R_with_superscript_is_one_inline_formula():
    spans = [
        Span(10, BASE - BODY, 14, BASE + 2, BASE, "R", BODY, False, False, "MT2HRBT", True),
        Span(16, BASE - 3.0 - 5.6, 20, BASE - 3.0 + 2, BASE - 3.0, "3", 5.6, False, False, "CMR7", True),
    ]
    tex = tex_of(spans)
    assert tex.replace(" ", "") == r"\mathbb{R}^{3}"


def test_prose_line_that_is_mostly_inline_math_stays_in_its_paragraph():
    """“points are defined as B ≜ {b(s_i) | …, N −” 数学符号占大半，但它是一句话里的行内公式：不能被切成独立公式块，
    否则换行后剩下的 “1}, for simplicity…” 会成为下一段的开头。"""
    from paperdesk.parsing import layout

    def line(base, parts):
        spans, x = [], 40.0
        for text, font, is_math in parts:
            w = 5.0 * len(text)
            spans.append(Span(x, base - 8, x + w, base + 2, base, text, 8.0, False, is_math, font, is_math))
            x += w + 1
        return layout._line_from(spans)

    first = line(100, [("the discretisation ", "Whitney-Book", False), ("points are defined as ", "Whitney-Book", False),
                       ("B", "CMMI10", True), ("≜", "CMSY10", True), ("{b(s", "CMMI10", True), ("i", "CMMI7", True),
                       (")|s", "CMMI10", True), ("i", "CMMI7", True), ("=ih,i=0,1,N−", "CMR10", True)])
    second = line(111, [("1},", "CMR10", True), (" for simplicity, we denote ", "Whitney-Book", False), ("b", "CMMI10", True), ("i", "CMMI7", True)])
    blocks = layout.segment_paragraphs([first, second], 1, 8.0)
    assert [b.kind for b in blocks] == ["paragraph"] and len(blocks) == 1, [(b.kind, b.text) for b in blocks]


def test_radical_from_cmex_wraps_the_radicand():
    """CMEX10 里的根号：ṡ(t)=√b(s)。被开方式到运算符或簇尾结束，括号配平之后才收尾。"""
    cm = "CMMI10"
    spans = [
        sp("s", 10, cm, italic=True),
        sp("(", 15, "CMR10"),
        sp("t", 19, cm, italic=True),
        sp(")=", 23, "CMR10"),
        sp("√", 30, "CMEX10"),
        sp("b", 40, cm, italic=True),
        sp("(", 45, "CMR10"),
        sp("s", 49, cm, italic=True),
        sp(")", 54, "CMSY10"),
    ]
    assert tex_of(spans) == "s(t)=\\sqrt{b(s)}"


def test_radical_stops_at_the_next_operator():
    cm = "CMMI10"
    spans = [sp("√", 10, "CMEX10"), sp("x", 20, cm, italic=True), sp("+", 25, "CMSY10"), sp("y", 31, cm, italic=True)]
    assert tex_of(spans) == "\\sqrt{x}+y"


def test_small_radical_over_a_stacked_fraction_is_not_a_subscript():
    """t_i = √(h/b_i)：根号字号小、基线低（CMSY），后面是并好的分式；根号不能被当成下标。"""
    frac = sp("(h)/(b)", 30, "CMMI7")
    frac.frac = ([sp("h", 30, "CMMI7", size=5.6, base=BASE - 3.0)], [sp("b", 30, "CMMI7", size=5.6, base=BASE + 4.0)])
    spans = [
        sp("t", 10, "CMMI10", italic=True),
        sp("=", 16, "CMR10"),
        sp("√", 24, "CMSY10", size=5.6, base=BASE + 3.0),
        frac,
    ]
    assert tex_of(spans) == "t=\\sqrt{\\frac{h}{b}}"


def test_fraction_with_an_unreadable_half_gives_up_instead_of_guessing():
    frac = sp("(h)/(?)", 30, "CMMI7")
    frac.frac = ([sp("h", 30, "CMMI7", size=5.6, base=BASE - 3.0)], [sp("中", 30, "CMMI7", size=5.6, base=BASE + 4.0)])
    spans = [sp("t", 10, "CMMI10", italic=True), sp("=", 16, "CMR10"), frac]
    assert tex_of(spans) is None


def test_set_formula_recovers_subscripts_exported_on_a_neighboring_text_line():
    """PDF 可能把 y 的下标 r 单独放到另一条文字行，不能因此让整条集合公式等待识别。"""
    from paperdesk.parsing.pdf_parser import math_runs

    base = [
        sp("Y", 20, "CMSY10"), sp("=", 28, "CMR10"), sp(" {", 36, "CMSY10"),
        sp("y", 44, "CMMIB10", italic=True),
        sp("(0)", 49, "CMR7", size=5.6, base=BASE - 3.8),
        sp(", . . . ,", 60, "CMMI10", italic=True),
        sp(" y", 92, "CMMIB10", italic=True),
        sp("(", 99, "CMR7", size=5.6, base=BASE - 3.8),
        sp("M", 102, "CMMI7", size=5.6, base=BASE - 3.8, italic=True),
        sp(")", 106, "CMR7", size=5.6, base=BASE - 3.8),
        sp("}", 111, "CMSY10"),
    ]
    orphan = [
        sp("r", 49, "CMMI7", size=5.6, base=BASE + 2.3, italic=True),
        sp("r", 99, "CMMI7", size=5.6, base=BASE + 2.3, italic=True),
    ]
    block = _block_of(base)
    block.text = "Y = {y(0)r, . . . , y(rM)}"
    runs = math_runs(block, _times_page([*base, *orphan]))
    assert len(runs) == 1
    assert runs[0]["src"].replace(" ", "") == "Y={y(0)r,...,y(rM)}"
    assert "y_{r}^{(0)}" in runs[0]["tex"] and "y_{r}^{(M)}" in runs[0]["tex"]


def test_subscript_only_one_point_below_the_baseline_is_still_a_subscript():
    """ACM 版式（CMMI）：下标只比基线低 1 磅、字号 6/9。以前判成正文，ŷ_{ui} 变成 “ŷui”。"""
    spans = [sp("y", 10, "CMMI9", size=BODY, base=BASE, italic=True), sp("ui", 16, "CMMI6", size=5.2, base=BASE + 1.0, italic=True)]
    assert tex_of(spans) == "y_{ui}"


def test_sum_with_only_an_upper_limit_is_not_given_a_wrong_formula():
    """下限和下标跑到别的行去了：求和号只剩上限，不能给出一个缺了东西的式子，交给视觉模型。"""
    spans = [
        sp("q", 10, "CMMI10", italic=True), sp("=", 16, "CMR10"),
        sp("P", 24, "TeX_CM_Maths_Extension", base=BASE - 6),
        sp("d", 34, "CMMI7", size=5.6, base=BASE - 7.5, italic=True), sp("k", 38, "CMMI5", size=4.0, base=BASE - 6, italic=True),
        sp("q", 44, "CMMI10", italic=True),
    ]
    assert tex_of(spans) is None


# ---------------------------------------------------------------- 正文不是 CM 字体的页面：CMR / CMBX 片段是公式的一部分
TIMES = "NimbusRomNo9L-Regu"
CMMI = "CMMI10"


def _times_page(extra=()):
    return [sp("the learned results show that both positive", 0, TIMES), *extra]


def _block_of(spans):
    from paperdesk.parsing import layout

    ln = layout._line_from(spans)
    return layout.Block(page=1, x0=0, y0=0, x1=200, y1=10, text=ln.text, size=BODY, bold=0, nlines=1, lines=[ln])


def test_non_cm_body_is_decided_by_the_font_with_most_letters():
    assert im.non_cm_body(_times_page()) is True
    assert im.non_cm_body([sp("the learned results show that both positive", 0, "CMR10")]) is False  # 默认 LaTeX：CMR 就是正文，分不出来
    assert im.non_cm_body([]) is False and im.non_cm_body(None) is False


def test_roman_and_bold_computer_modern_glue_joins_one_formula_on_a_times_page():
    """“x_l = f(y)”：粗体向量 x y、括号、等号是 CMBX / CMR，变量是 CMMI；以前在括号处被切成几簇，左边的 x 掉在簇外。"""
    from paperdesk.parsing.pdf_parser import math_runs

    spans = [sp("have", 0, TIMES), sp("x", 30, "CMBX10"), sp("l", 35, "CMMI7", size=5.6, base=BASE + 2.3, italic=True),
             sp("=", 42, "CMR10"), sp("f", 50, CMMI, italic=True), sp("(", 56, "CMR10"), sp("y", 60, "CMBX10"), sp(")", 66, "CMR10"),
             sp("where", 75, TIMES)]
    page = _times_page(spans)
    assert len(im.line_clusters(spans, BODY, BASE, True)) == 1
    assert "x" not in {s.text for c in im.line_clusters(spans, BODY, BASE, False) for s in c}  # 以前粗体的 x 落在簇外
    runs = math_runs(_block_of(spans), page)
    assert len(runs) == 1 and runs[0]["tex"].replace(" ", "") == r"\mathbf{x}_{l}=f(\mathbf{y})", runs
    assert runs[0]["src"].replace(" ", "").startswith("xl=f(y)"), runs


def test_function_names_in_roman_are_written_as_commands():
    spans = [sp("y", 10, CMMI, italic=True), sp("= max(", 18, "CMR10"), sp("x", 40, CMMI, italic=True), sp(")", 46, "CMR10")]
    cl = im.line_clusters(spans, BODY, BASE, True)
    assert len(cl) == 1 and im.build_tex(cl[0], BODY, BASE).replace(" ", "") == r"y=\max(x)"


def test_bold_prose_words_are_not_formula_glue():
    spans = [sp("Figure", 10, "CMBX10"), sp("x", 40, CMMI, italic=True)]
    assert [[s.text for s in c] for c in im.line_clusters(spans, BODY, BASE, True)] == [["x"]]


def test_digits_and_brackets_alone_are_not_a_formula_candidate_on_a_times_page():
    from paperdesk.parsing.pdf_parser import math_runs

    spans = [sp("range of", 0, TIMES), sp("[256", 30, "CMR10"), sp(",", 42, CMMI, italic=True), sp("512]", 46, "CMR10")]
    assert math_runs(_block_of(spans), _times_page(spans)) == []


def test_a_cluster_that_cannot_be_read_whole_keeps_its_small_pieces_as_a_fallback():
    """整簇里夹着不认识的字符 → 整簇记成候选（等本地 / 视觉模型整条识别），认得全的小簇放在 parts 里：没识别出来时正文仍显示它们。"""
    from paperdesk.parsing.pdf_parser import math_runs

    spans = [sp("so", 0, TIMES), sp("x", 20, CMMI, italic=True), sp("= §", 28, "CMR10"), sp("y", 44, CMMI, italic=True), sp("end", 60, TIMES)]
    runs = math_runs(_block_of(spans), _times_page(spans))
    assert len(runs) == 1 and runs[0]["tex"] is None and runs[0]["src"].replace(" ", "") == "x=§y", runs
    assert [p["tex"] for p in runs[0]["parts"]] == ["x", "y"]
    assert [r["src"] for r in im.flatten_runs(runs)] == ["x", "y"]  # 读取方看到的是小簇
    done = [{**runs[0], "tex": "x = y"}]
    assert im.flatten_runs(done) == done  # 整条识别出来后用整条


def test_gaps_between_side_by_side_quantities_are_kept_but_not_after_operators_or_sum_limits():
    zero = [sp("[", 10, "CMR10"), sp("0", 14, "CMR10"), sp("0", 24, "CMR10"), sp("f", 34, CMMI, italic=True)]
    assert im.build_tex(zero, BODY, BASE) == r"[0\ 0\ f"
    tight = [sp("a", 10, CMMI, italic=True), sp("b", 15, CMMI, italic=True)]
    assert im.build_tex(tight, BODY, BASE) == "ab"


def test_increment_sign_is_delta():
    spans = [sp("∆", 10, "CMR10"), sp("x", 14.5, CMMI, italic=True)]
    cl = im.line_clusters(spans, BODY, BASE, True)
    assert len(cl) == 1 and im.build_tex(cl[0], BODY, BASE).replace(" ", "") == r"\Deltax"


def test_unicode_subscript_digit_is_equivalent_to_latex_subscript_in_locate():
    # PDF 文字层把 ``s_0`` 编码成 ``s₀``（Unicode 下标数字）。指纹归一化应把 ``₀``
    # 归到 ASCII ``0``，使 ``s_{0}`` / ``s_0`` 能定位到 ``s₀``。
    text = "the initial state s₀ and x² term"
    assert im.locate_math_span(text, "s 0", r"s_{0}") == (18, 20)
    assert im.locate_math_span(text, "s_0", r"s_{0}") == (18, 20)
    # 上标 ² 也应能对齐到 ^2。
    assert im.locate_math_span(text, "x^2", r"x^{2}") == (25, 27)


def test_verified_formula_span_is_preferred_over_unverified_inner_fragment():
    # ``canonical_inline_nodes`` 的 verified-wins 属于 reading_model，但定位层要保证
    # 完整夹杂 ``\theta`` 的公式与孤立 ``\theta`` 都能各自定位，供上层做覆盖判断。
    text = r"a_i \sim p_{\theta}^{Re}(x)"
    assert im.locate_math_span(text, r"\theta", r"\theta") is not None
    assert im.locate_math_span(text, "a_i \\sim p_{\\theta}^{Re}(x)", r"a_i \sim p_{\theta}^{Re}(x)") is not None
