"""Files outside of the backend that break silently: settings of a server and names of metrics."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from prometheus_client import REGISTRY
from pydantic import SecretStr

import app.main
import app.scheduler
import app.worker  # noqa: F401  their metrics are in the registry now
from app.core.config import IntegrationSettings, Settings

ROOT = Path(__file__).parents[2]


class Server:
    """A folder with the scripts, as after "git clone"."""

    def __init__(self, root: Path) -> None:
        self.root, self.env = root, root / ".env"
        shutil.copy(ROOT / ".env.example", root)
        (root / "scripts").mkdir()
        for name in ("make-env.py", "check-prod.py"):
            shutil.copy(ROOT / "scripts" / name, root / "scripts")

    def run(self, script: str, *args: str) -> tuple[int, str]:
        command = [sys.executable, str(self.root / "scripts" / script), *args]
        done = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
        return done.returncode, done.stdout + done.stderr

    def set(self, name: str, value: str | None) -> None:
        line = "" if value is None else f"{name}={value}\n"
        text, found = re.subn(rf"^{name}=.*\n", line, self.env.read_text(), flags=re.MULTILINE)
        self.env.write_text(text if found else text + line)


@pytest.fixture
def server(tmp_path: Path) -> Server:
    server = Server(tmp_path)
    # A name that is not registered: the check only prints a note about DNS.
    code, _ = server.run("make-env.py", "no-such-school-for-tests.kz")
    assert code == 0
    return server


def test_new_settings_of_a_server_are_accepted(server: Server) -> None:
    code, output = server.run("check-prod.py")
    assert code == 0, output
    text = server.env.read_text()
    assert "\nCOMPOSE_FILE=compose.yaml:compose.prod.yaml\n" in text
    assert "\nDEMO_PASSWORD=\n" in text


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("APP_ENV", "dev"),
        ("APP_LOG_LEVEL", "DEBUG"),
        ("APP_COOKIE_SECURE", "false"),
        ("DEMO_PASSWORD", "demo-password-1"),
        ("PUBLIC_ORIGIN", "http://no-such-school-for-tests.kz"),
        ("PUBLIC_ORIGIN", "https://another-school.kz"),
        ("PUBLIC_ORIGIN", "https://no-such-school-for-tests.kz/"),
        ("POSTGRES_PASSWORD", "curator"),
        ("POSTGRES_PASSWORD", "with@special/characters:in-it-1234"),
        ("RABBITMQ_PASSWORD", ""),
        ("GRAFANA_PASSWORD", None),
        ("COMPOSE_FILE", "compose.yaml"),
        ("COMPOSE_PROFILES", "monitoring,imitation"),
        ("COMPOSE_PROFILES", "monitoring"),
        ("OLLAMA_URL", "http://fake-ollama:11434"),
        ("BACKUP_KEEP", "0"),
        ("BACKUP_DIR", "/no/such/folder"),
        ("DAILY_COST_LIMIT_USD", ""),
        ("MIN_SIMILARITY", None),
        ("BITRIX_WEBHOOK_URL", "http://fake-bitrix:8000/rest/1/imitation/"),
        ("BITRIX_WEBHOOK_URL", "https://school.bitrix24.kz/"),
        ("BITRIX_WEBHOOK_URL", "https://school.bitrix24.kz/rest/1/code/profile.json"),
        ("TELEGRAM_BOT_NAME", "@school_bot"),
        ("MIN_SIMILARITY", "0.1"),
        ("QUESTIONS_PER_HOUR", "1000"),
        ("TELEGRAM_BOT_TOKEN", "1:token"),
        ("TELEGRAM_API_URL", "http://fake-telegram:8000"),
    ],
)
def test_unsafe_setting_stops_the_deployment(server: Server, name: str, value: str | None) -> None:
    server.set(name, value)
    code, output = server.run("check-prod.py")
    assert code == 1
    assert name in output
    assert not value or not name.endswith(("PASSWORD", "TOKEN")) or value not in output


def test_value_from_the_shell_does_not_slip_past(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compose prefers the shell to the file, so checking the file alone would prove nothing."""
    monkeypatch.setenv("APP_COOKIE_SECURE", "false")
    code, output = server.run("check-prod.py")
    assert code == 1
    assert "unset APP_COOKIE_SECURE" in output


