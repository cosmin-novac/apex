"""The server must create its worker while no other thread runs.

gunicorn 25.1.0 started a thread for its control socket right before it copied
itself to create the worker. On Azure eight starts stopped at exactly that
point (2026-12-31 and 2027-01-01): "Control socket listening", no "Booting
worker", and no answer until Azure gave up after ten minutes.
"""
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request


def test_worker_is_created_without_other_threads(tmp_path):
    (tmp_path / "small_app.py").write_text(
        "def server(environ, start_response):\n"
        "    start_response('200 OK', [])\n"
        "    return [b'ok']\n")
    threads = tmp_path / "threads"
    # The pause gives a thread that was just started the time to get going.
    (tmp_path / "hooks.py").write_text(
        "import threading, time\n"
        "def pre_fork(server, worker):\n"
        "    time.sleep(0.2)\n"
        f"    open({str(threads)!r}, 'a').write("
        "','.join(t.name for t in threading.enumerate()) + '\\n')\n")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    # Same options as the start command on Azure.
    server = subprocess.Popen(
        [sys.executable, "-m", "gunicorn", f"--bind=127.0.0.1:{port}",
         "--timeout", "600", "--preload", "--workers", "1", "--threads", "8",
         "--config", "hooks.py", "small_app:server"],
        cwd=tmp_path, env={**os.environ, "HOME": str(tmp_path)},
        stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(100):
            try:
                assert opener.open(f"http://127.0.0.1:{port}/", timeout=5).read() == b"ok"
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("the server does not answer")
    finally:
        os.killpg(server.pid, signal.SIGKILL)
        server.wait()
    assert threads.read_text().splitlines() == ["MainThread"]
