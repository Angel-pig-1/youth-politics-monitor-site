from app.static_site import apply_enrichment


def test_apply_enrichment_updates_public_event_fields():
    events = [{"id": "a", "title": "模板标题", "summary": "模板概要", "analysis": "模板研判"}, {"id": "b", "title": "原标题", "summary": "原概要", "analysis": "原研判"}]
    enrichment = {"a": {"title_zh": "学生提出气候诉求", "summary_zh": "学生代表公布具体诉求。", "location_zh": "法国巴黎", "analysis": "属于青年气候行动资料。"}}
    apply_enrichment(events, enrichment)
    assert events[0]["title"] == "学生提出气候诉求"
    assert events[0]["summary"] == "学生代表公布具体诉求。"
    assert events[0]["analysis"] == "属于青年气候行动资料。"
    assert events[0]["location"] == "法国巴黎"
    assert events[1]["title"] == "原标题"


def test_collection_and_media_pages_use_actual_counts(monkeypatch):
    from types import SimpleNamespace

    import app.static_site as static_site

    pages = {}
    monkeypatch.setattr(static_site, "write_page", lambda filename, title, content, **kwargs: pages.setdefault(filename, content))
    data = {
        "media": [SimpleNamespace(contexts=[SimpleNamespace(country_code="AL")])],
        "events": [{}, {}],
        "country_counts": {"GB": 3, "US": 9},
        "coverage_rows": [],
        "raw_rows": 0,
        "files_count": 0,
        "files_complete": 0,
        "countries": [],
    }
    static_site.build_collection(data)
    assert "2 / 51" in pages["collection.html"]
    data["media"] = []
    static_site.build_media(data)
    assert "0条新闻均提供中文标题" in pages["media.html"]


def test_full_csv_download_uses_release_asset(monkeypatch):
    import app.static_site as static_site

    pages = {}
    monkeypatch.setattr(static_site, "write_page", lambda filename, title, content, **kwargs: pages.setdefault(filename, content))
    static_site.build_events({"countries": [], "events": []})
    static_site.build_methods({"sources": []})
    for page in (pages["events.html"], pages["methods.html"]):
        assert "releases/download/data-snapshot/event-archive.csv" in page
        assert 'href="data/event-archive.csv"' not in page


def test_public_csv_omits_internal_review_status(tmp_path, monkeypatch):
    import csv

    import app.static_site as static_site

    monkeypatch.setattr(static_site, "OUTPUT_DIR", tmp_path)
    event = {
        "id": "a", "title": "学生行动", "date": "2024-01-01", "country": "AL",
        "country_name": "阿尔巴尼亚", "countries": ["AL"], "issues": ["气候行动"],
        "summary": "学生提出气候诉求。", "analysis": "青年行动", "source": "https://example.org",
        "status": "unreviewed",
    }
    static_site.write_data({"events": [event], "risk": {}, "enrichment": {}})
    with (tmp_path / "data/event-archive.csv").open(encoding="utf-8-sig") as file:
        rows = list(csv.reader(file))
    assert rows[0] == ["event_date", "country_code", "country_name", "title_zh", "summary_zh", "issues", "event_type", "source_url"]
    assert "unreviewed" not in rows[1]
    import gzip, json
    index = json.loads((tmp_path / "data/events-index.json").read_text())
    year_events = json.loads(gzip.decompress((tmp_path / "data/events/2024.json.gz").read_bytes()))
    assert index == {"years": ["2024"]}
    assert year_events[0]["title"] == "学生行动"
    chunks = json.loads((tmp_path / "data/events-chunks.json").read_text())
    chunk_events = json.loads(gzip.decompress((tmp_path / "data/events/chunks/0000.json.gz").read_bytes()))
    assert chunks == {"chunks": ["0000"]}
    assert chunk_events[0]["id"] == "a"


def test_saved_media_enrichment_survives_site_regeneration():
    from types import SimpleNamespace

    from app.static_site import apply_media_enrichment

    article = SimpleNamespace(id="media-a", title_zh="模板标题", summary_zh="模板概要", analysis_text="模板研判")
    generated = {"media-a": {"title_zh": "学生行动", "summary_zh": "学生提出具体诉求。", "analysis": "青年行动"}}
    apply_media_enrichment([article], generated)
    assert article.title_zh == "学生行动"
    assert article.summary_zh == "学生提出具体诉求。"
    assert article.analysis_text == "青年行动"


def test_saved_transmissions_survive_site_regeneration(tmp_path, monkeypatch):
    import json
    from datetime import date
    from types import SimpleNamespace

    import app.static_site as static_site

    monkeypatch.setattr(static_site, "OUTPUT_DIR", tmp_path)
    (tmp_path / "data").mkdir()
    saved = {
        "slug": "france-dk", "source_label": "法国学生行动", "target_label": "丹麦学生行动",
        "target_date": "2026-11-04", "source": {"url": "https://example.org/dk", "title": "丹麦报道"},
    }
    (tmp_path / "data/transmissions.json").write_text(json.dumps([saved]), encoding="utf-8")
    existing = SimpleNamespace(slug="existing", target_date=date(2024, 1, 1))
    transmissions = static_site.merge_saved_transmissions([existing])
    assert [item.slug for item in transmissions] == ["france-dk", "existing"]
    assert transmissions[0].source.url == "https://example.org/dk"
    assert transmissions[1] is existing


def test_saved_movements_accept_database_dates_and_saved_strings(tmp_path, monkeypatch):
    import json
    from datetime import date
    from types import SimpleNamespace

    import app.static_site as static_site

    monkeypatch.setattr(static_site, "OUTPUT_DIR", tmp_path)
    (tmp_path / "data").mkdir()
    saved = {
        "slug": "saved", "name_zh": "学生行动", "name_original": "Student action", "summary": "学生提出诉求。",
        "start_date": "2026-09-17", "end_date": None, "status": "active", "status_as_of": "2026-12-19",
    }
    (tmp_path / "data/movements.json").write_text(json.dumps([saved]), encoding="utf-8")
    existing = SimpleNamespace(slug="existing", start_date=date(2024, 1, 1))
    movements = static_site.merge_saved_movements([existing])
    assert [item.slug for item in movements] == ["saved", "existing"]
    assert movements[1] is existing
    static_site.write_data({"events": [], "risk": {}, "enrichment": {}, "movements": movements[:1]})
    written = json.loads((tmp_path / "data/movements.json").read_text())
    assert written[0]["id"] == "saved"
    assert written[0]["start_date"] == "2026-09-17"
    assert written[0]["status_as_of"] == "2026-12-19"


def test_saved_organizations_survive_site_regeneration(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    import app.static_site as static_site

    monkeypatch.setattr(static_site, "OUTPUT_DIR", tmp_path)
    (tmp_path / "data").mkdir()
    saved = {"slug": "saved", "name": "Saved organization", "source": {"url": "https://example.org"}}
    (tmp_path / "data/organizations.json").write_text(json.dumps([saved]), encoding="utf-8")
    existing = SimpleNamespace(slug="existing", name="Existing organization")
    organizations = static_site.merge_saved_organizations([existing])
    assert [item.slug for item in organizations] == ["existing", "saved"]
    assert organizations[1].source.url == "https://example.org"
