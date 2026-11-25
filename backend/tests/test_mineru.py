"""MinerU 适配器与回退：用合成的 middle_json，不连真实服务。"""
from __future__ import annotations

from pathlib import Path

import pytest

import pdfgen  # noqa: F401  (保证 tests 路径已加入)
from paperdesk.parsing import mineru_adapter, mineru_client, parse_best
from paperdesk.parsing.pdf_parser import PdfError

SIZES = [(600.0, 800.0), (600.0, 800.0)]


def blk(t, text, bbox=(0.1, 0.1, 0.9, 0.2), **kw):
    return {"type": t, "index": 0, "bbox": list(bbox), "content": [{"type": "text", "content": text}], **kw}


def mid(pages):
    return {"pages": [{"page_idx": i, "blocks": b} for i, b in enumerate(pages)], "metadata": {"document": {"authors": ["A B"]}}}


def sample():
    p1 = [
        {**blk("doc_title", "A Study of Things"), "level": 1},
        blk("text", "Alice Smith, Bob Jones"),
        {**blk("paragraph_title", "1 Introduction"), "level": 2},
        {"type": "text", "bbox": [0.1, 0.3, 0.9, 0.4], "content": [
            {"type": "text", "content": "We study "}, {"type": "equation_inline", "content": "x_1"},
            {"type": "text", "content": " in depth."}]},
        {"type": "equation", "bbox": [0.1, 0.5, 0.9, 0.55], "content": "E = mc^2 \\tag{1}"},
        {"type": "image", "bbox": [0.1, 0.6, 0.9, 0.8], "content": [
            {"type": "image_body", "bbox": [0.1, 0.6, 0.9, 0.75], "content": ""},
            {"type": "image_caption", "bbox": [0.1, 0.76, 0.9, 0.8], "content": [{"type": "text", "content": "Fig. 1. A figure."}]}]},
        blk("page_number", "1"),
    ]
    p2 = [
        {**blk("paragraph_title", "1.1 Details"), "level": 2},
        blk("text", "More body text here about the details of the method."),
        {**blk("paragraph_title", "References"), "level": 2},
        blk("ref_text", "[1] X. Author, A title, 2020."),
        blk("ref_text", "[2] Y. Author, Another title, 2021."),
    ]
    return mid([p1, p2])


def test_adapter_structure():
    d = mineru_adapter.build(sample(), SIZES, {})
    assert d.metadata.title == "A Study of Things"
    assert [(s.level, s.title) for s in d.sections] == [(1, "首部信息"), (1, "1 Introduction"), (2, "1.1 Details"), (1, "References")]
    assert [p.ord for p in d.passages] == list(range(len(d.passages)))
    kinds = [p.kind for p in d.passages]
    assert kinds.count("reference") == 2 and kinds.count("formula") == 1 and kinds.count("caption") == 1
    body = next(p for p in d.passages if p.text.startswith("We study"))
    assert body.math == [{"src": "x_1", "tex": "x_1"}]
    eq = d.equations[0]
    assert eq.number == "1" and eq.latex == "E = mc^2" and d.passages[eq.passage_ord].kind == "formula"
    fig = d.figures[0]
    assert fig.kind == "figure" and fig.label == "Fig. 1" and d.passages[fig.caption_ord].kind == "caption"
    assert fig.bbox == (60.0, 480.0, 540.0, 600.0)  # 归一化坐标 × 页面尺寸
    assert all(p.section_ord is None or 0 <= p.section_ord < len(d.sections) for p in d.passages)


def test_adapter_accepts_current_mineru_inline_equation_span_name():
    math = []
    text = mineru_adapter._plain([
        {"type": "text", "content": "We use a tuple "},
        {"type": "inline_equation", "content": "a_{t}"},
        {"type": "text", "content": " at time t."},
    ], math)
    assert text == "We use a tuple a_{t} at time t."
    assert math == [{"src": "a_{t}", "tex": "a_{t}"}]


