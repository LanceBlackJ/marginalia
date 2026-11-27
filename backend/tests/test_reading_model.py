from paperdesk.reading_model import canonical_inline_nodes, canonical_passage


def test_only_verified_math_is_promoted_to_a_node():
    nodes = canonical_inline_nodes(
        r"The value is p_{\theta}(x), while \beta is still under review.",
        [
            {"src": r"p_{\theta}(x)", "tex": r"p_{\theta}(x)"},
            {"src": r"\beta", "tex": None},
        ],
    )
    assert [(n["kind"], n["text"]) for n in nodes] == [
        ("text", "The value is "),
        ("math", r"p_{\theta}(x)"),
        ("text", r", while \beta is still under review."),
    ]
    assert nodes[1]["status"] == "verified"


def test_unmatched_normalized_candidate_does_not_guess_a_second_span():
    # 候选 src 用 LaTeX 表示、正文用 Unicode 表示（``p_{\theta}(x)`` ↔ ``pθ(x)``），
    # 是同一个公式在两种表示下的同一条；阅读器应在等价定位后把它渲染出来，
    # 而不是因为“按字面找不到”就整条丢弃。
    passage = canonical_passage("A value pθ(x) is shown.", [{"src": r"p_{\theta}(x)", "tex": r"p_{\theta}(x)"}])
    assert passage["formula_count"] == 1
    assert [n["kind"] for n in passage["nodes"]] == ["text", "math", "text"]

    # 候选与正文确实无关时，不能靠猜映射成一个公式。
    passage2 = canonical_passage("A value zeta is shown.", [{"src": r"x_{\alpha}", "tex": r"x_{\alpha}"}])
    assert passage2["formula_count"] == 0
    assert all(node["kind"] == "text" for node in passage2["nodes"])


def test_empty_passage_still_has_a_text_node():
    assert canonical_passage("")["nodes"] == [{"kind": "text", "text": "", "status": "plain"}]


def test_verified_complete_formula_overrides_unverified_inner_fragment():
    # PDF 文字层把 ``p_{\theta}^{\text{ReAct}}(...)`` 里的 ``\theta`` 单独抽成
    # 碎片。若不处理，碎片会先占位、把完整复核公式截断成碎片。视觉复核过的
    # 完整公式（ai_checked=True）应覆盖同一区域的未复核碎片。
    text = r"actions are generated sequentially as a_i \sim p_{\theta}^{\text{ReAct}}(x, o), with q."
    runs = [
        # 未复核碎片先出现（``extract_tex_runs`` 常把它排在复核公式前）；
        # 视觉复核过的完整公式随后覆盖它。
        {"src": "\\theta", "tex": "\\theta", "ai_checked": False},
        {"src": "a_i \\sim p_{\\theta}^{\\text{ReAct}}(x, o)", "tex": "a_i \\sim p_{\\theta}^{\\text{ReAct}}(x, o)", "ai_checked": True},
    ]
    passage = canonical_passage(text, runs)
    math = [(n["text"], n["tex"]) for n in passage["nodes"] if n["kind"] == "math"]
    # 只应该渲染完整的复核公式，而不是 ``\theta`` 碎片。
    assert len(math) == 1
    assert math[0][0] == r"a_i \sim p_{\theta}^{\text{ReAct}}(x, o)"
    assert math[0][1] == r"a_i \sim p_{\theta}^{\text{ReAct}}(x, o)"


def test_unicode_subscript_digit_is_identified_as_subscript():
    # PDF 文字层把 ``s_0`` 编码成 ``s₀``（Unicode 下标数字）。指纹应把 ``₀`` 归一到
    # ``0`` 才能与候选 ``s_{0}`` 对齐并渲染。
    passage = canonical_passage("the initial state s₀ is chosen.", [{"src": "s 0", "tex": "s_{0}", "ai_checked": True}])
    assert passage["formula_count"] == 1
    math = [n for n in passage["nodes"] if n["kind"] == "math"]
    assert math[0]["text"] == "s₀"
    assert math[0]["tex"] == "s_{0}"

