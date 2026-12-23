"""Run one model-written build script inside a guard. Used by document_writer.run_python.

    python -I sandbox_runner.py <workdir> <script>

The writer's scripts only need python-docx, matplotlib and the files in their own working
directory. Everything else is closed before the script runs, by an audit hook (which Python
code cannot remove once installed) and resource limits:
  - no network (no connect, bind, DNS lookups),
  - no other programs (no subprocess, exec, spawn, fork, os.system, ctypes),
  - writes only inside the working directory,
  - no reading secret files (.env, /proc/*/environ, SSH/cloud credentials),
  - CPU time, memory and file-size caps.
The parent also strips the environment, so no API key or database URL is ever visible.
"""
import os
import re
import resource
import runpy
import sys

_NET = {"socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname",
        "socket.gethostbyaddr", "socket.sendto", "socket.sendmsg"}
_PROC = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork",
         "os.forkpty", "pty.spawn", "ctypes.dlopen", "ctypes.dlsym", "ctypes.cdata", "os.kill"}
_SECRET = re.compile(r"(^|/)\.env(\.|$)|/proc/[^/]+/environ|(^|/)\.ssh/|(^|/)\.aws/|"
                     r"(^|/)\.config/gcloud/|credentials|\.pem$|\.key$", re.I)
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (110, 115))                 # seconds of CPU
    resource.setrlimit(resource.RLIMIT_FSIZE, (200 << 20, 200 << 20))   # no file over 200 MB
    try:
        resource.setrlimit(resource.RLIMIT_AS, (3 << 30, 3 << 30))      # 3 GB address space
    except (ValueError, OSError):  # macOS refuses RLIMIT_AS; the server (Linux) applies it
        pass


def _guard(work: str):
    allowed = (work + os.sep,)

    def hook(event: str, args: tuple) -> None:
        if event in _NET:
            raise PermissionError("Network access is not available in the document builder.")
        if event in _PROC:
            raise PermissionError("Starting other programs is not available in the document builder.")
        if event == "open":
            path, mode, flags = (list(args) + [None, None, None])[:3]
            if path is None or isinstance(path, int):
                return
            real = os.path.realpath(os.fsdecode(path))
            if _SECRET.search(real):
                raise PermissionError("That file is not available in the document builder.")
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or \
                      (isinstance(flags, int) and flags & _WRITE_FLAGS)
            if writing and not (real == work or real.startswith(allowed)):
                raise PermissionError("Files can only be written inside the working directory.")
        if event in ("os.remove", "os.rename", "os.rmdir", "shutil.rmtree", "os.chmod", "os.chown"):
            target = os.path.realpath(os.fsdecode(args[0])) if args and not isinstance(args[0], int) else ""
            if target and not target.startswith(allowed):
                raise PermissionError("Files can only be changed inside the working directory.")

    return hook


def main() -> None:
    work, script = os.path.realpath(sys.argv[1]), sys.argv[2]
    os.chdir(work)
    _limits()
    # Imports the scripts commonly need, loaded BEFORE the guard: matplotlib's font cache and
    # numpy's start-up touch files and libraries the guard would refuse a script.
    for name in ("docx", "pptx", "matplotlib", "matplotlib.pyplot", "numpy", "PIL.Image"):
        try:
            __import__(name)
        except Exception:  # noqa: BLE001 — a missing optional library is the script's problem
            pass
    sys.addaudithook(_guard(work))
    sys.argv = [script]
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
