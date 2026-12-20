import asyncio
import csv
import gzip
import html
import json
import shutil
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .config import BASE_DIR
from .database import SessionLocal
from .models import ArticleContent, BulkCandidate, BulkCandidateCountry, BulkFile, CollectionRun, Country, CountryStatistic, EventCandidate, MediaArticle, MediaArticleContext, Movement, Organization, Source, Transmission
from .risk_focus import get_risk_focus


OUTPUT_DIR = BASE_DIR.parent / "docs"
EVENT_ARCHIVE_URL = "https://github.com/Angel-pig-1/youth-politics-monitor-site/releases/download/data-snapshot/event-archive.csv"
THEME_NAMES = {
    "climate": "气候行动",
    "cost_of_living": "劳工与生活成本",
    "campus_gaza": "校园与国际冲突",
    "antiracism": "反种族主义",
    "right_wing_youth": "右翼青年",
}
DISPLAY_THEME_NAMES = {
    **THEME_NAMES,
    "public_accountability": "公共治理与问责",
    "campus_governance": "校园治理与学术自由",
}
NAVIGATION = [
    ("index.html", "首页"), ("focus.html", "重点资料库"), ("events.html", "动态事件"),
    ("countries.html", "欧洲国家"), ("organizations.html", "组织网络"),
    ("network.html", "传导分析"), ("calendar.html", "逐日日历"),
]


