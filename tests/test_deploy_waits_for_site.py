"""A deploy is over only when the site answers with the new version."""
import http.server
import json
import os
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OLD, NEW = "a" * 40, "b" * 40


@pytest.fixture
def site():
    """A site that gives one prepared answer per request, then the last one."""
    answers = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            commit = answers.pop(0) if len(answers) > 1 else answers[0]
            self.send_response(503 if commit is None else 200)
            self.end_headers()
            if commit is not None:
                self.wfile.write(json.dumps({"commit": commit}).encode())

        def log_message(self, *args):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", answers
    httpd.shutdown()


def _wait(url, seconds):
    env = {**os.environ, "PAUSE": "0.05", "no_proxy": "127.0.0.1"}
    return subprocess.run(
        ["bash", str(ROOT / "tools/wait_for_version.sh"), url, NEW, str(seconds)],
        env=env, capture_output=True, text=True, timeout=60)


def test_waits_through_old_version_and_outage(site):
    url, answers = site
    # The new container answers once, then the old one again, then an outage.
    answers += [OLD, NEW, OLD, None, NEW, NEW, NEW]
    result = _wait(url, 30)
    assert result.returncode == 0, result.stdout
    assert len(result.stdout.splitlines()) == 7


@pytest.mark.parametrize("state", [OLD, None])
def test_fails_when_the_new_version_never_answers(site, state):
    url, answers = site
    answers.append(state)
    assert _wait(url, 1).returncode == 1


def test_site_names_the_commit_it_runs(tmp_path, monkeypatch):
    import main
    monkeypatch.setattr(main, "DEPLOYED_COMMIT", NEW)
    response = main.server.test_client().get("/api/version")
    assert response.get_json() == {"commit": NEW}
    assert response.headers["Cache-Control"] == "no-store"

    (tmp_path / "deployed_commit.txt").write_text(NEW + "\n")
    monkeypatch.setattr(main, "__file__", str(tmp_path / "main.py"))
    assert main._deployed_commit() == NEW
    (tmp_path / "deployed_commit.txt").unlink()
    assert main._deployed_commit() == ""