@pytest.mark.parametrize("line", ["export APP_ENV=dev", "  APP_ENV=dev"])
def test_line_that_only_compose_understands_is_refused(server: Server, line: str) -> None:
    server.env.write_text(f"{server.env.read_text()}{line}\n")
    code, output = server.run("check-prod.py")
    assert code == 1
    assert "is not NAME=value" in output


def test_deployment_and_application_agree_on_formats(server: Server) -> None:
    """What the check lets through must not stop the application, and the other way round."""
    webhook, bot = "https://school.bitrix24.kz/rest/1/code/", "school_bot"
    server.set("BITRIX_WEBHOOK_URL", webhook)
    server.set("TELEGRAM_BOT_NAME", bot)
    code, output = server.run("check-prod.py")
    assert code == 0, output
    assert IntegrationSettings(bitrix_webhook_url=SecretStr(webhook)).bitrix_webhook_url
    pattern = Settings.model_fields["telegram_bot_name"].metadata[0].pattern
    assert re.fullmatch(pattern, bot)


@pytest.mark.parametrize("domain", ["localhost", "10.0.0.5", "school.example", "a.test"])
def test_domain_must_be_public(server: Server, domain: str) -> None:
    server.set("DOMAIN", domain)
    server.set("PUBLIC_ORIGIN", f"https://{domain}")
    code, output = server.run("check-prod.py")
    assert code == 1
    assert "is not a public domain" in output


def test_repeated_password_and_readable_file_are_refused(server: Server) -> None:
    server.set("POSTGRES_PASSWORD", "a" * 24)
    server.set("GRAFANA_PASSWORD", "a" * 24)
    server.env.chmod(0o644)
    _, output = server.run("check-prod.py")
    assert "GRAFANA_PASSWORD is the same as POSTGRES_PASSWORD" in output
    assert "chmod 600" in output


def test_settings_for_this_computer_are_not_for_a_server(tmp_path: Path) -> None:
    server = Server(tmp_path)
    assert server.run("check-prod.py")[0] == 1
    server.run("make-env.py")
    assert server.run("check-prod.py")[0] == 1
    # Compose does not start with an empty COMPOSE_FILE.
    assert "\nCOMPOSE_FILE=" not in server.env.read_text()


def test_existing_passwords_are_never_replaced(server: Server) -> None:
    before = server.env.read_text()
    code, output = server.run("make-env.py", "no-such-school-for-tests.kz")
    assert (code, server.env.read_text()) == (1, before)
    assert "already exists" in output
    assert server.run("make-env.py")[0] == 0
    assert server.env.read_text() == before


def test_domain_is_a_name_and_not_an_address(tmp_path: Path) -> None:
    server = Server(tmp_path)
    for wrong in ("https://school.kz", "school", "", "school.kz/", "a b.kz"):
        assert server.run("make-env.py", wrong)[0] == 1
    assert not server.env.exists()


def test_dashboards_and_alerts_use_metrics_that_exist() -> None:
    """A renamed metric would leave an empty chart and an alert that never fires."""
    exported = {
        sample.name for metric in REGISTRY.collect() for sample in metric.samples
    } | {  # Metrics with labels have no samples until something happens.
        f"{metric.name}{ending}"
        for metric in REGISTRY.collect()
        for ending in {"histogram": ("_bucket", "_count", "_sum"), "counter": ("_total",)}.get(
            metric.type, ("",)
        )
    }
    files = [
        *(ROOT / "infra/grafana/dashboards").glob("*.json"),
        ROOT / "infra/prometheus/alerts.yml",
    ]
    assert len(files) == 3
    for path in files:
        used = set(re.findall(r"\bcurator_\w+", path.read_text()))
        assert used
        assert used <= exported, path.name
        if path.suffix == ".json":
            json.loads(path.read_text())
