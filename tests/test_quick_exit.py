"""Ctrl+C quits at once: `simbici serve` leaves without waiting for worker threads."""
import threading

import pytest

from simbici import cli


def test_serve_exits_without_joining_worker_threads(monkeypatch):
    calls = []
    import simbici.riders as riders
    monkeypatch.setattr(riders, "run", lambda *a, **k: calls.append("run"))
    stuck = threading.Event()
    threading.Thread(target=stuck.wait, daemon=False).start()      # a download that won't end soon

    class Exit(Exception):
        pass

    def fake_exit(code):
        calls.append(code)
        raise Exit
    monkeypatch.setattr(cli.os if hasattr(cli, "os") else __import__("os"), "_exit", fake_exit)
    args = type("A", (), {"rider": None, "lan": False, "host": "127.0.0.1", "port": 1, "sim": True, "no_browser": True})()
    try:
        with pytest.raises(Exit):
            cli.cmd_serve(args)
    finally:
        stuck.set()
    assert calls == ["run", 0]
