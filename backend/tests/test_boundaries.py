"""Business code must not know which model, CRM or messenger is behind an interface."""

import ast
from pathlib import Path

import pytest

APP = Path(__file__).parent.parent / "app"
# The only modules that may import an adapter or the library of an outside service.
ADAPTERS = {
    "app.llm.claude": {"app/llm/models.py"},
    "app.llm.ollama": {"app/llm/models.py"},
    "anthropic": {"app/llm/claude.py", "app/llm/models.py"},
    "app.crm.bitrix": {"app/worker.py"},
    "app.telegram.client": {"app/bot.py", "app/notifications/sending.py", "app/worker.py"},
    "httpx": {
        "app/llm/ollama.py",
        "app/llm/models.py",
        "app/crm/bitrix.py",
        "app/telegram/client.py",
    },
    # Imitations never get into the application.
    "mocks": set(),
}


def imported(path: Path) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names |= {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
    return names


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_adapter_is_used_only_where_it_is_chosen(adapter: str) -> None:
    users = {
        str(path.relative_to(APP.parent))
        for path in APP.rglob("*.py")
        if any(name == adapter or name.startswith(f"{adapter}.") for name in imported(path))
    }
    assert users == ADAPTERS[adapter]
