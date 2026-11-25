from paperdesk.llmjson import extract_json, repair_truncated_json


def test_truncated_json_can_keep_completed_glossary_items():
    raw = '{"terms": [{"term": "attention", "plain": "a"}, {"term": "memory", "plain": "b"'
    try:
        extract_json(raw)
    except ValueError:
        pass
    else:
        raise AssertionError("the fixture must be truncated")
    data = repair_truncated_json(raw)
    assert data["terms"][0] == {"term": "attention", "plain": "a"}
    assert data["terms"][1] == {"term": "memory"}  # 交给 glossary._clean 丢掉不完整词条

