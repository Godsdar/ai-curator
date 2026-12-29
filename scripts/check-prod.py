"""Refuses to deploy with settings that are unsafe or cannot work: python3 scripts/check-prod.py

"make deploy" runs it first. It reads .env, .env.example and the names of the variables of the
shell, nothing is started or changed.
"""

import os
import re
import socket
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / ".env"
LINE = re.compile(r"^(\w+)=(.*)$", re.MULTILINE)
# Not reserved for examples and not for one computer only.
NOT_PUBLIC = (".example", ".test", ".local", ".localhost", ".internal", ".invalid", "example.com")

if not FILE.exists():
    sys.exit("No .env file. Run: make env-prod DOMAIN=school.example")
text = FILE.read_text("utf-8")
env = {name: value.strip("\"' ") for name, value in LINE.findall(text)}
expected = LINE.findall((ROOT / ".env.example").read_text("utf-8"))
problems = []


def need(condition, text):
    if not condition:
        problems.append(text)


def value(name):
    return env.get(name, "")


missing = [name for name, _ in expected if name not in env]
need(not missing, f'{", ".join(missing)}: not in .env. "make env" adds what is missing')

# Everything below is useless when Compose takes another value than the one in the file.
known = {name for name, _ in expected} | set(env)
for name in sorted(known & set(os.environ)):
    need(os.environ[name] == value(name),
         f"{name} is also set in the shell, and Compose prefers that value. Run: unset {name}")
for number, line in enumerate(text.splitlines(), start=1):
    need(not line.strip() or line.startswith("#") or LINE.match(line),
         f"line {number} is not NAME=value from the first character, so it was not checked")

need(value("APP_ENV") == "prod", "APP_ENV must be prod: otherwise the API docs are open to everyone")
need(value("APP_COOKIE_SECURE") == "true",
     "APP_COOKIE_SECURE must be true: otherwise the session cookie can leave over http")
need(value("APP_LOG_LEVEL") != "DEBUG",
     "APP_LOG_LEVEL must not be DEBUG: libraries then write whole requests to the log")
need(value("DEMO_PASSWORD") == "", "DEMO_PASSWORD must be empty: there are no demo users on a server")

domain = value("DOMAIN")
need(value("PUBLIC_ORIGIN") == f"https://{domain}",
     "PUBLIC_ORIGIN must be https:// and DOMAIN, nothing else: http is not safe, and the browser "
     "compares this value literally")
need(re.fullmatch(r"([a-z0-9-]+\.)+[a-z][a-z0-9-]*", domain) and not domain.endswith(NOT_PUBLIC),
     f'DOMAIN "{domain}" is not a public domain, Let\'s Encrypt will not give a certificate for it')

secrets = {}
for name in ("POSTGRES_PASSWORD", "RABBITMQ_PASSWORD", "GRAFANA_PASSWORD"):
    # Letters and digits only: the password becomes a part of an address.
    need(re.fullmatch(r"[A-Za-z0-9_-]{24,}", value(name)),
         f"{name} must have at least 24 letters and digits. A new one: openssl rand -hex 24")
    need(value(name) not in secrets or not value(name),
         f"{name} is the same as {secrets.get(value(name))}")
    secrets[value(name)] = name

need(value("COMPOSE_FILE") == "compose.yaml:compose.prod.yaml",
     "COMPOSE_FILE must be compose.yaml:compose.prod.yaml, otherwise there is no HTTPS")
profiles = set(filter(None, value("COMPOSE_PROFILES").split(",")))
need(not profiles & {"imitation", "demo"},
     "COMPOSE_PROFILES must not have imitation or demo: they are not for real students")
need("fake" not in value("OLLAMA_URL"), "OLLAMA_URL points to the imitation of the model")
need("ollama" in profiles or value("OLLAMA_URL") != "http://ollama:11434",
     "OLLAMA_URL needs the profile ollama in COMPOSE_PROFILES")

# The next two patterns are the ones of backend/app/core/config.py.
need(value("BITRIX_WEBHOOK_URL") == ""
     or re.fullmatch(r"https://[\w.-]+(:\d+)?/rest/\d+/\w+/?", value("BITRIX_WEBHOOK_URL")),
     "BITRIX_WEBHOOK_URL must look like https://school.bitrix24.ru/rest/1/code/, without the name "
     "of a method: applications with names and phones go there, so neither http nor the imitation "
     "will do")
need(value("TELEGRAM_BOT_TOKEN") == "" or value("TELEGRAM_BOT_NAME"),
     "TELEGRAM_BOT_TOKEN needs TELEGRAM_BOT_NAME: without the name students cannot connect the bot")
need(value("TELEGRAM_BOT_NAME") == "" or re.fullmatch(r"[A-Za-z]\w{4,31}", value("TELEGRAM_BOT_NAME")),
     "TELEGRAM_BOT_NAME must be the name alone, for example school_bot, without @ and t.me")
need(value("TELEGRAM_API_URL") == "https://api.telegram.org",
     "TELEGRAM_API_URL must be https://api.telegram.org: another address is for the imitation")

backups = ROOT / value("BACKUP_DIR")
need(value("BACKUP_DIR") and backups.is_dir(),
     f"BACKUP_DIR does not exist. Docker would create it for root, and you could not take the "
     f"copies to another computer. Run: mkdir -p {backups}")
need(re.fullmatch(r"[1-9]\d*", value("BACKUP_KEEP")), "BACKUP_KEEP must be a number above zero")
need(re.fullmatch(r"\d+(\.\d+)?", value("DAILY_COST_LIMIT_USD")),
     "DAILY_COST_LIMIT_USD must be a number: without it the bill has no limit")
need(re.fullmatch(r"0\.\d+", value("MIN_SIMILARITY")) and 0.3 <= float(value("MIN_SIMILARITY")) <= 0.9,
     "MIN_SIMILARITY must be from 0.3 to 0.9. Below, every question goes to the model and costs "
     "money, above, the curator refuses to answer")
need(re.fullmatch(r"[1-9]\d?", value("QUESTIONS_PER_HOUR")),
     "QUESTIONS_PER_HOUR must be from 1 to 99: it keeps one student from spending the whole budget")
need(not stat.S_IMODE(FILE.stat().st_mode) & 0o077,
     f"Other users of the server can read the passwords. Run: chmod 600 {FILE.name}")

if problems:
    sys.exit("Not deployed. Fix this in .env:\n" + "\n".join(f"- {text}" for text in problems))

# Not an error: the answer depends on where the script runs.
try:
    socket.getaddrinfo(domain, 443)
except OSError:
    print(f"Note: {domain} has no address in DNS yet, so there will be no certificate")
if value("ACME_DIRECTORY"):
    print("Note: with ACME_DIRECTORY browsers may not trust the certificate, it is for a rehearsal")
if not value("ANTHROPIC_API_KEY"):
    print("Note: without ANTHROPIC_API_KEY the answers are written by the local model OLLAMA_MODEL")
print("The settings are safe to deploy")
