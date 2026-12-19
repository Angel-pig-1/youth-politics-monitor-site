import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from deploy import publish_enrichment


def generated(title):
    return {"title_zh": title, "summary_zh": "具体概要", "analysis": "具体研判"}


def test_prepare_document_merges_remote_without_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(publish_enrichment, "ROOT", tmp_path)
    remote = {"remote": generated("远端成稿")}
    response = {"content": base64.b64encode(json.dumps(remote).encode()).decode(), "sha": "remote-sha"}
    monkeypatch.setattr(publish_enrichment, "run_with_retries", lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps(response)))
    calls = []
    monkeypatch.setattr(publish_enrichment, "run", lambda *args, **kwargs: calls.append(args))

    result = publish_enrichment.publish_document("docs/data/media-enrichment.json", {"local": generated("本机成稿")}, "media", prepare_only=True)

    assert result["published"] == 2
    assert result["changed"] is True
    assert result["commit"] == "remote-sha"
    assert calls == []
    saved = json.loads((tmp_path / "docs/data/media-enrichment.json").read_text())
    assert set(saved) == {"remote", "local"}


def test_prepare_document_handles_new_remote_file(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(publish_enrichment, "ROOT", tmp_path)
    monkeypatch.setattr(
        publish_enrichment,
        "run_with_retries",
        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.CalledProcessError(1, args[0], stderr="404")),
    )
    result = publish_enrichment.publish_document("docs/data/media-enrichment.json", {"local": generated("本机成稿")}, "media", prepare_only=True)
    assert result["published"] == 1
    assert result["previous"] == 0
    assert result["commit"] is None
