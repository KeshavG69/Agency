"""The writer's build scripts run behind agent/sandbox_runner.py: these are the doors it closes."""
import subprocess
import sys
from pathlib import Path

RUNNER = Path(__file__).resolve().parent.parent / "agent" / "sandbox_runner.py"


def _run(tmp_path: Path, code: str) -> subprocess.CompletedProcess:
    script = tmp_path / "build.py"
    script.write_text(code)
    return subprocess.run([sys.executable, "-I", str(RUNNER), str(tmp_path), str(script)],
                          capture_output=True, text=True, timeout=120,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "MPLBACKEND": "Agg"})


def test_writes_inside_the_workdir(tmp_path):
    p = _run(tmp_path, "open('ok.txt', 'w').write('fine')")
    assert p.returncode == 0 and (tmp_path / "ok.txt").read_text() == "fine"


def test_no_writes_outside_the_workdir(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    p = _run(tmp_path, f"open({str(outside)!r}, 'w').write('x')")
    assert p.returncode != 0 and "working directory" in p.stderr and not outside.exists()


def test_no_network(tmp_path):
    p = _run(tmp_path, "import socket; socket.create_connection(('example.com', 443), timeout=5)")
    assert p.returncode != 0 and "Network access" in p.stderr


def test_no_other_programs(tmp_path):
    for code in ("import subprocess; subprocess.run(['ls'])", "import os; os.system('ls')"):
        p = _run(tmp_path, code)
        assert p.returncode != 0 and "other programs" in p.stderr


def test_no_secret_files(tmp_path):
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=secret")
    p = _run(tmp_path, "print(open('.env').read())")
    assert p.returncode != 0 and "secret" not in p.stdout
