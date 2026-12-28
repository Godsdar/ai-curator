"""Creates .env for local use. In an existing file it only fills in what is missing."""

import os
import re
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
target = root / ".env"

values = {
    "APP_ENV": "dev",
    "PUBLIC_ORIGIN": "http://localhost:8080",
    "APP_COOKIE_SECURE": "false",
    "POSTGRES_PASSWORD": secrets.token_hex(24),
    "RABBITMQ_PASSWORD": secrets.token_hex(24),
    "DEMO_PASSWORD": secrets.token_hex(8),
}
example = (root / ".env.example").read_text(encoding="utf-8")
for name, value in values.items():
    example, found = re.subn(rf"^{name}=.*$", f"{name}={value}", example, flags=re.MULTILINE)
    if found != 1:
        sys.exit(f"{name} is missing from .env.example")

if not target.exists():
    # O_EXCL: the file is created only if it does not exist. 0600: only the owner can read it.
    with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(example)
    print("Created .env. The demo users' password is DEMO_PASSWORD in that file")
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