def e(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def iso_date(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def write_page(filename: str, title: str, content: str, prefix: str = "") -> None:
    path = OUTPUT_DIR / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    navigation = "".join(f'<a href="{prefix}{href}">{label}</a>' for href, label in NAVIGATION)
    document = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="美欧青年政治行动、组织网络、议题传播与政策回应数据平台"><title>{e(title)} · 美欧青年政治动态监测</title><link rel="stylesheet" href="{prefix}assets/site.css?v=20261220-cia"></head><body><header class="site-header"><div class="official-bar"><div><span>北京外国语大学欧盟与区域发展研究中心</span><span>公开资料 · 持续监测</span></div><nav aria-label="辅助导航"><a href="{prefix}collection.html">采集状态</a><a href="{prefix}methods.html">数据说明</a></nav></div><div class="header-inner"><a href="{prefix}index.html" class="brand"><span class="brand-mark"><img src="{prefix}assets/center-mark-line.png" alt="" width="48" height="48"></span><span><strong>美欧青年政治动态监测</strong><small>YOUTH POLITICS MONITOR</small></span></a><nav aria-label="主导航">{navigation}</nav><form class="header-search" action="{prefix}events.html" method="get"><input type="search" name="q" aria-label="检索事件" placeholder="检索事件"><button type="submit" aria-label="提交检索">检索</button></form></div></header><main class="site-main">{content}</main><footer class="site-footer"><div><strong>美欧青年政治动态监测</strong><span>YOUTH POLITICS MONITOR</span></div><p>北京外国语大学欧盟与区域发展研究中心</p></footer><script src="{prefix}assets/site.js?v=20261220-fix1" defer></script></body></html>'''
    path.write_text(document, encoding="utf-8")


def page_header(eyebrow: str, title: str, description: str) -> str:
    return f'<section class="page-heading"><div class="eyebrow">{e(eyebrow)}</div><h1>{e(title)}</h1><p>{e(description)}</p></section>'


def stat_strip(items: list[tuple], class_name: str = "") -> str:
    return f'<section class="stat-strip {class_name}">' + "".join(f'<a href="{e(href)}"><strong>{e(f"{value:,}" if isinstance(value, int) else value)}</strong><span>{e(label)}</span></a>' for value, label, href in items) + '</section>'


def risk_card(item: dict, prefix: str = "") -> str:
    year = "&year=2024" if item["category"] == "已发生风险分析" else ""
    issues = "".join(f"<span>{e(issue)}</span>" for issue in item["issues"])
    return f'''<a class="risk-card" href="{prefix}events.html?country={item['country_code']}{year}"><div class="risk-card-top"><span>{e(item['category'])}</span><strong>{item['country_code']}</strong></div><h3>{e(item['country_name'])}</h3><div class="risk-numbers"><div><strong>{item['latest_count']:,}</strong><span>2024年关联行动</span></div><div><strong>{item['total_count']:,}</strong><span>累计关联行动</span></div></div><div class="tag-list">{issues}</div><p>{e(item['analysis'])}</p><strong class="risk-entry">进入国家事件档案 →</strong></a>'''


def bar_rows(counter: Counter, limit: int = 8) -> str:
    maximum = max(counter.values(), default=1)
    return "".join(f'<div><div><span>{e(label)}</span><strong>{value:,}</strong></div><div class="bar-track"><span style="width:{value / maximum * 100:.1f}%"></span></div></div>' for label, value in counter.most_common(limit))


def apply_enrichment(events: list[dict], enrichment: dict) -> None:
    for event in events:
        generated = enrichment.get(event["id"])
        if generated:
            event.update({
                "title": generated["title_zh"],
                "summary": generated["summary_zh"],
                "analysis": generated["analysis"],
                "location": generated.get("location_zh"),
                "enriched": True,
            })


def apply_media_enrichment(media: list, enrichment: dict) -> None:
    for article in media:
        generated = enrichment.get(article.id)
        if generated:
            article.title_zh = generated["title_zh"]
            article.summary_zh = generated["summary_zh"]
            article.analysis_text = generated["analysis"]


def merge_saved_movements(movements: list) -> list:
    movements_path = OUTPUT_DIR / "data" / "movements.json"
    if not movements_path.exists():
        return movements
    saved_movements = json.loads(movements_path.read_text(encoding="utf-8"))
    by_slug = {item.slug: item for item in movements}
    for saved in saved_movements:
        by_slug.setdefault(saved["slug"], SimpleNamespace(**saved))
    return sorted(by_slug.values(), key=lambda item: str(item.start_date or ""), reverse=True)


def merge_saved_organizations(organizations: list) -> list:
    organizations_path = OUTPUT_DIR / "data" / "organizations.json"
    if not organizations_path.exists():
        return organizations
    saved_organizations = json.loads(organizations_path.read_text(encoding="utf-8"))
    by_slug = {item.slug: item for item in organizations}
    for saved in saved_organizations:
        saved = {**saved, "source": SimpleNamespace(**saved["source"])}
        by_slug.setdefault(saved["slug"], SimpleNamespace(**saved))
    return sorted(by_slug.values(), key=lambda item: item.name)


def merge_saved_transmissions(transmissions: list) -> list:
    transmissions_path = OUTPUT_DIR / "data" / "transmissions.json"
    if not transmissions_path.exists():
        return transmissions
    saved_transmissions = json.loads(transmissions_path.read_text(encoding="utf-8"))
    by_slug = {item.slug: item for item in transmissions}
    for saved in saved_transmissions:
        saved = {**saved, "source": SimpleNamespace(**saved["source"])}
        by_slug.setdefault(saved["slug"], SimpleNamespace(**saved))
    return sorted(by_slug.values(), key=lambda item: str(item.target_date or ""), reverse=True)


async def load_data() -> dict:
    async with SessionLocal() as session:
        event_rows = (await session.execute(
            select(EventCandidate, BulkCandidate.review_status)
            .join(BulkCandidate, BulkCandidate.id == EventCandidate.bulk_candidate_id)
            .options(selectinload(EventCandidate.bulk_candidate).selectinload(BulkCandidate.country_links))
            .order_by(EventCandidate.event_date.desc(), EventCandidate.id)
        )).unique().all()
        events = [{
            "id": event.id,
            "title": event.title_zh,
            "date": event.event_date.isoformat(),
            "country": event.country_code,
            "country_name": event.country_name,
            "countries": list(dict.fromkeys(link.country_code for link in bulk.country_links)),
            "issues": event.issues,
            "summary": event.summary_zh,
            "analysis": bulk.analysis_text or f"相关性{event.relevance_level}。{event.location_note}{event.youth_evidence}",
            "source": event.source_url,
            "status": review_status,
        } for event, review_status in event_rows for bulk in [event.bulk_candidate]]
        countries = (await session.scalars(select(Country).order_by(Country.in_eu.desc(), Country.name_en))).all()
        statistic_rows = (await session.scalars(
            select(CountryStatistic).where(CountryStatistic.is_current.is_(True)).options(selectinload(CountryStatistic.source)).order_by(CountryStatistic.indicator_code, CountryStatistic.year)
        )).all()
        media = (await session.scalars(select(MediaArticle).options(selectinload(MediaArticle.contexts)).order_by(MediaArticle.seen_at.desc()))).all()
        media_enrichment_path = OUTPUT_DIR / "data" / "media-enrichment.json"
        if media_enrichment_path.exists():
            media_enrichment = json.loads(media_enrichment_path.read_text(encoding="utf-8"))
            apply_media_enrichment(media, media_enrichment)
        organizations = (await session.scalars(select(Organization).options(selectinload(Organization.source)).order_by(Organization.name))).all()
        organizations = merge_saved_organizations(organizations)
        movements = list((await session.scalars(select(Movement).order_by(Movement.start_date.desc()))).all())
        movements = merge_saved_movements(movements)
        transmissions = (await session.scalars(select(Transmission).options(selectinload(Transmission.source)).order_by(Transmission.target_date.desc()))).all()
        transmissions = merge_saved_transmissions(transmissions)
        sources = (await session.scalars(select(Source).order_by(Source.published_at.desc().nullslast()))).all()
        files_count = await session.scalar(select(func.count(BulkFile.id))) or 0
        files_complete = await session.scalar(select(func.count(BulkFile.id)).where(BulkFile.status == "complete")) or 0
        files_unavailable = await session.scalar(select(func.count(BulkFile.id)).where(BulkFile.status == "unavailable")) or 0
        raw_rows = await session.scalar(select(func.sum(BulkFile.total_rows))) or 0
        coverage_records = (await session.scalars(select(CollectionRun))).all()
        coverage_rows = [(run.theme, run.status, run.records_returned) for run in coverage_records]
        country_counts = Counter(code for event in events for code in event["countries"])
        enrichment_rows = (await session.execute(
            select(EventCandidate.id, ArticleContent.generated_json)
            .join(BulkCandidate, BulkCandidate.id == EventCandidate.bulk_candidate_id)
            .join(ArticleContent, ArticleContent.candidate_id == BulkCandidate.id)
            .where(ArticleContent.generated_json.is_not(None))
        )).all()
        enrichment = {event_id: generated for event_id, generated in enrichment_rows if generated}
        enrichment_path = OUTPUT_DIR / "data" / "enrichment.json"
        if enrichment_path.exists():
            saved_enrichment = json.loads(enrichment_path.read_text(encoding="utf-8"))
            enrichment = {**saved_enrichment, **enrichment}
        apply_enrichment(events, enrichment)
        risk = await get_risk_focus(session)
        return {
            "events": events, "countries": countries, "statistics": statistic_rows, "media": media,
            "organizations": organizations, "movements": movements, "transmissions": transmissions,
            "sources": sources, "files_count": files_count, "files_complete": files_complete,
            "files_unavailable": files_unavailable, "raw_rows": raw_rows,
            "coverage_rows": coverage_rows, "coverage_records": coverage_records, "country_counts": country_counts, "risk": risk,
            "enrichment": enrichment,
        }


async def load_media_data() -> dict:
    async with SessionLocal() as session:
        countries = (await session.scalars(select(Country).order_by(Country.in_eu.desc(), Country.name_en))).all()
        media = (await session.scalars(select(MediaArticle).options(selectinload(MediaArticle.contexts)).order_by(MediaArticle.seen_at.desc()))).all()
        media_enrichment_path = OUTPUT_DIR / "data" / "media-enrichment.json"
        if media_enrichment_path.exists():
            media_enrichment = json.loads(media_enrichment_path.read_text(encoding="utf-8"))
            apply_media_enrichment(media, media_enrichment)
        return {"countries": countries, "media": media}


async def load_network_data() -> dict:
    async with SessionLocal() as session:
        transmissions = (await session.scalars(select(Transmission).options(selectinload(Transmission.source)).order_by(Transmission.target_date.desc()))).all()
        return {"transmissions": merge_saved_transmissions(transmissions)}


def write_fast_event_shards(events: list[dict], chunks: list[str]) -> None:
    data_dir = OUTPUT_DIR / "data"
    target_dir = data_dir / "events" / "by-country"
    if target_dir.exists():
        shutil.rmtree(target_dir)
    manifest = {
        "latest": "data/events/chunks/0000" if chunks else "data/events",
        "chunks": [f"data/events/chunks/{name}" for name in chunks],
        "countries": {},
        "years": {},
    }
    grouped = {}
    for event in events:
        year = event["date"][:4]
        manifest["years"][year] = f"data/events/{year}"
        for code in event["countries"]:
            grouped.setdefault((code, "all"), []).append(event)
            grouped.setdefault((code, year), []).append(event)
    for (code, year), records in grouped.items():
        path = target_dir / code / f"{year}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode()
        path.write_bytes(raw)
        path.with_suffix(".json.gz").write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
        public_path = f"data/events/by-country/{code}/{year}"
        country = manifest["countries"].setdefault(code, {"all": f"data/events/by-country/{code}/all", "years": {}})
        if year != "all":
            country["years"][year] = public_path
    (data_dir / "events-fast.json").write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def write_data(data: dict) -> None:
    data_dir = OUTPUT_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "events.json").write_text(json.dumps(data["events"], ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (data_dir / "events.json.gz").write_bytes(gzip.compress((data_dir / "events.json").read_bytes(), compresslevel=9, mtime=0))
    events_dir = data_dir / "events"
    events_dir.mkdir(exist_ok=True)
    years = sorted({event["date"][:4] for event in data["events"]}, reverse=True)
    for year in years:
        year_events = [event for event in data["events"] if event["date"].startswith(year)]
        raw = json.dumps(year_events, ensure_ascii=False, separators=(",", ":")).encode()
        (events_dir / f"{year}.json").write_bytes(raw)
        (events_dir / f"{year}.json.gz").write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    (data_dir / "events-index.json").write_text(json.dumps({"years": years}, separators=(",", ":")), encoding="utf-8")
    chunks_dir = events_dir / "chunks"
    chunks_dir.mkdir(exist_ok=True)
    chunks = []
    for offset in range(0, len(data["events"]), 1000):
        name = f"{offset // 1000:04d}"
        raw = json.dumps(data["events"][offset:offset + 1000], ensure_ascii=False, separators=(",", ":")).encode()
        (chunks_dir / f"{name}.json").write_bytes(raw)
        (chunks_dir / f"{name}.json.gz").write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
        chunks.append(name)
    (data_dir / "events-chunks.json").write_text(json.dumps({"chunks": chunks}, separators=(",", ":")), encoding="utf-8")
    write_fast_event_shards(data["events"], chunks)
    (data_dir / "focus.json").write_text(json.dumps(data["risk"], ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if "movements" in data:
        movement_records = [{
            "id": getattr(item, "id", item.slug), "slug": item.slug, "name_zh": item.name_zh, "name_original": item.name_original,
            "summary": item.summary, "start_date": iso_date(item.start_date),
            "end_date": iso_date(item.end_date), "status": item.status,
            "status_as_of": iso_date(item.status_as_of),
        } for item in data["movements"]]
        (data_dir / "movements.json").write_text(json.dumps(movement_records, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if data["enrichment"]:
        (data_dir / "enrichment.json").write_text(json.dumps(data["enrichment"], ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    with (data_dir / "event-archive.csv").open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["event_date", "country_code", "country_name", "title_zh", "summary_zh", "issues", "event_type", "source_url"])
        for event in data["events"]:
            writer.writerow([event["date"], event["country"], event["country_name"], event["title"], event["summary"], "|".join(event["issues"]), "公开资料", event["source"]])


def build_home(data: dict) -> None:
    events = data["events"]
    years = Counter(event["date"][:4] for event in events)
    issue_counts = Counter(issue for event in events for issue in event["issues"])
    movements = "".join(f'<article><div><span>{e(movement.start_date)}</span></div><h3>{e(movement.name_zh)}</h3><small>{e(movement.name_original)}</small><p>{e(movement.summary)}</p></article>' for movement in data["movements"][:6])
    content = f'''<section class="hero"><figure class="hero-media"><img src="assets/europe-youth-climate-venice.jpg" alt="意大利威尼斯青年参加全球气候行动" width="1800" height="900" fetchpriority="high"><figcaption>意大利威尼斯 · 全球气候行动</figcaption></figure><div class="hero-copy"><div class="eyebrow">北京外国语大学欧盟与区域发展研究中心</div><h1>美欧青年政治动态监测</h1><p>持续跟踪美欧青年政治行动、组织网络、议题传播与政策回应</p><div class="hero-actions"><a class="button button-primary" href="events.html">查看动态事件</a><a class="text-link" href="focus.html">进入重点资料库 →</a></div></div></section><section class="hero-index"><div class="index-label">监测范围</div><dl><div><dt>核心年龄</dt><dd>15—29 岁</dd></div><div><dt>采集时段</dt><dd>2010年至今</dd></div><div><dt>观察单元</dt><dd>事件 · 组织 · 关系</dd></div><div><dt>公开事件</dt><dd>{len(events):,} 条</dd></div></dl></section><section class="mission-section"><div class="mission-title"><span>RESEARCH MISSION</span><h2>看见青年行动<br>理解传导路径</h2></div><div class="mission-copy"><p>汇集美欧青年政治行动、组织网络和政策回应，以逐国档案与逐日记录支撑态势研判。</p><a class="button button-gold" href="methods.html">了解研究方法</a></div></section>{stat_strip([(len(events), '事件记录', 'events.html'), (len(data['organizations']), '组织与行动者', 'organizations.html'), (len(data['movements']), '运动与动员波次', 'index.html#movements'), (len(data['transmissions']), '传导与联动关系', 'network.html'), (51, '欧洲国家档案', 'countries.html')], 'home-stats')}<section class="dashboard-grid"><div class="panel"><div class="section-heading"><div><span>01 / CHRONOLOGY</span><h2>事件变化</h2></div></div><div class="bar-list">{bar_rows(years, 5)}</div></div><div class="panel"><div class="section-heading"><div><span>02 / ISSUES</span><h2>主要议题</h2></div></div><div class="bar-list">{bar_rows(issue_counts, 5)}</div></div></section><section class="feature-split"><div class="feature-visual"><img src="assets/center-mark-line.png" alt="北京外国语大学欧盟与区域发展研究中心线稿标志" width="160" height="160"><strong>{data['risk']['total']}</strong><span>重点国家持续跟踪</span></div><div class="feature-copy"><span>PRIORITY ARCHIVE</span><h2>重点国家风险研判</h2><p>按已发生风险与潜在风险分类，集中展示判断依据、就业压力和国家事件。</p><a class="button button-gold" href="focus.html">进入重点资料库</a></div></section><section id="movements" class="panel movements-panel"><div class="section-heading"><div><span>03 / MOVEMENTS</span><h2>重点运动</h2></div><a href="events.html">查看动态事件 →</a></div><div class="movement-list">{movements}</div></section>'''
    write_page("index.html", "首页", content)


def build_focus(data: dict) -> None:
    risk = data["risk"]
    observed = "".join(risk_card(item) for item in risk["observed"])
    potential = "".join(risk_card(item) for item in risk["potential"])
    content = page_header("PRIORITY ARCHIVE / 重点资料库", "重点国家风险研判", "围绕青年政治行动、社会压力和跨国传导，集中跟踪重点国家。")
    content += f'<section class="risk-overview"><div><strong>{len(risk["observed"])}</strong><span>已发生风险国家</span></div><div><strong>{len(risk["potential"])}</strong><span>潜在风险国家</span></div><p>{e(risk["method"])}</p></section><section class="risk-section"><div class="risk-section-heading"><h2>已发生风险分析</h2><p>2024年公开行动记录较多，重点分析行动规模、议题叠加与跨国联动。</p></div><div class="risk-grid">{observed}</div></section><section class="risk-section"><div class="risk-section-heading"><h2>潜在风险评估</h2><p>结合青年就业压力、既往行动与敏感议题，识别需要持续跟踪的国家。</p></div><div class="risk-grid">{potential}</div></section>'
    write_page("focus.html", "重点资料库", content)


def build_events(data: dict) -> None:
    countries = sorted(((country.code, country.name_zh) for country in data["countries"]), key=lambda item: item[1])
    country_options = "".join(f'<option value="{code}">{e(name)}</option>' for code, name in countries)
    issue_options = "".join(f'<option value="{e(issue)}">{e(issue)}</option>' for issue in THEME_NAMES.values())
    years = sorted({event["date"][:4] for event in data["events"]}, reverse=True)
    year_options = "".join(f"<option>{year}</option>" for year in years)
    content = page_header("EVENT ARCHIVE / 事件档案", "美欧青年政治事件库", "汇集公开资料中的青年政治行动，按中文关键词、国家、议题和年份直接检索。")
    content += f'''<form id="event-filters" class="filter-panel event-archive-filter"><label class="search-field"><span>关键词</span><input name="q" placeholder="输入中文标题或来源"></label><label><span>国家</span><select name="country"><option value="">全部国家</option>{country_options}</select></label><label><span>议题</span><select name="issue"><option value="">全部议题</option>{issue_options}</select></label><label><span>年份</span><select name="year"><option value="">全部年份</option>{year_options}</select></label><label><span>具体日期</span><input type="date" name="date"></label><div class="filter-actions"><button class="button button-primary" type="submit">检索事件</button><a class="text-link" href="events.html">重置</a></div></form><div class="result-toolbar"><p>事件记录 <strong id="event-total">读取中</strong> 条<span id="event-page"></span></p><a id="event-export" href="{EVENT_ARCHIVE_URL}" class="download-link" download>导出 CSV ↓</a></div><div id="event-list" class="candidate-event-list"><div class="loading-state"><span class="loading-line"></span><p>正在读取事件数据库</p></div></div><nav id="event-pagination" class="pagination" aria-label="分页"></nav><script src="assets/events.js?v=20261220-fix2" defer></script>'''
    write_page("events.html", "事件数据库", content)


def build_countries(data: dict) -> None:
    stats_by_country = {}
    for statistic in data["statistics"]:
        stats_by_country.setdefault(statistic.country_code, []).append(statistic)
    rows = []
    for country in data["countries"]:
        if country.code == "US":
            continue
        stats = stats_by_country.get(country.code, [])
        unemployment = [item for item in stats if item.indicator_code == "SL.UEM.1524.ZS"]
        latest = unemployment[-1] if unemployment else None
        count = data["country_counts"].get(country.code, 0)
        rows.append(f'<tr data-search="{e(country.name_zh)} {e(country.name_en)} {country.code}"><td><a class="country-name" href="countries/{country.code}.html"><span class="country-code">{country.code}</span><strong>{e(country.name_zh)}</strong></a><small>{e(country.name_en)}</small></td><td>{e(country.subregion)}<small>{e(country.capital)}</small></td><td>{f"{latest.value:.1f}%" if latest else "暂无"}<small>{latest.year if latest else ""}</small></td><td><a class="coverage-pill" href="events.html?country={country.code}">{count:,} 条关联事件</a><small>{len({item.year for item in stats})} 个年度指标</small></td></tr>')
        indicator_cards = "".join(f'<article class="policy-card"><span>{e(item.indicator_code)} · {item.year}</span><h3>{e(item.indicator_name)}</h3><p>{item.value:,} {e(item.unit)} · {e(item.age_range or "来源原始年龄口径")}</p><a class="text-link" href="{e(item.source.url)}" target="_blank" rel="noreferrer">查看来源 →</a></article>' for item in stats)
        detail = page_header(f"{country.code} / COUNTRY FILE", f"{country.name_zh}青年政治档案", f"{country.name_en} · {country.capital} · {country.subregion}")
        detail += stat_strip([(count, "关联事件", f"../events.html?country={country.code}"), (len(stats), "年度指标记录", f"../countries/{country.code}.html#indicators"), (len({item.year for item in stats}), "指标年份", f"../countries/{country.code}.html#indicators")], 'country-stat-strip')
        detail += f'<section id="indicators" class="country-context"><div class="section-heading"><div><span>SOCIAL CONTEXT</span><h2>青年与社会经济背景</h2></div></div><div class="source-grid">{indicator_cards or "<p>暂无指标记录。</p>"}</div></section>'
        write_page(f"countries/{country.code}.html", f"{country.name_zh}国家档案", detail, "../")
    content = page_header("EUROPEAN COUNTRY FILES / 欧洲逐国档案", "欧洲 51 国，逐国建立研究档案", "覆盖欧盟与非欧盟国家、跨洲国家、微型国家及科索沃。")
    content += f'<form class="filter-panel compact" onsubmit="return false"><label class="search-field"><span>国家检索</span><input id="country-search" placeholder="中文、英文名称或国家代码"></label></form><div class="result-toolbar"><p>国家档案 <strong>51</strong> 个</p></div><div class="table-scroll country-table"><table class="data-table"><thead><tr><th>国家</th><th>地区 / 首都</th><th>青年失业率</th><th>研究覆盖</th></tr></thead><tbody id="country-list">{"".join(rows)}</tbody></table></div><script src="assets/countries.js?v=20261220-fix1" defer></script>'
    write_page("countries.html", "欧洲逐国档案", content)


def build_collection(data: dict) -> None:
    matched_countries = {code for code, count in data["country_counts"].items() if count > 0}
    matched_countries.update(context.country_code for article in data["media"] for context in article.contexts)
    matched_countries.discard("US")
    theme_html = []
    for theme, label in THEME_NAMES.items():
        rows = [row for row in data["coverage_rows"] if row[0] == theme]
        links = sum(row[2] for row in rows)
        empty = sum(row[1] == "no_result" for row in rows)
        missing = sum(row[1] == "source_unavailable" for row in rows)
        missing_text = f" · {missing:,} 项上游缺失" if missing else ""
        theme_html.append(f'<a href="events.html?issue={e(label)}"><strong>{label}</strong><span>{links:,} 条资料关联</span><div>{len(rows):,} 项任务 · {empty:,} 项无匹配{missing_text}</div></a>')
    content = page_header("COLLECTION STATUS / 运行状态", "采集运行情况", "覆盖欧洲51国，集中展示数据规模、原始文件和采集进度。")
    content += stat_strip([(len(data["media"]), "DOC 新闻文章", "media.html"), (len(data["events"]) + len(data["media"]), "公开资料总数", "events.html"), (f"{len(matched_countries)} / 51", "有匹配资料的欧洲国家", "countries.html"), (f"{len(data['coverage_rows']):,}", "已完成国别议题任务", "collection.html")], "collection-stats")
    content += f'<section class="theme-coverage-grid">{"".join(theme_html)}</section><section class="bulk-section"><div class="section-heading"><div><span>GDELT GKG BULK</span><h2>官方批量文件与结构化资料</h2></div></div><div class="bulk-stats"><div><strong>{data["raw_rows"]:,}</strong><span>已解析原始行</span></div><div><strong>{len(data["events"]):,}</strong><span>GKG事件记录</span></div><div><strong>{data["files_complete"]:,} / {data["files_count"]:,}</strong><span>完成/登记批量文件</span></div></div><a class="button button-primary" href="events.html">检索全部事件</a> <a class="text-link" href="calendar.html">查看逐日采集日历 →</a> <a class="text-link" href="media.html">查看DOC新闻 →</a></section>'
    write_page("collection.html", "采集运行", content)


def build_media(data: dict) -> None:
    articles = []
    country_names = {country.code: country.name_zh for country in data["countries"]}
    for article in data["media"]:
        contexts = "".join(f"<span>{e(context.country_code)} · {e(DISPLAY_THEME_NAMES.get(context.theme, context.theme))}</span>" for context in article.contexts)
        country_terms = " ".join(f"{context.country_code} {country_names.get(context.country_code, '')}" for context in article.contexts)
        articles.append(f'<article data-search="{e(article.title_zh)} {e(article.title)} {e(article.domain)} {e(country_terms)}"><div class="article-meta"><span>{article.seen_at:%Y.%m.%d}</span><span>{e(article.domain)}</span></div><a href="{e(article.url)}" target="_blank" rel="noreferrer" class="article-title">{e(article.title_zh)}</a><div class="article-contexts">{contexts}</div><p class="chinese-summary">{e(article.summary_zh)}</p><p class="analysis-text"><strong>自动研判：</strong>{e(article.analysis_text)}</p></article>')
    content = page_header("DOC MEDIA / 新闻资料", "DOC 新闻资料库", f"{len(data['media'])}条新闻均提供中文标题、中文概要、自动研判和原文入口。")
    content += f'<form class="filter-panel compact" onsubmit="return false"><label class="search-field"><span>新闻检索</span><input id="media-search" placeholder="输入中文标题或媒体域名"></label></form><div class="result-toolbar"><p>新闻资料 <strong>{len(articles)}</strong> 条</p></div><div id="media-list" class="article-list">{"".join(articles)}</div><script src="assets/media.js?v=20261219-1" defer></script>'
    write_page("media.html", "DOC 新闻资料库", content)


def build_organizations(data: dict) -> None:
    cards = "".join(f'<article class="organization-card"><div class="org-top"><span>{e(item.country_code)}</span><span>{e(item.founded_year or "年份未收录")}</span></div><h2>{e(item.name_zh)}</h2><h3>{e(item.name)}</h3><p>{e(item.description)}</p><div class="org-bottom"><span>{e(item.ideology or "")}</span><a href="{e(item.source.url)}" target="_blank" rel="noreferrer">查看来源 →</a></div></article>' for item in data["organizations"])
    write_page("organizations.html", "组织网络", page_header("ORGANIZATIONS / 组织网络", "青年组织与行动者", "汇集青年组织、学生网络与跨国行动者公开信息。") + f'<div class="organization-grid">{cards}</div>')


def build_network(data: dict) -> None:
    cards = "".join(f'<article class="transmission-card"><div class="transmission-index">{index:02d}<span class="evidence-badge">{e(item.evidence_grade or "联动")}</span></div><div class="transmission-path"><strong>{e(item.source_label)}</strong><div class="path-arrow"><span>{e(item.channel)}</span><i>↔</i></div><strong>{e(item.target_label)}</strong></div><div class="transmission-body"><div><h3>关系说明</h3><p>{e(item.content_summary)}</p></div><div><h3>材料依据</h3><p>{e(item.evidence_summary)}</p></div></div><a class="source-link" href="{e(item.source.url)}" target="_blank" rel="noreferrer"><strong>{e(item.source.title)}</strong><span>查看原始来源 →</span></a></article>' for index, item in enumerate(data["transmissions"], 1))
    write_page("network.html", "传导分析", page_header("TRANSMISSION / 传导分析", "跨国传导与组织联动", "分别呈现共同行动、组织联系与方向性传导证据。") + f'<div class="transmission-list">{cards}</div>')


def build_methods(data: dict) -> None:
    sources = "".join(f'<a class="source-link" href="{e(source.url)}" target="_blank" rel="noreferrer"><span>{e(source.source_type)}</span><strong>{e(source.title)}</strong><small>{e(source.publisher)}</small></a>' for source in data["sources"])
    content = page_header("METHODOLOGY & PROVENANCE / 方法与溯源", "数据如何进入数据库", "公开概念口径、青年身份、传导证据和来源版本。")
    content += '<section class="method-intro"><div><span>核心年龄</span><strong>15—29</strong><p>国际指标保留来源原始年龄口径。</p></div><div><span>空间层级</span><strong>国家 / 城市 / 校园</strong><p>国家关联与具体发生地点分开保存。</p></div><div><span>数据管理</span><strong>统一检索</strong><p>事件记录统一展示，来源和状态随数据保存。</p></div></section><section class="method-section"><div class="method-title"><span>01</span><div><h2>青年身份判定</h2><p>Y1青年主导，Y2青年为主要参与者，Y3青年参与比例不明，Y4青年议题相关。</p></div></div></section><section class="method-section"><div class="method-title"><span>02</span><div><h2>传导证据分级</h2><p>E1时序线索，E2间接支持，E3直接行为证据，E4多方材料确认。</p></div></div></section>'
    content += f'<section class="method-section"><div class="method-title"><span>03</span><div><h2>来源目录与版本</h2><p>当前共 {len(data["sources"])} 个来源。</p></div></div><div class="source-grid">{sources}</div></section><section class="download-section"><div><span>OPEN RESEARCH DATA</span><h2>获取事件数据</h2><p>包含日期、国家、中文标题、中文概要、议题、来源链接和状态字段。</p></div><a class="button button-primary" href="{EVENT_ARCHIVE_URL}" download>下载 event-archive.csv ↓</a></section>'
    write_page("methods.html", "数据说明", content)


async def main() -> None:
    data = await load_data()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    write_data(data)
    build_home(data)
    build_focus(data)
    build_events(data)
    build_countries(data)
    build_collection(data)
    build_media(data)
    build_organizations(data)
    build_network(data)
    build_methods(data)
    from .coverage_calendar import build_calendar
    build_calendar(data)
    (OUTPUT_DIR / ".nojekyll").write_text("", encoding="utf-8")
    css_source = BASE_DIR.parent / "frontend" / "src" / "static" / "site.css"
    assets = OUTPUT_DIR / "assets"
    assets.mkdir(exist_ok=True)
    shutil.copyfile(css_source, assets / "site.css")
    for asset in ("center-mark-line.png", "europe-youth-climate-venice.jpg"):
        shutil.copyfile(BASE_DIR.parent / "frontend" / "src" / "static" / asset, assets / asset)
    for script in ("events.js", "countries.js", "media.js", "calendar.js", "site.js"):
        shutil.copyfile(BASE_DIR.parent / "frontend" / "src" / "static" / script, assets / script)
    print(json.dumps({"output": str(OUTPUT_DIR), "events": len(data["events"]), "media": len(data["media"]), "focus": data["risk"]["total"]}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
