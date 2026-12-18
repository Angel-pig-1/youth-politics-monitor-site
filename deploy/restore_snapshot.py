import argparse
import gzip
import json
import shutil
import sqlite3
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path



REPO = "Angel-pig-1/youth-politics-monitor-site"
ROOT = Path(__file__).resolve().parent.parent
PUBLIC_DATA = ROOT / "deploy" / "pages-repo" / "backend" / "data"
PARTS = PUBLIC_DATA / "parts"


def expected_size() -> int:
    result = subprocess.run(
        ["gh", "api", f"repos/{REPO}/releases/tags/data-snapshot", "--jq", '.assets[] | select(.name=="youth_politics.db.gz") | .size'],
        check=True, capture_output=True, text=True,
    )
    return int(result.stdout.strip())


def download_part(index: int, total_size: int, asset_id: int) -> None:
    chunk = (total_size + 7) // 8
    start = index * chunk
    end = min(start + chunk - 1, total_size - 1)
    path = PARTS / f"part-{index}"
    while (path.stat().st_size if path.exists() else 0) < end - start + 1:
        current = path.stat().st_size if path.exists() else 0
        remaining = end - start + 1 - current
        if remaining <= 0:
            break
        try:
            with path.open("ab") as output:
                result = subprocess.run([
                    "gh", "api", "-H", "Accept: application/octet-stream",
                    "-H", f"Range: bytes={start + current}-{end}",
                    f"repos/{REPO}/releases/assets/{asset_id}",
                ], stdout=output, stderr=subprocess.PIPE)
            if result.returncode:
                raise RuntimeError(result.stderr.decode(errors="replace")[:300])
        except (OSError, RuntimeError) as error:
            print(f"分段{index}续传：{type(error).__name__}", flush=True)
            time.sleep(2)
    print(f"分段{index}完成", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-only", action="store_true")
    args = parser.parse_args()
    PARTS.mkdir(parents=True, exist_ok=True)
    total_size = expected_size()
    asset_id = int(subprocess.run([
        "gh", "api", f"repos/{REPO}/releases/tags/data-snapshot", "--jq",
        '.assets[] | select(.name=="youth_politics.db.gz") | .id',
    ], check=True, capture_output=True, text=True).stdout.strip())
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda index: download_part(index, total_size, asset_id), range(8)))
    data = b"".join((PARTS / f"part-{index}").read_bytes() for index in range(8))
    assert len(data) == total_size, (len(data), total_size)
    raw = gzip.decompress(data)
    database = PUBLIC_DATA / "youth_politics.db"
    database.write_bytes(raw)
    connection = sqlite3.connect(database)
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    events = connection.execute("SELECT count(*) FROM event_candidates").fetchone()[0]
    connection.close()
    if args.download_only:
        print(json.dumps({"events": events, "database_bytes": len(raw), "integrity": "ok", "download_only": True}, ensure_ascii=False), flush=True)
        return
    shutil.copyfile(database, ROOT / "backend" / "data" / "youth_politics.db")
    print(json.dumps({"events": events, "database_bytes": len(raw), "integrity": "ok"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