def test_standalone_formula_is_recovered_from_text_block_without_numbering_sequences():
    formula = mineru_adapter._standalone_formula("Cardiac output ¼ Heart rate \x02 Stroke volume")
    assert formula == "Cardiac output = Heart rate × Stroke volume"
    assert mineru_adapter._standalone_formula("(3) Agentic system information") is None
    assert mineru_adapter._standalone_formula("a") is None


def test_numbered_affiliations_do_not_enter_the_body_when_first_org_is_google_research():
    text = "1Google Research, Seattle, WA, USA. 2Massachusetts Institute of Technology, Cambridge, MA, USA. 3Google DeepMind, Mountain View, CA, USA."
    assert mineru_adapter._looks_like_affiliation_text(text)
    d = mineru_adapter.build(mid([[
        {**blk("doc_title", "A Study of Things"), "level": 1},
        blk("text", "Shaokun Zhang, Ming Yin"),
        blk("text", text),
        {**blk("paragraph_title", "Abstract"), "level": 1},
        blk("text", "We study a general problem and present a method for solving it."),
    ]]), [(600.0, 800.0)], {})
    aff = next(p for p in d.passages if p.text.startswith("1Google Research"))
    assert aff.kind == "front" and aff.section_ord == 0


def test_embedded_image_caption_body_is_split_back_into_reading_flow():
    long_body = "Norepinephrine and epinephrine regulate cardiac output. " * 5
    cap, body, cap_box, body_box = mineru_adapter._split_embedded_image_body(
        "Figure 1 " + long_body,
        (40.0, 320.0, 560.0, 460.0),
        (40.0, 60.0, 560.0, 310.0),
    )
    assert cap == "Figure 1"
    assert body and body.startswith("Norepinephrine")
    assert cap_box == (40.0, 320.0, 560.0, 340.0)
    assert body_box == (40.0, 340.0, 560.0, 460.0)


def test_reading_order_is_geometry_based_and_remaps_anchors():
    p_left = mineru_adapter.ParsedPassage(0, 1, "paragraph", "left", (60, 100, 280, 140), 0, "mineru")
    p_right = mineru_adapter.ParsedPassage(1, 1, "caption", "right", (320, 80, 560, 110), 0, "mineru")
    p_tail = mineru_adapter.ParsedPassage(2, 1, "paragraph", "tail", (60, 180, 280, 220), 0, "mineru")
    fig = mineru_adapter.ParsedFigure(1, (320, 60, 560, 70), "figure", "Figure 1", 1)
    eq = mineru_adapter.ParsedEquation(1, (60, 230, 280, 250), None, "x = 1", 2, latex="x = 1")
    passages = [p_left, p_right, p_tail]
    mineru_adapter._reading_order(passages, [fig], [eq], [(600, 800)])
    assert [p.text for p in passages] == ["left", "tail", "right"]
    assert [p.ord for p in passages] == [0, 1, 2]
    assert fig.caption_ord == 2 and eq.passage_ord == 1


def test_sidebar_does_not_break_the_sentence_before_or_after_it():
    passages = [
        mineru_adapter.ParsedPassage(0, 1, "paragraph", "... can", (40, 600, 290, 690), 1, "mineru"),
        mineru_adapter.ParsedPassage(1, 1, "paragraph", "the mechanisms", (315, 110, 540, 132), 2, "mineru"),
        mineru_adapter.ParsedPassage(2, 1, "paragraph", "the factors", (315, 133, 450, 145), 2, "mineru"),
        mineru_adapter.ParsedPassage(3, 1, "paragraph", "average of 5 l/min", (302, 192, 555, 250), 2, "mineru"),
        mineru_adapter.ParsedPassage(4, 2, "paragraph", "figure-following body", (40, 340, 290, 500), 2, "mineru"),
    ]
    sections = [
        mineru_adapter.ParsedSection(0, 1, "首部信息", 1),
        mineru_adapter.ParsedSection(1, 1, "Cardiac output", 1),
        mineru_adapter.ParsedSection(2, 1, "Learning objectives", 1),
    ]
    mineru_adapter._repair_sidebars(passages, sections, [(600, 800)])
    assert [p.kind for p in passages] == ["paragraph", "aside", "aside", "paragraph", "paragraph"]
    assert passages[-2].section_ord == 1 and passages[-1].section_ord == 1


