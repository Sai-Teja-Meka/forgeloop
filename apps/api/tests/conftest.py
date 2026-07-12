"""Shared fixtures: ensure the dockerized dev stack is up and migrated to head."""

import socket
import subprocess
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command

API_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = API_DIR.parents[1]


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    """Spin up dockerized postgres + redis if needed, then migrate to head."""
    if not (_port_open("localhost", 5432) and _port_open("localhost", 6379)):
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(REPO_ROOT / "docker-compose.dev.yml"),
                "up",
                "-d",
                "--wait",
            ],
            check=True,
        )
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    command.upgrade(cfg, "head")
