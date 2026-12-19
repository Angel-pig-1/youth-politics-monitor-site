import base64
import csv
import fcntl
import gzip
import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
REPO = "Angel-pig-1/youth-politics-monitor-site"
DATA_PATH = "docs/data/enrichment.json"
MEDIA_DATA_PATH = "docs/data/media-enrichment.json"


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    kwargs.setdefault("timeout", 180 if command[0] == "gh" else None)
    return subprocess.run(command, check=True, capture_output=True, text=True, **kwargs)


def run_with_retries(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    for attempt in range(3):
        try:
            return run(command, **kwargs)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def publish_document(data_path: str, local: dict, label: str, prepare_only: bool = False) -> dict:
    local_path = ROOT / data_path
    for attempt in range(3):
        try:
            current = json.loads(run_with_retries(["gh", "api", f"repos/{REPO}/contents/{data_path}"]).stdout)
            remote = json.loads(base64.b64decode(current["content"]))
        except subprocess.CalledProcessError as error:
            if "404" not in error.stderr:
                raise
            current = None
            remote = {}
        merged = {**remote, **local}
        for generated in merged.values():
            assert all(isinstance(generated.get(key), str) and generated[key].strip() for key in ("title_zh", "summary_zh", "analysis"))
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_text(json.dumps(merged, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        changed = merged != remote
        if not changed or prepare_only:
            commit = current["sha"] if current else None
            break
        payload = {
            "message": f"Publish {len(merged)} original Chinese {label + ' ' if label else ''}summaries",
            "content": base64.b64encode(local_path.read_bytes()).decode(),
            "branch": "main",
        }
        if current:
            payload["sha"] = current["sha"]
        try:
            result = run(["gh", "api", "--method", "PUT", f"repos/{REPO}/contents/{data_path}", "--input", "-"], input=json.dumps(payload))
            commit = json.loads(result.stdout)["commit"]["sha"]
            break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    return {"published": len(merged), "previous": len(remote), "added": len(merged) - len(remote), "changed": changed, "commit": commit}


def publish_event_archive() -> dict:
    events = json.loads((ROOT / "docs" / "data" / "events.json").read_text(encoding="utf-8"))
    enrichment = json.loads((ROOT / DATA_PATH).read_text())
    for event in events:
        generated = enrichment.get(event["id"])
        if generated:
            event.update({"title": generated["title_zh"], "summary": generated["summary_zh"], "analysis": generated["analysis"]})
    data_path = "docs/data/event-archive.csv"
    with (ROOT / data_path).open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["event_date", "country_code", "country_name", "title_zh", "summary_zh", "issues", "event_type", "source_url"])
        for event in events:
            writer.writerow([event["date"], event["country"], event["country_name"], event["title"], event["summary"], "|".join(event["issues"]), "公开资料", event["source"]])
    if (ROOT / data_path).stat().st_size >= 20_000_000:
        run([
            "gh", "release", "upload", "data-snapshot", str(ROOT / data_path),
            "-R", REPO, "--clobber",
        ], timeout=600)
        return {
            "events": len(events),
            "release_asset": f"https://github.com/{REPO}/releases/download/data-snapshot/event-archive.csv",
            "bytes": (ROOT / data_path).stat().st_size,
        }
    current = json.loads(run_with_retries(["gh", "api", f"repos/{REPO}/contents/{data_path}"]).stdout)
    payload = {"message": "Update full CSV with original Chinese summaries", "content": base64.b64encode((ROOT / data_path).read_bytes()).decode(), "sha": current["sha"], "branch": "main"}
    result = run(["gh", "api", "--method", "PUT", f"repos/{REPO}/contents/{data_path}", "--input", "-"], input=json.dumps(payload))
    return {"events": len(events), "commit": json.loads(result.stdout)["commit"]["sha"]}


def update_collection_media_total(media_page: str) -> dict:
    media_count = len(re.findall(r"<article data-search=", media_page))
    data_path = "docs/collection.html"
    current = json.loads(run_with_retries(["gh", "api", f"repos/{REPO}/contents/{data_path}"]).stdout)
    page = base64.b64decode(current["content"]).decode()
    old_media = int(re.search(r"<strong>([\d,]+)</strong><span>DOC 新闻文章", page).group(1).replace(",", ""))
    old_total = int(re.search(r"<strong>([\d,]+)</strong><span>公开资料总数", page).group(1).replace(",", ""))
    total = old_total - old_media + media_count
    with sqlite3.connect(ROOT / "backend" / "data" / "youth_politics.db") as connection:
        countries = {row[0] for row in connection.execute("SELECT DISTINCT country_code FROM bulk_candidate_countries")}
        countries.update(row[0] for row in connection.execute("SELECT DISTINCT country_code FROM media_article_contexts"))
    countries.discard("US")
    page = re.sub(r"<strong>[\d,]+</strong><span>DOC 新闻文章", f"<strong>{media_count}</strong><span>DOC 新闻文章", page)
    page = re.sub(r"<strong>[\d,]+</strong><span>公开资料总数", f"<strong>{total}</strong><span>公开资料总数", page)
    page = re.sub(r"<strong>\d+ / 51</strong><span>有匹配资料的欧洲国家", f"<strong>{len(countries)} / 51</strong><span>有匹配资料的欧洲国家", page)
    remote_page = base64.b64decode(current["content"]).decode()
    (ROOT / data_path).write_text(page, encoding="utf-8")
    if page == remote_page:
        return {"changed": False, "commit": current["sha"]}
    payload = {"message": "Synchronize DOC and public record totals", "content": base64.b64encode(page.encode()).decode(), "sha": current["sha"], "branch": "main"}
    result = run(["gh", "api", "--method", "PUT", f"repos/{REPO}/contents/{data_path}", "--input", "-"], input=json.dumps(payload))
    return {"changed": True, "commit": json.loads(result.stdout)["commit"]["sha"], "total": total}


def publish_media_page() -> dict:
    command = [
        str(ROOT / ".venv/bin/python"), "-c",
        "import asyncio; from app.static_site import build_media, load_media_data; data = asyncio.run(load_media_data()); build_media(data)",
    ]
    run(command, cwd=ROOT / "backend", timeout=180)
    data_path = "docs/media.html"
    content = (ROOT / data_path).read_bytes()
    for attempt in range(3):
        current = json.loads(run_with_retries(["gh", "api", f"repos/{REPO}/contents/{data_path}"]).stdout)
        if base64.b64decode(current["content"]) == content:
            return {"commit": current["sha"], "changed": False, "collection": update_collection_media_total(content.decode())}
        payload = {
            "message": "Publish original Chinese summaries on DOC media page",
            "content": base64.b64encode(content).decode(),
            "sha": current["sha"],
            "branch": "main",
        }
        try:
            result = run(["gh", "api", "--method", "PUT", f"repos/{REPO}/contents/{data_path}", "--input", "-"], input=json.dumps(payload))
            collection = update_collection_media_total(content.decode())
            return {"commit": json.loads(result.stdout)["commit"]["sha"], "changed": True, "collection": collection}
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("媒体页面发布未完成")


def publish_incremental() -> None:
    with sqlite3.connect(ROOT / "backend" / "data" / "youth_politics.db") as connection:
        rows = connection.execute("""
            SELECT e.id, a.generated_json FROM event_candidates e
            JOIN bulk_candidates b ON b.id = e.bulk_candidate_id
            JOIN article_contents a ON a.candidate_id = b.id
            WHERE a.generated_json IS NOT NULL
        """).fetchall()
        media_rows = connection.execute("""
            SELECT id, title_zh, summary_zh, analysis_text FROM media_articles
            WHERE title_zh IS NOT NULL AND summary_zh IS NOT NULL AND analysis_text IS NOT NULL
            AND summary_zh NOT LIKE '%原文：%'
        """).fetchall()
    local = {event_id: json.loads(generated) for event_id, generated in rows}
    media = {article_id: {"title_zh": title, "summary_zh": summary, "analysis": analysis} for article_id, title, summary, analysis in media_rows}
    event_result = publish_document(DATA_PATH, local, "")
    media_result = publish_document(MEDIA_DATA_PATH, media, "media", prepare_only=True)
    if media_result["changed"]:
        page_result = publish_media_page()
        media_result = publish_document(MEDIA_DATA_PATH, media, "media")
        media_result["page"] = page_result
    if event_result["changed"]:
        event_result["csv"] = publish_event_archive()
    print(json.dumps(event_result, ensure_ascii=False))
    print(json.dumps({"media": media_result}, ensure_ascii=False))


def main() -> None:
    lock_path = ROOT / "backend" / "data" / "publish-enrichment.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            publish_incremental()
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


if __name__ == "__main__":
    main()
