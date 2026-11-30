

def test_stop_finds_a_run_started_before_the_api_restarted(tmp_path, monkeypatch):
    import subprocess
    import sys

    from apps.api import runner

    monkeypatch.setattr(runner, "_PID_FILE", tmp_path / "current.pid")
    monkeypatch.setitem(runner._state, "proc", None)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        (tmp_path / "current.pid").write_text(str(proc.pid))
        assert runner.stop() == {"stopped": proc.pid}
        proc.wait(timeout=10)
        assert proc.returncode != 0 and not (tmp_path / "current.pid").exists()
    finally:
        if proc.poll() is None:
            proc.kill()
