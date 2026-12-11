from contextlib import ExitStack
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import httpx
from streamlit.testing.v1 import AppTest


PAGES = ["Market Overview", "Theme Radar", "Intraday Monitor", "Research Center", "Strategy Signals",
         "Paper Trading", "Agent Control Center", "Token and Cost Analytics", "Alpha Research and Backtesting", "Settings"]


def port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for(callback, timeout=75):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            if callback():
                return
        except (httpx.HTTPError, KeyError):
            pass
        sleep(.25)
    raise RuntimeError("Service did not become healthy")


def stop(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
    else:
        process.terminate()
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def main():
    with TemporaryDirectory(ignore_cleanup_errors=True) as temporary, ExitStack() as stack:
        api_port, ui_port = port(), port()
        api = f"http://127.0.0.1:{api_port}"
        path = Path(temporary).as_posix()
        os.environ.update(API_URL=api, DATABASE_URL=f"sqlite:///{path}/smoke.db", APP_MODE="demo",
                          MARKET_DATA_PROVIDER="mock", NEWS_PROVIDER="mock", MUSE_MODE="manual",
                          ENABLE_QWEN="false", ENABLE_GEMINI="false", ENABLE_FALLBACK="false",
                          ENABLE_EMAIL_NOTIFICATIONS="false", ENABLE_TELEGRAM_NOTIFICATIONS="false")
        processes = {
            "api": ["uvicorn", "app.api.main:app", "--port", str(api_port)],
            "worker": ["app.scheduler"],
            "dashboard": ["streamlit", "run", "dashboard/main.py", "--server.port", str(ui_port),
                          "--server.headless=true", "--server.enableAgentApi=true"],
        }
        for name, arguments in processes.items():
            log = stack.enter_context(open(Path(temporary) / f"{name}.log", "w+", encoding="utf-8"))
            proc = subprocess.Popen([sys.executable, "-m", *arguments], stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            stack.callback(stop, proc)
        wait_for(lambda: httpx.get(api + "/health").is_success)
        wait_for(lambda: httpx.get(api + "/agents/status").json()["worker"])
        status = httpx.get(api + "/agents/status").json()
        assert any(run["agent"] == "intraday" and run["status"] == "success"
                   for run in status["run_history"]), status
        wait_for(lambda: httpx.get(f"http://127.0.0.1:{ui_port}/_stcore/health").is_success)
        cycle = httpx.post(api + "/monitoring/run-once", json={"scenario": "breaking"}, timeout=60).json()
        assert cycle["status"] == "success", cycle
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "dashboard" / "main.py"), default_timeout=60)
        app.run()
        for page in PAGES:
            app.sidebar.radio[0].set_value(page).run()
            assert not app.exception, (page, app.exception)
            assert not app.error, (page, app.error)
            print(f"Loaded {page}", flush=True)
        ui = f"http://127.0.0.1:{ui_port}/_stcore/agent"
        httpx.get(ui + "/openapi.json", timeout=15).raise_for_status()
        response = httpx.post(ui + "/interact", json={}, timeout=60)
        response.raise_for_status()
        session = response.json()
        assert session["status"] == "ready", session.get("status")
        for page in PAGES:
            response = httpx.post(ui + "/interact", json={"session_id": session["session_id"],
                                  "widget_state": {"workspace": page}}, timeout=60)
            response.raise_for_status()
            assert response.json()["status"] == "ready", page
        print("All ten pages also loaded through the running Streamlit server", flush=True)
        print("API, worker heartbeat and dashboard server healthy", flush=True)


if __name__ == "__main__":
    main()
