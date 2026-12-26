"""Use the official runner's embedded Node program when Bash is unavailable."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

runner = Path("run-benchmark.sh").read_text(encoding="utf8")
program = runner.split("node --input-type=module <<'JS'\n", 1)[1].split("\nJS\n")[0]
target = "tests.fixture_app:app" if "--fixture" in sys.argv else "app.main:app"
env = dict(
    os.environ,
    PORT="8787",
    MODE="check",
    QUERY=os.getenv("QUERY", "Guide"),
    BENCHMARK_URL="https://bench.hack.produck.dev",
)
for key in ("RESUME", "EMAIL", "PASS_PRIVATE_KEY"):
    env.pop(key, None)
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 8787))
server = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", target, "--port", "8787", "--host", "127.0.0.1"],
    env=env,
)
try:
    for _ in range(100):
        if server.poll() is not None:
            raise RuntimeError("Server exited")
        try:
            with socket.create_connection(("127.0.0.1", 8787), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError("Server unavailable")
    sys.exit(
        subprocess.run(
            ["node", "--input-type=module"], input=program.encode(), env=env, timeout=65
        ).returncode
    )
finally:
    server.terminate()
    server.wait(timeout=10)