def test_explicit_abstract_stops_before_keywords_cpd_and_unlabelled_intro():
    abstract = "Cardiac output is the volume of blood ejected per ventricle per minute. " * 4
    intro = "The cardiovascular system comprises a dual pumping mechanism and a closed circuit. " * 8
    m = mid([[
        {**blk("doc_title", "Control of cardiac function: an overview"), "level": 1},
        {**blk("paragraph_title", "Abstract"), "level": 2},
        blk("text", abstract, (0.1, 0.2, 0.9, 0.35)),
        blk("text", "Keywords Cardiac output; heart rate; stroke volume", (0.1, 0.36, 0.9, 0.39)),
        blk("text", "Royal College of Anaesthetists CPD matrix: 1A01", (0.1, 0.4, 0.9, 0.43)),
        blk("text", intro, (0.1, 0.45, 0.9, 0.7)),
        {**blk("paragraph_title", "Cardiac output"), "level": 2},
        blk("text", "A useful method to assess the heart as a pump.", (0.1, 0.75, 0.9, 0.8)),
    ]])
    d = mineru_adapter.build(m, [(600.0, 800.0)], {})
    assert [s.title for s in d.sections] == ["首部信息", "Abstract", "正文", "Cardiac output"]
    kw = next(p for p in d.passages if p.text.startswith("Keywords"))
    cpd = next(p for p in d.passages if p.text.startswith("Royal College"))
    intro_p = next(p for p in d.passages if p.text.startswith("The cardiovascular"))
    assert kw.kind == "front" and cpd.kind == "front"
    assert intro_p.kind == "paragraph" and intro_p.section_ord == 2


def test_long_homepage_author_bio_footnote_stays_in_reading_flow():
    bio = "Andrew Chaytor PhD is a Lecturer at the School of Medicine and Health, Durham University, UK. Conflicts of interest: none declared."
    m = mid([[
        {**blk("paragraph_title", "Cardiac output"), "level": 2},
        blk("text", "A useful method to assess the heart as a pump. " * 8, (0.1, 0.2, 0.9, 0.45)),
        blk("page_footnote", bio, (0.1, 0.8, 0.9, 0.9)),
    ]])
    d = mineru_adapter.build(m, SIZES[:1], {})
    bio_passage = next(p for p in d.passages if p.text.startswith("Andrew Chaytor"))
    assert bio_passage.kind == "paragraph"
    assert bio_passage.section_ord == 0


def test_page_footnote_after_homepage_is_kept_as_separate_note():
    m = mid([
        [{**blk("paragraph_title", "1 Introduction"), "level": 2}, blk("text", "The cited result is discussed in the following paragraph. " * 5)],
        [blk("page_footnote", "1 https://github.com/example/project. Additional implementation details are available in the project notes.", (0.1, 0.8, 0.9, 0.9))],
    ])
    d = mineru_adapter.build(m, SIZES[:2], {})
    note = next(p for p in d.passages if p.text.startswith("1 https://github.com/example/project"))
    assert note.kind == "footnote"


def test_adapter_rejects_empty():
    with pytest.raises(PdfError):
        mineru_adapter.build({"pages": []}, SIZES, {})


def test_table_gets_label_and_inner_text():
    t = {"type": "table", "bbox": [0.1, 0.1, 0.9, 0.4], "content": [
        {"type": "table_caption", "bbox": [0.1, 0.05, 0.9, 0.09], "content": [{"type": "text", "content": "Table 2. Results"}]},
        {"type": "table_body", "bbox": [0.1, 0.1, 0.9, 0.4], "content": "<table><tr><td>a</td><td>b</td></tr></table>"}]}
    m = mid([[{**blk("paragraph_title", "1 Intro"), "level": 2}, blk("text", "body " * 30), t]])
    d = mineru_adapter.build(m, SIZES, {})
    f = next(f for f in d.figures if f.kind == "table")
    assert f.label == "Table 2" and f.inner_ord is not None and "a | b" in d.passages[f.inner_ord].text


