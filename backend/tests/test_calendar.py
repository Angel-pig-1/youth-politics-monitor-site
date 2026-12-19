from datetime import date

from app.coverage_calendar import GKG2_START, calendar_year


def test_calendar_marks_history_pending_and_actual_days():
    historical = calendar_year(2010, [], date(2024, 1, 2))
    assert historical["days"][-1] == "2010-12-31"
    assert historical["summary"]["L"] == 51 * 5 * 365
    current = calendar_year(2024, [{
        "country_code": "AL", "theme": "climate", "date": "2024-01-01", "status": "complete", "records_returned": 3,
    }], date(2024, 1, 2))
    albania = next(item for item in current["countries"] if item["code"] == "AL")
    assert albania["themes"]["climate"][0] == ["C", 3]
    assert albania["themes"]["climate"][1] == ["P", 0]
    assert current["summary"]["C"] == 1
    assert GKG2_START.isoformat() == "2015-02-19"


def test_calendar_single_day_record_overrides_broad_empty_window():
    records = [
        {"country_code": "AL", "theme": "climate", "date": "2024-01-01", "status": "no_result", "records_returned": 0, "span": 364},
        {"country_code": "AL", "theme": "climate", "date": "2024-01-02", "status": "no_result", "records_returned": 0, "span": 364},
        {"country_code": "AL", "theme": "climate", "date": "2024-01-02", "status": "complete", "records_returned": 4, "span": 0},
    ]
    result = calendar_year(2024, records, date(2024, 1, 2))
    albania = next(item for item in result["countries"] if item["code"] == "AL")
    assert albania["themes"]["climate"] == [["N", 0], ["C", 4]]


def test_build_calendar_expands_empty_window_to_each_day(tmp_path, monkeypatch):
    import gzip
    import json
    from datetime import datetime, timezone
    from types import SimpleNamespace

    import app.coverage_calendar as calendar

    monkeypatch.setattr(calendar, "OUTPUT_DIR", tmp_path)
    run = SimpleNamespace(
        country_code="AL", theme="climate", status="no_result", records_returned=0,
        window_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        window_end=datetime(2024, 1, 3, 23, 59, 59, tzinfo=timezone.utc),
    )
    calendar.build_calendar({"coverage_records": [run]}, date(2024, 1, 3))
    data = json.loads(gzip.decompress((tmp_path / "data/calendar/2024.json.gz").read_bytes()))
    albania = next(item for item in data["countries"] if item["code"] == "AL")
    assert albania["themes"]["climate"] == [["N", 0], ["N", 0], ["N", 0]]


def test_calendar_distinguishes_no_result_and_source_unavailable():
    records = [
        {"country_code": "AL", "theme": "climate", "date": "2024-01-01", "status": "no_result", "records_returned": 0},
        {"country_code": "AL", "theme": "climate", "date": "2024-01-02", "status": "source_unavailable", "records_returned": 0},
    ]
    result = calendar_year(2024, records, date(2024, 1, 2))
    albania = next(item for item in result["countries"] if item["code"] == "AL")
    assert albania["themes"]["climate"] == [["N", 0], ["U", 0]]
    assert result["summary"]["N"] == 1
    assert result["summary"]["U"] == 1
