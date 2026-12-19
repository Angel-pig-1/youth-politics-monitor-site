import argparse
import json
import os
import shutil
import sqlite3
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "deploy/pages-repo/backend/data/youth_politics.db"
LOCAL = ROOT / "backend/data/youth_politics.db"
OUTPUT = ROOT / "backend/data/youth_politics.merged.db"


def integrity(path: Path) -> str:
    with sqlite3.connect(path) as connection:
        return connection.execute("PRAGMA integrity_check").fetchone()[0]


def merge(snapshot: Path, local: Path, output: Path) -> dict:
    assert integrity(snapshot) == "ok", "远端快照完整性校验失败"
    assert integrity(local) == "ok", "本机数据库完整性校验失败"
    shutil.copyfile(snapshot, output)
    with sqlite3.connect(output) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("ATTACH DATABASE ? AS local", (str(local),))
        missing = connection.execute("""
            SELECT COUNT(*) FROM local.article_contents a
            WHERE NOT EXISTS (SELECT 1 FROM bulk_candidates b WHERE b.id = a.candidate_id)
        """).fetchone()[0]
        if missing:
            raise ValueError(f"远端快照缺少{missing}条本机正文对应候选记录")
        connection.execute("INSERT OR REPLACE INTO article_contents SELECT * FROM local.article_contents")
        connection.execute("INSERT OR REPLACE INTO sources SELECT * FROM local.sources")
        connection.execute("INSERT OR REPLACE INTO organizations SELECT * FROM local.organizations")
        connection.execute("INSERT OR REPLACE INTO movements SELECT * FROM local.movements")
        connection.execute("INSERT OR REPLACE INTO transmissions SELECT * FROM local.transmissions")
        connection.execute("INSERT OR REPLACE INTO collection_runs SELECT * FROM local.collection_runs WHERE source IN ('gdelt_doc_2', 'web_direct', 'manual_research')")
        connection.execute("INSERT OR REPLACE INTO media_articles SELECT * FROM local.media_articles")
        connection.execute("INSERT OR REPLACE INTO media_article_contexts SELECT * FROM local.media_article_contexts")
        for table, key in (("bulk_candidates", "id"), ("event_candidates", "bulk_candidate_id")):
            fields = ["title_zh", "summary_zh", "analysis_text"]
            if table == "bulk_candidates":
                fields.extend(["analyzed_at", "relevance_level"])
            assignments = ", ".join(
                f"{field} = (SELECT {field} FROM local.{table} source WHERE source.{key} = {table}.{key})"
                for field in fields
            )
            connection.execute(f"""
                UPDATE {table} SET {assignments}
                WHERE {key} IN (
                    SELECT candidate_id FROM local.article_contents WHERE generated_json IS NOT NULL
                )
            """)
        connection.commit()
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_keys:
            raise ValueError(f"合并库存在{len(foreign_keys)}条外键问题")
        result = {
            "events": connection.execute("SELECT COUNT(*) FROM event_candidates").fetchone()[0],
            "articles": connection.execute("SELECT COUNT(*) FROM article_contents").fetchone()[0],
            "media": connection.execute("SELECT COUNT(*) FROM media_articles").fetchone()[0],
            "integrity": integrity(output),
        }
    return result


def apply_merged(local: Path, output: Path) -> Path:
    backup = local.with_suffix(".before-merge.db")
    with sqlite3.connect(local) as source, sqlite3.connect(backup) as target:
        source.backup(target)
    temporary = local.with_suffix(".apply.tmp.db")
    shutil.copyfile(output, temporary)
    os.replace(temporary, local)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(local) + suffix)
        if sidecar.exists():
            sidecar.unlink()
    if integrity(local) != "ok":
        raise RuntimeError("切换后的工作库完整性校验失败")
    return backup


def main() -> None:
    parser = argparse.ArgumentParser(description="合并最新历史快照并保留本机中文成稿")
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    parser.add_argument("--local", type=Path, default=LOCAL)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = merge(args.snapshot, args.local, args.output)
    if args.apply:
        backup = apply_merged(args.local, args.output)
        result["backup"] = str(backup)
        result["applied"] = True
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