def test_image_block_with_table_then_figure_is_split_by_separate_captions():
    composite = {
        "type": "image", "bbox": [0.1, 0.1, 0.9, 0.55], "content": [
            {"type": "image_caption", "bbox": [0.35, 0.08, 0.45, 0.095],
             "content": [{"type": "text", "content": "TABLE I"}]},
            {"type": "image_body", "bbox": [0.1, 0.1, 0.9, 0.55],
             "content": "COMPARISON OF METHODS"},
            {"type": "image_caption", "bbox": [0.1, 0.57, 0.9, 0.64],
             "content": [{"type": "text", "content": "Fig. 4. The corresponding comparison."}]},
        ],
    }
    d = mineru_adapter.build(mid([[
        {**blk("doc_title", "A Study of Things"), "level": 1}, composite,
    ]]), SIZES, {})
    assert [(f.kind, f.label) for f in d.figures] == [("table", "TABLE I"), ("figure", "Fig. 4")]
    assert d.figures[0].bbox[3] == d.figures[1].bbox[1]
    captions = [p.text for p in d.passages if p.kind == "caption"]
    assert captions == ["TABLE I COMPARISON OF METHODS", "Fig. 4. The corresponding comparison."]


def test_algorithm_block_is_kept_in_reading_flow():
    """MinerU 的算法块是正文结构，不应沿用图内文字规则被阅读器隐藏。"""
    algorithm = {
        "type": "algorithm",
        "bbox": [0.1, 0.45, 0.9, 0.8],
        "content": [
            {"type": "text", "content": "Algorithm 1 Step-by-Step"},
            {"type": "text", "content": "Require: Query Q"},
            {"type": "text", "content": "1: Return A*"},
        ],
    }
    m = mid([[{**blk("paragraph_title", "Appendix A. Algorithm Details"), "level": 1}, algorithm]])
    d = mineru_adapter.build(m, SIZES, {})
    p = next(p for p in d.passages if p.text.startswith("Algorithm 1"))
    assert p.kind == "paragraph"
    assert "Require: Query Q" in p.text and "1: Return A*" in p.text


def test_code_block_with_algorithm_caption_is_kept_in_reading_flow():
    """MinerU 把伪代码标为 code 时，仍应保留算法题头和硬换行。"""
    algorithm = {
        "type": "code", "bbox": [0.1, 0.2, 0.9, 0.6],
        "content": [
            {"type": "code_caption", "bbox": [0.1, 0.18, 0.9, 0.2],
             "content": [{"type": "text", "content": "Algorithm 1: Planner"}]},
            {"type": "code_body", "bbox": [0.1, 0.2, 0.9, 0.6],
             "content": "Notation: Environment M\n  1: return u*"},
        ],
    }
    d = mineru_adapter.build(mid([[{**blk("paragraph_title", "Appendix"), "level": 1}, algorithm]]), SIZES, {})
    p = next(p for p in d.passages if p.text.startswith("Algorithm 1"))
    assert p.kind == "paragraph" and "\n  1: return u*" in p.text


def test_caption_styled_subscripts_and_superscripts_become_math():
    spans = [
        {"type": "text", "content": "[p"},
        {"type": "text", "content": "2", "styles": ["superscript"]},
        {"type": "text", "content": " "},
        {"type": "text", "content": "k", "styles": ["subscript"]},
        {"type": "text", "content": "]T"},
    ]
    assert "p_{k}^{2}" in mineru_adapter._plain(spans, styled_math=True)


def test_formula_internal_glyphs_are_not_emitted_as_stray_paragraphs():
    """公式框为空时，MinerU 单独吐出的下标字母不能变成公式下方的正文。"""
    m = mid([[{**blk("paragraph_title", "3 Method"), "level": 2},
              blk("text", "The resulting objective is", (0.1, 0.2, 0.9, 0.24)),
              {"type": "equation", "bbox": [0.1, 0.25, 0.9, 0.35], "content": ""},
              blk("text", "j", (0.69, 0.29, 0.70, 0.30)),
              blk("text", "i", (0.83, 0.29, 0.84, 0.30)),
              blk("text", "k", (0.57, 0.29, 0.58, 0.30)),
              blk("text", "where the smoothness term is defined below.", (0.1, 0.37, 0.9, 0.42))]])
    d = mineru_adapter.build(m, SIZES, {})
    assert [p.text for p in d.passages if p.text in {"j", "i", "k"}] == []
    assert len(d.equations) == 1


