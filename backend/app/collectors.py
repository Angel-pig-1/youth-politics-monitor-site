import asyncio
import gzip
import hashlib
import json
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import BASE_DIR, settings
from .countries import COUNTRY_DATA, seed_countries
from .database import SessionLocal
from .models import CountryStatistic, DataSnapshot, Source, utc_now
from .seed import init_db


WORLD_BANK_INDICATORS = {
    "SP.POP.TOTL": {
        "name": "总人口",
        "unit": "people",
        "age_range": None,
        "definition": "世界银行总人口估计，用于计算青年人口占比及跨国背景比较。",
    },
    "SP.POP.1524.TO.UN": {
        "name": "15—24岁人口",
        "unit": "people",
        "age_range": "15-24",
        "definition": "15—24岁人口总数，与项目15—29岁核心口径不同，使用时须单独标注。",
    },
    "SL.UEM.1524.ZS": {
        "name": "青年失业率",
        "unit": "percent",
        "age_range": "15-24",
        "definition": "15—24岁劳动力中的失业比例，分母为青年劳动力，并非全部青年人口。",
    },
    "SL.UEM.NEET.ZS": {
        "name": "青年NEET比例",
        "unit": "percent",
        "age_range": "15-24",
        "definition": "15—24岁未就业且未接受教育或培训者占同龄人口比例。",
    },
    "SE.TER.ENRR": {
        "name": "高等教育毛入学率",
        "unit": "percent",
        "age_range": None,
        "definition": "高等教育注册人数占官方适龄人口比例，可超过100%，不代表15—29岁青年实际入学率。",
    },
    "NY.GDP.PCAP.CD": {
        "name": "人均GDP",
        "unit": "current_usd",
        "age_range": None,
        "definition": "现价美元人均GDP，仅作为宏观背景，不用于直接解释青年运动。",
    },
    "FP.CPI.TOTL.ZG": {
        "name": "居民消费价格年度变化",
        "unit": "percent",
        "age_range": None,
        "definition": "居民消费价格指数年度变化率，用作生活成本背景指标。",
    },
}


async def get_world_bank_source(session: AsyncSession, indicator: str, metadata: dict, version: str, url: str) -> Source:
    source = await session.scalar(select(Source).where(Source.url == url))
    if source is None:
        source = Source(
            url=url,
            title=f"World Bank Open Data: {indicator}",
            publisher="World Bank",
            source_type="international_statistics",
            language="en",
            published_at=None,
            dataset_version=version,
            license="World Bank Open Data，按来源条款使用并保留指标定义",
            notes=metadata["definition"],
        )
        session.add(source)
        await session.flush()
    else:
        source.dataset_version = version
        source.notes = metadata["definition"]
    return source


async def collect_world_bank_indicator(session: AsyncSession, client: httpx.AsyncClient, indicator: str, start_year: int = 2010, end_year: int = 2025) -> dict:
    metadata = WORLD_BANK_INDICATORS[indicator]
    url = f"https://api.worldbank.org/v2/country/all/indicator/{indicator}"
    params = {"format": "json", "date": f"{start_year}:{end_year}", "per_page": "20000"}
    response = None
    for attempt in range(4):
        try:
            response = await client.get(url, params=params)
            response.raise_for_status()
            break
        except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError):
            if attempt == 3:
                raise
            await asyncio.sleep(2 ** attempt)
    if response is None:
        raise RuntimeError(f"指标 {indicator} 请求未完成")
    payload = response.json()
    if not isinstance(payload, list) or len(payload) < 2 or payload[1] is None:
        raise ValueError(f"世界银行指标 {indicator} 返回空数据或异常结构")
    page, records = payload
    source = await get_world_bank_source(session, indicator, metadata, page.get("lastupdated", "unknown"), str(response.url))
    existing = {
        (stat.country_code, stat.indicator_code, stat.year): stat
        for stat in (await session.scalars(select(CountryStatistic).where(CountryStatistic.indicator_code == indicator))).all()
    }
    captured_at = utc_now()
    raw_bytes = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    raw_dir = Path(settings.raw_data_dir) / "world_bank"
    raw_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = raw_dir / f"{indicator.replace('.', '_')}_{captured_at.strftime('%Y%m%dT%H%M%S')}_{digest[:12]}.json.gz"
    snapshot_path.write_bytes(gzip.compress(raw_bytes))
    try:
        snapshot_file = str(snapshot_path.relative_to(BASE_DIR))
    except ValueError:
        snapshot_file = str(snapshot_path)
    session.add(DataSnapshot(
        source=source, request_url=str(response.url), captured_at=captured_at,
        file_path=snapshot_file, sha256=digest, record_count=len(records),
        dataset_version=source.dataset_version,
    ))
    for stat in existing.values():
        stat.is_current = False
    saved = 0
    countries = set()
    for record in records:
        if record.get("value") is None:
            continue
        country_code = record["countryiso3code"]
        country = next((item for item in COUNTRY_DATA if item[1] == country_code), None)
        if country is None:
            continue
        year = int(record["date"])
        key = (country[0], indicator, year)
        stat = existing.get(key)
        if stat is None:
            stat = CountryStatistic(
                country_code=country[0], indicator_code=indicator, indicator_name=metadata["name"],
                age_range=metadata["age_range"], year=year, value=float(record["value"]),
                unit=metadata["unit"], dataset_version=source.dataset_version, source=source,
                is_current=True, last_seen_at=captured_at,
            )
            session.add(stat)
            existing[key] = stat
        else:
            stat.value = float(record["value"])
            stat.dataset_version = source.dataset_version
            stat.source = source
            stat.is_current = True
            stat.last_seen_at = captured_at
        saved += 1
        countries.add(country[0])
    await session.commit()
    stale = sum(1 for stat in existing.values() if not stat.is_current)
    return {"indicator": indicator, "records": saved, "countries": len(countries), "stale_records_retained": stale, "last_updated": source.dataset_version, "snapshot": snapshot_file}


async def main() -> None:
    await init_db()
    async with SessionLocal() as session:
        await seed_countries(session)
        async with httpx.AsyncClient(timeout=httpx.Timeout(90), follow_redirects=True) as client:
            failures = []
            for indicator in WORLD_BANK_INDICATORS:
                try:
                    result = await collect_world_bank_indicator(session, client, indicator)
                    print(result, flush=True)
                except (httpx.HTTPError, ValueError) as error:
                    failures.append(indicator)
                    print({"indicator": indicator, "error": str(error)}, flush=True)
            if failures:
                raise RuntimeError(f"以下指标本次未完成，可重运行幂等采集：{', '.join(failures)}")


if __name__ == "__main__":
    asyncio.run(main())
