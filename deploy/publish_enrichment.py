import base64
import json
import json
import sqlite3
import subprocess
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
REPO = "Angel-pig-1/youth-politics-monitor-site"
DATA_PATH = "docs/data/enrichment.json"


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


def main() -> None:
    with sqlite3.connect(ROOT / "backend" / "data" / "youth_politics.db") as connection:
        rows = connection.execute("""
            SELECT e.id, a.generated_json FROM event_candidates e
            JOIN bulk_candidates b ON b.id = e.bulk_candidate_id
            JOIN article_contents a ON a.candidate_id = b.id
            WHERE a.generated_json IS NOT NULL
        """).fetchall()
    local = {event_id: json.loads(generated) for event_id, generated in rows}
    local_path = ROOT / DATA_PATH
    local = json.loads(local_path.read_text(encoding="utf-8"))
    for attempt in range(3):
        current = json.loads(run_with_retries(["gh", "api", f"repos/{REPO}/contents/{DATA_PATH}"]).stdout)
        remote = json.loads(base64.b64decode(current["content"]))
        merged = {**remote, **local}
        for generated in merged.values():
            assert all(isinstance(generated.get(key), str) and generated[key].strip() for key in ("title_zh", "summary_zh", "analysis"))
        local_path.write_text(json.dumps(merged, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        if merged == remote:
            commit = current["sha"]
            break
        payload = {
            "message": f"Publish {len(merged)} original Chinese summaries",
            "content": base64.b64encode(local_path.read_bytes()).decode(),
            "sha": current["sha"],
            "branch": "main",
        }
        try:
            result = run(["gh", "api", "--method", "PUT", f"repos/{REPO}/contents/{DATA_PATH}", "--input", "-"], input=json.dumps(payload))
            commit = json.loads(result.stdout)["commit"]["sha"]
            break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    print(json.dumps({"published": len(merged), "previous": len(remote), "added": len(merged) - len(remote), "commit": commit}, ensure_ascii=False))


if __name__ == "__main__":
    main()
