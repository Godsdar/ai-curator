# AI Curator for an Online School

A portfolio project. The system answers students' questions from the course materials and links to the source, drafts homework reviews for a teacher to approve, and hands anything difficult over to a person.

**Stage 1 of 8 is done:** startup, migrations, sign-in, roles and user management. There are no AI answers, courses or homework yet. See the [plan](docs/plan.md) for what comes next and the [decision log](docs/decisions.md) for the reasoning behind each choice. The interface is in Russian.

## Getting started

You need Docker with Compose, make and Python 3.

```bash
make env    # creates .env with random passwords
make up     # builds and starts everything, takes a few minutes the first time
make demo   # creates fictional users
```

Open http://localhost:8080. The demo users are `admin@demo.example`, `teacher@demo.example` and `student@demo.example`. They share one password, stored in `.env` as `DEMO_PASSWORD`.

To create a real administrator, run this command. It asks for the password:

```bash
docker compose exec api python -m app.cli create-admin --email you@example.com --name "Your Name"
```

### If something goes wrong

- **`password authentication failed` in the migration log.** The database keeps the password from its first start, and `.env` now has a different one. Put the old password back. If you do not need the data, `docker compose down --volumes` **deletes the database**, and `make up` creates a new one.
- **Port 8080 is taken.** Change both `WEB_PORT` and `PUBLIC_ORIGIN` in `.env`.
- **`make up` failed.** It prints the end of the migration log. The rest is in `make logs`.

## Development

You need [uv](https://docs.astral.sh/uv/) and [Bun](https://bun.sh).

```bash
make check                    # linters, types, tests and build; CI also starts the stack
python3 scripts/smoke.py      # checks the running stack from the outside
```

The tests start their own PostgreSQL and Redis containers, so the stack does not have to be running.

## Structure

| Folder | Contents |
|---|---|
| `backend/` | FastAPI, SQLAlchemy, Alembic |
| `frontend/` | React and TypeScript, built with Bun |
| `infra/` | Nginx configuration |
| `scripts/` | `.env` generator and stack check |
| `docs/` | Plan and decisions |

## Known limitations

- HTTP only, and only from the same computer. HTTPS comes in stage 7.
- Users cannot reset their own password. An administrator sets a new one.
- If Redis is down, sign-in still works, but password guessing is not limited.
- After 100 wrong passwords in 15 minutes from one address, nobody can sign in from it until the time is up. Each run of `smoke.py` counts as 5.
- The application connects to PostgreSQL as the database owner. There is no separate role with fewer privileges.
