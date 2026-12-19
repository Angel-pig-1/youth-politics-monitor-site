from types import SimpleNamespace

from app.media_enrichment import apply_media_generated, apply_media_unavailable


def test_apply_media_generated_replaces_template_content():
    article = SimpleNamespace(title_zh="模板标题", summary_zh="模板概要", analysis_text="模板研判", analyzed_at=None)
    generated = {"title_zh": "学生提出气候诉求", "summary_zh": "学生代表公布具体诉求。", "analysis": "青年行动"}
    apply_media_generated(article, generated)
    assert article.title_zh == generated["title_zh"]
    assert article.summary_zh == generated["summary_zh"]
    assert article.analysis_text == generated["analysis"]
    assert article.analyzed_at is not None


def test_media_unavailable_explains_missing_original_content():
    article = SimpleNamespace(relevance_level=None, analysis_text="背景资料")
    apply_media_unavailable(article)
    assert article.relevance_level == "source_unavailable"
    assert article.analysis_text == "原始页面可提取正文不足，暂未形成有效中文研判。"


def test_media_unavailable_preserves_specific_analysis():
    article = SimpleNamespace(relevance_level=None, analysis_text="背景资料。原文为文化活动信息，未涉及青年政治行动。")
    apply_media_unavailable(article)
    assert article.analysis_text == "背景资料。原文为文化活动信息，未涉及青年政治行动。"
