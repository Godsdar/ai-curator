"""Creates .env. In an existing file it only fills in what is missing.

    make-env.py                   for this computer
    make-env.py school.example    for a server with this domain, see docs/deploy.md
"""

import os
import re
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
target = root / ".env"

domain = sys.argv[1] if len(sys.argv) > 1 else None
if domain is not None and not re.fullmatch(r"([a-z0-9-]+\.)+[a-z0-9-]+", domain):
    sys.exit(f'"{domain}" is not a domain. Only the name is needed, such as school.example')

values = {
    "POSTGRES_PASSWORD": secrets.token_hex(24),
    "RABBITMQ_PASSWORD": secrets.token_hex(24),
    "GRAFANA_PASSWORD": secrets.token_hex(16),
}
if domain:
    values |= {
        "APP_ENV": "prod",
        "PUBLIC_ORIGIN": f"https://{domain}",
        "DOMAIN": domain,
        "COMPOSE_FILE": "compose.yaml:compose.prod.yaml",
        "COMPOSE_PROFILES": "monitoring,ollama",
        "OLLAMA_URL": "http://ollama:11434",
    }
else:
    values |= {
        "APP_ENV": "dev",
        "PUBLIC_ORIGIN": "http://localhost:8080",
        "APP_COOKIE_SECURE": "false",
        "DEMO_PASSWORD": secrets.token_hex(8),
    }
example = (root / ".env.example").read_text(encoding="utf-8")
for name, value in values.items():
    # The settings of a server are commented out: an empty COMPOSE_FILE breaks Compose.
    example, found = re.subn(rf"^(?:# )?{name}=.*$", f"{name}={value}", example, flags=re.MULTILINE)
    if found != 1:
        sys.exit(f"{name} is missing from .env.example")

if domain and target.exists():
    sys.exit(".env already exists. Passwords cannot be changed by a new file: edit the old one")

if not target.exists():
    # O_EXCL: the file is created only if it does not exist. 0600: only the owner can read it.
    with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(example)
    if domain:
        # Otherwise Docker creates it for root, and the owner cannot take the copies away.
        (root / "backups").mkdir(exist_ok=True)
    print("Created .env. " + ("Now run: make deploy" if domain else
                              "The demo users' password is DEMO_PASSWORD in that file"))
    sys.exit()

# A new stage brings new variables. The values already in the file are never changed:
# the database, for one, remembers its first password.
present = set(re.findall(r"^(\w+)=", target.read_text(encoding="utf-8"), flags=re.MULTILINE))
missing = [line for line in re.findall(r"^\w+=.*$", example, flags=re.MULTILINE)
           if line.split("=")[0] not in present]
if missing:
    with target.open("a", encoding="utf-8") as file:
        file.write("\n" + "\n".join(missing) + "\n")
print("Added to .env: " + ", ".join(m.split("=")[0] for m in missing) if missing
      else ".env is complete, nothing changed")
