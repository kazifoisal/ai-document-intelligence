"""Infrastructure configuration tests for docker-compose.yml, Makefile, and .gitignore."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPO_ROOT / "docker-compose.yml"
MAKEFILE_PATH = REPO_ROOT / "Makefile"
GITIGNORE_PATH = REPO_ROOT / ".gitignore"


def _load_compose() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    return data


def test_compose_defines_all_core_and_dev_services() -> None:
    """Core services and dev-profile inspection tools must be present."""
    compose = _load_compose()
    services = compose["services"]

    core_services = {"api", "worker", "redis", "postgres", "frontend"}
    dev_services = {"adminer", "flower", "redisinsight"}

    assert core_services.issubset(services.keys())
    assert dev_services.issubset(services.keys())

    for name in core_services:
        assert "profiles" not in services[name], f"Core service {name} must not require a profile"
        assert "healthcheck" in services[name], f"Core service {name} must declare a healthcheck"

    for name in dev_services:
        assert "dev" in services[name].get("profiles", []), (
            f"Inspection tool {name} must belong to the 'dev' profile"
        )


def test_compose_postgres_uses_pgvector_and_exposes_5432() -> None:
    """Postgres must run pgvector/pgvector:pg16 and expose port 5432 on localhost."""
    compose = _load_compose()
    pg = compose["services"]["postgres"]
    assert pg["image"] == "pgvector/pgvector:pg16"
    ports = [str(p) for p in pg.get("ports", [])]
    assert any(":5432" in p for p in ports), f"Expected port 5432 exposure, got {ports}"


def test_compose_adminer_preconfigures_postgres() -> None:
    """Adminer must be preconfigured for the PostgreSQL container."""
    compose = _load_compose()
    adminer = compose["services"]["adminer"]
    env = adminer.get("environment", {})
    assert env.get("ADMINER_DEFAULT_SERVER") == "postgres"
    volumes = [str(v) for v in adminer.get("volumes", [])]
    assert any("login-servers.php" in v for v in volumes)


def test_makefile_declares_all_required_targets() -> None:
    """All requested Makefile targets must be declared."""
    content = MAKEFILE_PATH.read_text(encoding="utf-8")
    defined_targets = set(re.findall(r"^([a-zA-Z0-9_-]+):", content, flags=re.MULTILINE))
    required = {
        "up",
        "dev-up",
        "down",
        "logs",
        "psql",
        "reset-db",
        "seed",
        "smoke-test",
        "test",
        "eval",
    }
    missing = required - defined_targets
    assert missing == set(), f"Missing Makefile targets: {sorted(missing)}"


def test_gitignore_excludes_env_secrets() -> None:
    """Rule 4: .env must be ignored by Git while keeping .env.example tracked."""
    lines = {line.strip() for line in GITIGNORE_PATH.read_text(encoding="utf-8").splitlines()}
    assert ".env" in lines
    assert "!.env.example" in lines
