# /// script
# requires-python = ">=3.12"
# ///
"""make doctor - preflight for a Forgeloop dev session.

Checks the ground before anyone walks on it: docker daemon, dev postgres,
redis, ollama, and venv path sanity. This build has already absorbed one
Docker outage and one folder rename; both failure modes are detected here.

Deliberately stdlib-only and run via `uv run --no-project` so it works even
when the project venv is the thing that is broken.

Exit code: 0 when every hard check passes (warnings allowed), 1 otherwise.
"""

import os
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

OK, WARN, FAIL = "ok", "warn", "FAIL"


def _host_port(url: str | None, default: tuple[str, int]) -> tuple[str, int]:
    """Pull host:port out of a DSN/URL without needing a driver library."""
    if not url:
        return default
    match = re.search(r"@([^/@:]+):(\d+)", url) or re.search(r"//([^/@:]+):(\d+)", url)
    if match:
        return match.group(1), int(match.group(2))
    return default


def _tcp_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_docker() -> tuple[str, str]:
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except FileNotFoundError:
        return FAIL, "docker CLI not found - install Docker Desktop"
    except subprocess.TimeoutExpired:
        return FAIL, "docker info timed out - daemon starting or wedged?"
    if proc.returncode != 0:
        return FAIL, "daemon not reachable - start Docker Desktop"
    return OK, f"daemon up (server {proc.stdout.strip()})"


def check_postgres() -> tuple[str, str]:
    host, port = _host_port(os.environ.get("FORGELOOP_DATABASE_URL"), ("localhost", 5432))
    if _tcp_open(host, port):
        return OK, f"accepting connections on {host}:{port}"
    return FAIL, f"nothing listening on {host}:{port} - run `make db-up`"


def check_redis() -> tuple[str, str]:
    host, port = _host_port(os.environ.get("FORGELOOP_REDIS_URL"), ("localhost", 6379))
    try:
        with socket.create_connection((host, port), timeout=2.0) as conn:
            conn.sendall(b"PING\r\n")
            reply = conn.recv(16)
    except OSError:
        return FAIL, f"nothing listening on {host}:{port} - run `make db-up`"
    if reply.startswith(b"+PONG"):
        return OK, f"PONG from {host}:{port}"
    return FAIL, f"{host}:{port} is not speaking RESP (got {reply!r})"


def check_ollama() -> tuple[str, str]:
    base = os.environ.get("FORGELOOP_OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/api/version", timeout=3) as response:
            body = response.read(200).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, TimeoutError):
        # Soft: hermetic tests never touch ollama, but dev queries and the
        # default judge do - a session should know before its first query.
        return WARN, f"not reachable at {base} - local queries and the dev judge will fail"
    return OK, f"reachable at {base} ({body.strip()})"


def check_venv() -> tuple[str, str]:
    """Detect the folder-rename failure mode: a venv whose recorded absolute
    path no longer matches where it actually lives."""
    venv = REPO_ROOT / ".venv"
    cfg = venv / "pyvenv.cfg"
    if not cfg.is_file():
        return WARN, "no .venv yet - run `make setup`"

    home = next(
        (
            line.split("=", 1)[1].strip()
            for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.lower().startswith("home")
        ),
        None,
    )
    if home and not Path(home).exists():
        return FAIL, f"base interpreter moved: pyvenv.cfg home={home} - run `uv sync --all-packages`"

    # POSIX activate scripts and Windows entry-point .exe shims both embed the
    # venv's absolute path at creation time; after a folder rename they still
    # point at the old location.
    activate = venv / "bin" / "activate"
    if activate.is_file():
        text = activate.read_text(encoding="utf-8", errors="replace")
        match = re.search(r'VIRTUAL_ENV=(?:")?(/[^"\r\n]+)', text)
        if match and Path(match.group(1).strip()).resolve() != venv.resolve():
            return (
                FAIL,
                f"venv was created at {match.group(1).strip()} but lives at {venv} - "
                "folder was moved or renamed; run `uv sync --all-packages`",
            )
    scripts_dir = venv / "Scripts"
    if scripts_dir.is_dir():
        shim = next(
            (
                exe
                for exe in sorted(scripts_dir.glob("*.exe"))
                if not exe.name.lower().startswith(("python", "pythonw"))
            ),
            None,
        )
        if shim is not None:
            shebang = re.search(rb"#!([A-Za-z]:\\[^\r\n\"]+?python\w*\.exe)", shim.read_bytes())
            if shebang is not None:
                recorded = Path(shebang.group(1).decode("utf-8", "replace")).parents[1]
                if recorded.resolve() != venv.resolve():
                    return (
                        FAIL,
                        f"venv scripts point at {recorded} but the venv lives at {venv} - "
                        "folder was moved or renamed; run `uv sync --all-packages`",
                    )

    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if python.exists():
        try:
            proc = subprocess.run(
                [str(python), "-c", "import sys; print(sys.prefix)"],
                capture_output=True,
                text=True,
                timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired):
            return FAIL, "venv python does not start - run `uv sync --all-packages`"
        if proc.returncode != 0 or Path(proc.stdout.strip()).resolve() != venv.resolve():
            return FAIL, "venv python resolves outside .venv - run `uv sync --all-packages`"
    return OK, f"{venv} is where it thinks it is"


def main() -> int:
    checks = [
        ("docker", check_docker),
        ("postgres", check_postgres),
        ("redis", check_redis),
        ("ollama", check_ollama),
        ("venv", check_venv),
    ]
    failed = False
    for name, check in checks:
        status, detail = check()
        failed = failed or status == FAIL
        print(f"{status:>4}  {name:<9} {detail}")
    print()
    if failed:
        print("doctor: ground is NOT safe - fix the FAILs above before working.")
        return 1
    print("doctor: ground is safe.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
