from app.static_site import apply_enrichment


def test_apply_enrichment_updates_public_event_fields():
    events = [{"id": "a", "title": "模板标题", "summary": "模板概要", "analysis": "模板研判"}, {"id": "b", "title": "原标题", "summary": "原概要", "analysis": "原研判"}]
    enrichment = {"a": {"title_zh": "学生提出气候诉求", "summary_zh": "学生代表公布具体诉求。", "analysis": "属于青年气候行动资料。"}}
    apply_enrichment(events, enrichment)
    assert events[0]["title"] == "学生提出气候诉求"
    assert events[0]["summary"] == "学生代表公布具体诉求。"
    assert events[0]["analysis"] == "属于青年气候行动资料。"
    assert events[1]["title"] == "原标题"
