"""What the connector must not have, checked in its source, image and compose files."""

import ast
import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
SERVICE = REPO / "vitalforge_connector"
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.prod.yml")
CONNECTOR, TUNNEL = "vitalforge-connector", "connector-tunnel"


def _compose(name):
    return yaml.safe_load((REPO / name).read_text())


def test_no_shared_service_or_database_imports():
    files = list(SERVICE.glob("*.py"))
    assert len(files) >= 5
    for path in files:
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, path
                names = [node.module]
            for name in names:
                root = name.split(".")[0]
                assert root not in {"shared", "vitalforge_dashboard", "vitalforge_weight", "sqlite3", "aiosqlite"}, path


def test_image_carries_only_the_connector_and_drops_root():
    dockerfile = (SERVICE / "Dockerfile").read_text()
    copied = re.findall(r"^COPY (\S+)", dockerfile, re.M)
    assert copied and all(source.startswith("vitalforge_connector/") for source in copied)
    assert re.search(r"^USER 10001:10001$", dockerfile, re.M)


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_connector_is_opt_in_and_locked_down(name):
    services = _compose(name)["services"]
    for service in (CONNECTOR, TUNNEL):
        spec = services[service]
        assert spec["profiles"] == ["connector"]
        assert "ports" not in spec and "env_file" not in spec
        assert spec["read_only"] is True and spec["cap_drop"] == ["ALL"]
        assert spec["security_opt"] == ["no-new-privileges:true"]
        assert "vitalforge-data" not in str(spec)
    assert "volumes" not in services[CONNECTOR]
    assert all(key.startswith("CONNECTOR_") for key in services[CONNECTOR]["environment"])
    assert services[CONNECTOR]["environment"]["CONNECTOR_MODE"] == "${CONNECTOR_MODE:-test}"


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_tunnel_shares_a_network_with_the_connector_only(name):
    services = _compose(name)["services"]
    assert services[TUNNEL]["networks"] == ["connector-edge"]
    on_edge = {service for service, spec in services.items() if "connector-edge" in spec.get("networks", [])}
    assert on_edge == {CONNECTOR, TUNNEL}


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_a_normal_up_is_unchanged(name):
    services = _compose(name)["services"]
    default = {service: spec for service, spec in services.items() if not spec.get("profiles")}
    assert set(default) == {"vitalforge-weight", "vitalforge-dashboard"}
    for spec in default.values():
        assert "networks" not in spec and "depends_on" not in spec
    # A required variable would break `up` for everyone, even with the profile off.
    assert ":?" not in (REPO / name).read_text()


def test_example_tunnel_config_forwards_mcp_only():
    config = yaml.safe_load((SERVICE / "cloudflared.example.yml").read_text())
    rule, catch_all = config["ingress"]
    assert catch_all == {"service": "http_status:404"}
    assert rule["originRequest"]["access"]["required"] is True
    for path, allowed in (("/mcp", True), ("/mcp/x", False), ("/health", False), ("/x/mcp", False)):
        assert bool(re.search(rule["path"], path)) is allowed


def test_no_real_values_are_committed():
    for path in (SERVICE / "cloudflared.example.yml", REPO / "docs" / "connector-runbook.md"):
        text = path.read_text()
        assert not re.search(r"[\w.+-]+@[\w-]+\.\w+", text), path
        assert not re.search(r"\b[a-f0-9]{64}\b", text), path
        assert "<CONNECTOR_HOST>" in text
