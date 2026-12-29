"""Creates .env for local use. Leaves an existing file alone."""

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
    "DEMO_PASSWORD": secrets.token_hex(8),
}
text = (root / ".env.example").read_text(encoding="utf-8")
for name, value in values.items():
    text, found = re.subn(rf"^{name}=.*$", f"{name}={value}", text, flags=re.MULTILINE)
    if found != 1:
        sys.exit(f"{name} is missing from .env.example")

try:
    # O_EXCL: the file is created only if it does not exist. 0600: only the owner can read it.
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    sys.exit(".env already exists, leaving it as is")
with os.fdopen(descriptor, "w", encoding="utf-8") as file:
    file.write(text)
print("Created .env. The demo users' password is DEMO_PASSWORD in that file")
