import gzip
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .config import BASE_DIR
from .countries import COUNTRY_DATA
from .static_site import OUTPUT_DIR, THEME_NAMES, e, page_header, write_page


CALENDAR_START = date(2010, 1, 1)
GKG2_START = date(2015, 2, 19)
STATUS_LABELS = {
    "C": "已有资料",
    "N": "无匹配",
    "U": "上游缺失",
    "E": "采集异常",
    "P": "待采集",
    "L": "历史源待接入",
}
STATUS_CODES = {
    "complete": "C",
    "no_result": "N",
    "source_unavailable": "U",
    "error": "E",
    "rate_limited": "E",
}


def calendar_year(year: int, records: list[dict], today: date | None = None) -> dict:
    today = today or datetime.now(timezone.utc).date()
    start = date(year, 1, 1)
    days = []
    current = start
    while current.year == year and current <= today:
        days.append(current.isoformat())
        current += timedelta(days=1)
    status_priority = {"error": 0, "rate_limited": 0, "source_unavailable": 1, "no_result": 2, "complete": 3}
    ordered = sorted(
        (item for item in records if item["date"].startswith(str(year))),
        key=lambda item: (item.get("span", 0), -status_priority.get(item["status"], 0)),
        reverse=True,
    )
    actual = {(item["country_code"], item["theme"], item["date"]): item for item in ordered}
    countries = []
    summary = Counter()
    for item in COUNTRY_DATA:
        code, name = item[0], item[2]
        if code == "US":
            continue
        themes = {}
        for theme in THEME_NAMES:
            entries = []
            for day in days:
                record = actual.get((code, theme, day))
                if record:
                    status = STATUS_CODES.get(record["status"], "E")
                    count = record["records_returned"]
                elif date.fromisoformat(day) < GKG2_START:
                    status, count = "L", 0
                else:
                    status, count = "P", 0
                entries.append([status, count])
                summary[status] += 1
            themes[theme] = entries
        countries.append({"code": code, "name": name, "themes": themes})
    return {"year": year, "days": days, "countries": countries, "summary": dict(summary)}


def build_calendar(data: dict, today: date | None = None) -> None:
    today = today or datetime.now(timezone.utc).date()
    records = []
    for run in data["coverage_records"]:
        start = run.window_start.date()
        end = run.window_end.date()
        record = {
            "country_code": run.country_code,
            "theme": run.theme,
            "status": run.status,
            "records_returned": run.records_returned,
            "span": max((end - start).days, 0),
        }
        if run.status in {"no_result", "source_unavailable", "error", "rate_limited"} and start <= end:
            current = start
            while current <= end:
                records.append({**record, "date": current.isoformat()})
                current += timedelta(days=1)
        else:
            records.append({**record, "date": start.isoformat()})
    calendar_dir = OUTPUT_DIR / "data" / "calendar"
    calendar_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for year in range(CALENDAR_START.year, today.year + 1):
        result = calendar_year(year, records, today)
        raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
        (calendar_dir / f"{year}.json").write_bytes(raw)
        (calendar_dir / f"{year}.json.gz").write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
        manifest.append({"year": year, "days": len(result["days"]), "summary": result["summary"]})
    (OUTPUT_DIR / "data" / "calendar-manifest.json").write_text(json.dumps({"years": manifest, "statuses": STATUS_LABELS}, ensure_ascii=False), encoding="utf-8")
    year_options = "".join(f"<option>{year}</option>" for year in range(today.year, CALENDAR_START.year - 1, -1))
    country_options = "".join(f'<option value="{item[0]}">{e(item[2])}</option>' for item in COUNTRY_DATA if item[0] != "US")
    theme_options = "".join(f'<option value="{code}">{e(name)}</option>' for code, name in THEME_NAMES.items())
    content = page_header("DAILY COVERAGE / 逐日覆盖", "51 国逐日采集日历", "覆盖2010年至今，按国家、年份和议题检查每一天的资料与采集状态。")
    content += f'''<form class="filter-panel compact" onsubmit="return false"><label><span>年份</span><select id="calendar-year">{year_options}</select></label><label><span>国家</span><select id="calendar-country">{country_options}</select></label><label><span>议题</span><select id="calendar-theme">{theme_options}</select></label></form><div class="bulk-stats calendar-stats"><div><strong id="calendar-present">—</strong><span>已有资料</span></div><div><strong id="calendar-empty">—</strong><span>无匹配</span></div><div><strong id="calendar-missing">—</strong><span>上游缺失</span></div><div><strong id="calendar-pending">—</strong><span>待采集或历史源待接入</span></div></div><div class="table-scroll"><table class="data-table"><thead><tr><th>日期</th><th>状态</th><th>关联资料</th><th>事件入口</th></tr></thead><tbody id="calendar-days"><tr><td colspan="4">正在读取逐日覆盖数据</td></tr></tbody></table></div><script src="assets/calendar.js?v=20261220-fix1" defer></script>'''
    write_page("calendar.html", "逐日采集日历", content)


if __name__ == "__main__":
    print("通过 python -m app.static_site 生成完整网站和逐日日历")