def test_bottom_text_link_with_superscript_marker_is_a_footnote():
    """页底的上标编号+链接注释应留在正文之后，而不是成为正文段落。"""
    note = {
        "type": "text", "bbox": [0.52, 0.92, 0.80, 0.95],
        "content": [
            {"type": "text", "content": "1", "styles": ["superscript"]},
            {"type": "hyperlink", "url": "https://github.com/example/project",
             "content": [{"type": "text", "content": "https://github.com/example/project"}]},
        ],
    }
    m = mid([[{**blk("paragraph_title", "5 Results"), "level": 2},
              blk("text", "The implementation uses the solver described above.", (0.1, 0.2, 0.9, 0.3)),
              note]])
    d = mineru_adapter.build(m, SIZES, {})
    p = next(p for p in d.passages if "github.com/example" in p.text)
    assert p.kind == "footnote"


def test_fallback_when_unavailable(tmp_path):
    p = tmp_path / "x.pdf"
    p.write_bytes(b"%PDF-1.4")
    assert mineru_client.available() is False   # conftest 默认关闭
    assert parse_best.parse_with_mineru(p) is None


def test_failure_falls_back_to_none(tmp_path, monkeypatch):
    monkeypatch.setattr(mineru_client, "ENABLED", True)
    def boom(_p):
        raise mineru_client.MineruUnavailable("down")
    mineru_client.set_engine(boom)
    monkeypatch.setattr(parse_best, "_probe", lambda p: (SIZES, {}, 5000))
    assert parse_best.parse_with_mineru(Path("x.pdf")) is None


def test_unlabelled_intro_and_abstract_not_front():
    """Nature 系：摘要、引言前都没有标题；引言不能被当成首部信息，子图拆成多块要并回一张图。"""
    long = "word " * 70
    p1 = [
        {**blk("doc_title", "T"), "level": 1},
        blk("text", "Alice Smith1 and Bob Jones2", (0.1, 0.2, 0.9, 0.22)),
        blk("text", long, (0.1, 0.3, 0.9, 0.4)),
        blk("text", long, (0.1, 0.4, 0.9, 0.5)),
        blk("text", "1College of Engineering, Some University, City, Country", (0.1, 0.9, 0.9, 0.95)),
        {"type": "image", "bbox": [0.1, 0.5, 0.4, 0.6], "content": [
            {"type": "image_body", "bbox": [0.1, 0.5, 0.4, 0.6], "content": ""},
            {"type": "image_caption", "bbox": [0.1, 0.6, 0.2, 0.61], "content": [{"type": "text", "content": "b"}]}]},
        {"type": "image", "bbox": [0.5, 0.5, 0.9, 0.7], "content": [
            {"type": "image_body", "bbox": [0.5, 0.5, 0.9, 0.7], "content": ""},
            {"type": "image_caption", "bbox": [0.1, 0.72, 0.9, 0.75], "content": [{"type": "text", "content": "Fig. 1 | Whole figure."}]}]},
    ]
    p2 = [{**blk("paragraph_title", "Results"), "level": 2}, blk("text", long)]
    d = mineru_adapter.build(mid([p1, p2]), SIZES, {})
    assert [s.title for s in d.sections] == ["首部信息", "Abstract", "正文", "Results"]
    kinds = {p.text[:8]: p.kind for p in d.passages}
    assert kinds["1College"] == "front" and kinds["Alice Sm"] == "front"
    assert len([p for p in d.passages if p.kind == "paragraph"]) == 3
    assert len(d.figures) == 1 and d.figures[0].label == "Fig. 1"
    assert d.figures[0].bbox[0] == 60.0  # 子图并入后取并集
    assert d.metadata.abstract and d.metadata.abstract.startswith("word")
