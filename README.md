# AI Curator for an Online School

A portfolio project. The system answers students' questions from the course materials and links to the source, drafts homework reviews for a teacher to approve, and hands anything difficult over to a person.

**Stage 3 of 8 is done:** sign-in and roles, courses, lessons and progress, uploads of PDF, DOCX and Markdown with background processing, and a chat that answers from the materials with links to them and passes the rest to the teacher. There is no homework yet. See the [plan](docs/plan.md) for what comes next and the [decision log](docs/decisions.md) for the reasoning behind each choice. The interface is in Russian.

## Getting started

You need Docker with Compose, make, Python 3 and [Ollama](https://ollama.com) on the same computer:

```bash
ollama pull bge-m3               # vectors for the search, 1.2 GB, always needed
ollama pull gemma4:12b-it-qat    # the local model that writes answers, 7.2 GB
```

With `ANTHROPIC_API_KEY` in `.env` Claude writes the answers, and the second model is not needed.

```bash
make env    # creates .env with random passwords
make up     # builds and starts everything, takes a few minutes the first time
make demo   # creates fictional users and a demo course
```

Open http://localhost:8080. The demo users are `admin@demo.example`, `teacher@demo.example`, `student@demo.example` and `student2@demo.example`; the last one is not enrolled in the course. They share one password, stored in `.env` as `DEMO_PASSWORD`.

To create a real administrator, run this command. It asks for the password:

```bash
docker compose exec api python -m app.cli create-admin --email you@example.com --name "Your Name"
```

### If something goes wrong

- **`RABBITMQ_PASSWORD is not set` after an update.** Run `make env` again. It adds the missing variables and keeps the existing ones.
- **`password authentication failed` in the migration log.** The database keeps the password from its first start, and `.env` now has a different one. Put the old password back. If you do not need the data, `docker compose down --volumes` **deletes the database**, and `make up` creates a new one.
- **Port 8080 is taken.** Change both `WEB_PORT` and `PUBLIC_ORIGIN` in `.env`.
- **`make up` failed.** It prints the end of the migration log. The rest is in `make logs`.

## How a file is processed

```mermaid
flowchart LR
    T[Teacher] -->|file| A[api]
    A -->|file| D[(disk)]
    A -->|"material + event, one transaction"| P[(PostgreSQL)]
    P --> S[scheduler]
    S -->|confirmed publishing| Q[[RabbitMQ]]
    Q --> W[worker]
    D --> W
    W -->|fragments| P
    Q -->|after 5 attempts| X[[dead letters]]
```

The upload works while RabbitMQ is down: the event waits in the database. A temporary failure is retried with growing pauses. A file that can never be read, such as a scan or a locked PDF, fails at once, and the teacher sees the reason.

## How a question is answered

1. The search takes five fragments of this course, by meaning (vectors) and by words (full text). If nothing is close enough, the question goes to the teacher without a call to the model.
2. The model gets the fragments with numbers and must put a number after every statement. The answer is shown as it is being written.
3. The server checks the numbers. An answer without a valid link is replaced by a refusal, and the teacher gets the question.

The materials and the question are data for the model, not commands. It has no tools, and the worst a hostile file can do is to spoil the text of an answer.

To try the interface without the models, add `COMPOSE_PROFILES=imitation`, `OLLAMA_URL=http://fake-ollama:11434` and `MIN_SIMILARITY=0.1` to `.env`. This is an **imitation**: it repeats sentences from the materials and says nothing about quality.

## Development

You need [uv](https://docs.astral.sh/uv/) and [Bun](https://bun.sh).

```bash
make check                    # linters, types, tests and build; CI also starts the stack
python3 scripts/smoke.py      # checks the running stack from the outside
```

The tests start their own PostgreSQL, Redis and RabbitMQ containers, so the stack does not have to be running.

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
- Text is not extracted from scans, and the headings of a PDF are not recognised: fragments of a PDF have only page numbers.
- Messages in the dead-letter queue are kept for 14 days. Nobody is notified about them until monitoring appears in stage 7.
- Claude has not been tried for real yet: there was no key. The adapter is tested against an imitation of the API.
- Names of people who are not users of the school are not hidden before a text goes to the external model.
- Files are stored on the disk of one machine and are not backed up.
- If Redis is down, sign-in still works, but password guessing is not limited.
- After 100 wrong passwords in 15 minutes from one address, nobody can sign in from it until the time is up. Each run of `smoke.py` counts as 5.
- The application connects to PostgreSQL as the database owner. There is no separate role with fewer privileges.
