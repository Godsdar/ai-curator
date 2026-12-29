# AI Curator for an Online School: plan (stage 0)

Date: 28 December 2026. Written before the first line of code and corrected where the code turned out differently. All eight stages are built; what is not verified is listed in the [README](../README.md). The reasons for each choice and the rejected options are in [decisions.md](decisions.md); references such as "D3" point there.

## 1. What we are building and what we are not

The system answers a student from the course materials with a link to the source, drafts a homework review for the teacher, and hands anything it is unsure about over to a person.

Assumptions:

- One installation serves one school. Several schools do not share a database.
- Homework is submitted as text. File attachments can be added later: text extraction will already exist from stage 2.
- Materials and questions are in Russian, possibly with English terms and code.
- PDFs without a text layer (scans) are not recognised: the file gets the "failed" status with a clear reason.
- There are no payments, no video and no mobile app.

Agreed on 28 December 2026: the external model is Claude Opus 5.6, and the demo course is "PostgreSQL for Backend Developers" (queries, joins, indexes, transactions, `EXPLAIN`). The topic was chosen by judgement, not from market data, and may change before stage 5.

### Expected load

An upper estimate, not a measurement: 500 students × 5 questions a day = 2,500 questions a day. If 15% of them fall within one hour, that is about 0.1 requests per second. With 10-second answers, 1–2 streams run at the same time. One server is enough. RabbitMQ is here not for speed but to avoid losing tasks and to retry them after failures.

## 2. Architecture

```mermaid
flowchart LR
    B[Browser: React] -->|HTTPS, SSE| N[Nginx]
    N --> A[api: FastAPI]
    A --> P[(PostgreSQL + pgvector)]
    A --> R[(Redis: cache)]
    A -->|answer stream| L{{LLM interface}}
    S[scheduler] -->|reads outbox| P
    S -->|publishes| Q[[RabbitMQ]]
    Q --> W[worker]
    W --> P
    W --> L
    W --> C{{CRM interface}}
    W --> T[Telegram Bot API]
    G[bot: start command] --> P
    T -.-> G
    L --> X[De-identification] --> E[External API]
    L --> O[Ollama]
    C --> BX[Bitrix24]
    C --> M[Bitrix24 mock]
    A -.metrics.-> PR[Prometheus] --> GF[Grafana]
    W -.metrics.-> PR
```

One Python package and one Docker image, four start commands (D1):

| Process | What it does | Why it is separate |
|---|---|---|
| `api` | HTTP, permissions, streaming answers to students | Has to respond quickly |
| `worker` | Files, review drafts, CRM, notifications | Long tasks with retries |
| `scheduler` | Forwards events from the `outbox` table to RabbitMQ, starts reminders, finds stuck tasks | Exactly one instance is needed |
| `bot` | Receives `/start` in Telegram and links the chat to a student | A Telegram failure must not affect the rest |

### Module boundaries

```
backend/app/
  auth/  courses/  materials/  chat/  homework/  applications/  notifications/  analytics/
  llm/        interface, external API adapter, Ollama adapter, de-identification
  retrieval/  search in the materials
  crm/        interface, Bitrix24 adapter
  messaging/  outbox, queues, retries
  core/       settings, database, logs, metrics
frontend/     React, TypeScript, Bun
backend/mocks/  imitations of Claude, Ollama, Bitrix24 and Telegram
backend/evals/  quality evaluation set and its runner
e2e/          scenarios in a real browser
infra/        nginx, prometheus, grafana, backup
docs/
```

Rule: domain modules never import adapters directly, only interfaces. An import test will check this.

## 3. How the main scenarios work

### 3.1. Uploading a material

1. The API checks the size (up to 20 MB), the type by content, and the teacher's rights to the course.
2. The file is saved to disk. A `materials` record with the `queued` status and an `outbox` row appear in one transaction (D2).
3. `scheduler` publishes the event. `worker` extracts the text in a separate process (D27), splits it by headings and paragraphs, computes the vectors, and in one transaction replaces the chunks and sets `ready`.
4. A temporary error (disk, database, Ollama) is retried with a growing delay. A permanent one (broken file, no text) goes straight to `failed` with a reason.

Delivering the event again is safe: the chunks of a material are replaced as a whole.

### 3.2. A student's question

```mermaid
sequenceDiagram
    participant U as Student
    participant A as api
    participant P as PostgreSQL
    participant L as LLM
    U->>A: POST question
    A->>P: is the student enrolled?
    A->>P: save the question
    A->>P: vector and full-text search within the course
    alt no similar chunks
        A->>P: refusal and handover to the teacher
        A-->>U: refusal event
    else chunks found
        A->>L: question and 5 numbered chunks
        L-->>A: text stream with markers [1], [2]
        A-->>U: delta and citation events
        A->>A: at least one valid citation?
        A->>P: save the answer, citations, usage
        A-->>U: done or refusal event
    end
```

A refusal can happen in three places (D9): the search found nothing; the model itself said there is no answer; the finished answer has no valid citation. In all three cases a `handoffs` record is created for the teacher.

No database connection is held while the answer is streaming. Otherwise a few slow answers would use up the whole pool.

### 3.3. Homework review

```mermaid
stateDiagram-v2
    [*] --> submitted: student submitted
    submitted --> drafting: worker took the task
    drafting --> draft_ready: draft passed the checks
    drafting --> draft_failed: retries exhausted
    draft_ready --> published: teacher approved
    draft_failed --> published: teacher reviewed by hand
    published --> [*]
```

- The model returns JSON that follows a schema: a score, a quote and a comment for each criterion. The code checks the set of criteria, the score range and that the quote appears word for word in the submission. The code adds up the total, not the model (D10).
- The AI draft never changes. The teacher's decision is stored separately, so the difference between them is always available for quality evaluation.
- Before publication the student sees only "under review". The draft is not in the student's response schema, and a test guarantees it.
- If the AI is unavailable, the teacher reviews by hand. A submission never gets stuck because of the model.

### 3.4. Applications and CRM

An application is saved with a unique key, and the event goes out through `outbox`. The handler locks the application row, looks in the CRM for a deal whose `originId` equals the application number, and creates one only if none is found (D12).

### 3.5. Telegram

The student presses "Connect Telegram" and follows a link with a one-time code (valid for 15 minutes, only its hash is in the database). A bot cannot write first, so without this step notifications are visible only on the site. Deadline reminders are picked from the database once a minute (D13).

## 4. Database schema

Primary keys are `uuid`, times are `timestamptz`. Almost every table has `created_at`; it is left out below.

```mermaid
erDiagram
    users ||--o{ sessions : has
    users ||--o{ enrollments : studies
    users ||--o{ course_teachers : teaches
    courses ||--o{ enrollments : has
    courses ||--o{ course_teachers : has
    courses ||--o{ lessons : contains
    lessons ||--o{ materials : contains
    materials ||--o{ chunks : split_into
    lessons ||--o{ assignments : has
    assignments ||--o{ criteria : has
    assignments ||--o{ submissions : receives
    submissions ||--o| review_drafts : ai_draft
    review_drafts ||--o{ review_draft_items : has
    submissions ||--o| reviews : final
    reviews ||--o{ review_items : has
    courses ||--o{ chat_threads : has
    chat_threads ||--o{ chat_messages : has
    chat_messages ||--o{ message_citations : cites
    chunks ||--o{ message_citations : source
    chat_messages ||--o| handoffs : escalates
    courses ||--o{ course_applications : receives
    users ||--o| telegram_links : has
    users ||--o{ notifications : gets
```

### Users and courses

| Table | Main fields | Constraints |
|---|---|---|
| `users` | email, password_hash, full_name, role (`student`, `teacher`, `admin`), is_active, is_demo | email is unique, ignoring case |
| `sessions` | user_id, token_hash, expires_at, revoked_at | token_hash is unique |
| `courses` | title, description, is_published, is_demo | |
| `course_teachers` | course_id, user_id | composite key |
| `enrollments` | course_id, user_id | composite key |
| `lessons` | course_id, position, title, body_md, is_published | (course_id, position) is unique |
| `lesson_progress` | user_id, lesson_id, completed_at | composite key |

### Materials and search

| Table | Main fields | Constraints |
|---|---|---|
| `materials` | course_id, lesson_id, uploaded_by, original_name, kind (`pdf`, `docx`, `markdown`, which also covers plain text and subtitles), size_bytes, sha256, storage_key, status (`queued`, `processing`, `ready`, `failed`), error_code, status_changed_at | (lesson_id, sha256) is unique: the same file cannot be uploaded twice |
| `chunks` | material_id, course_id, lesson_id, ordinal, text, heading_path, page_from, page_to, embedding `vector(1024)`, embedding_model, tsv | (material_id, ordinal) is unique; GIN on tsv; index on course_id |

`course_id` is repeated in `chunks` on purpose: every search is filtered by course, and the filter must not depend on a join. A composite foreign key makes it impossible to point at another course.

### Chat

| Table | Main fields | Constraints |
|---|---|---|
| `chat_threads` | course_id, student_id | |
| `chat_messages` | thread_id, author (`student`, `assistant`, `teacher`), status (`streaming`, `complete`, `refused`, `interrupted`, `failed`), content, client_message_id, reply_to_id, llm_call_id | (thread_id, client_message_id) is unique: a double click does not create a second question |
| `message_citations` | message_id, chunk_id (may become empty), lesson_id, marker, quote | the quote is stored as a copy, so an old answer survives a replaced material |
| `handoffs` | question_id, course_id, student_id, reason, status (`open`, `answered`, `closed`), answer_id, closed_by, closed_at | a question is handed over once |

### Homework

| Table | Main fields | Constraints |
|---|---|---|
| `assignments` | lesson_id, title, instructions_md, due_at, max_attempts | |
| `criteria` | assignment_id, position, title, description, max_score | max_score > 0 |
| `submissions` | assignment_id, student_id, attempt_no, text, status, submitted_at | (assignment_id, student_id, attempt_no) is unique |
| `review_drafts` | submission_id, llm_call_id, injection_suspected | one draft per submission |
| `review_draft_items` | draft_id, criterion_id, score, quote, quote_found, comment | |
| `reviews` | submission_id, teacher_id, draft_id, summary, published_at | one final review per submission |
| `review_items` | review_id, criterion_id, score, quote, comment | |

After the first submission the criteria of an assignment cannot be changed: otherwise old scores lose their meaning.

### Applications, notifications, service tables

| Table | Main fields | Constraints |
|---|---|---|
| `course_applications` | course_id, full_name, email, phone, other_phone, idempotency_key, crm_status, crm_deal_id, crm_error | idempotency_key is unique; one open application per course and email |
| `telegram_links` | user_id, chat_id, linked_at | both fields are unique |
| `telegram_link_tokens` | token_hash, user_id, expires_at, used_at | |
| `notifications` | user_id, kind, dedupe_key, payload, scheduled_at, status, status_changed_at, reason | dedupe_key is unique |
| `outbox` | topic, payload, request_id, published_at | partial index on unpublished rows |
| `processed_events` | consumer, event_id | not created: the status of the row does the same (D53) |
| `llm_calls` | purpose, provider, model, prompt_version, input_tokens, output_tokens, cost_usd, ttft_ms, latency_ms, status | request texts are not stored here |
| `app_settings` | key, value, updated_by, updated_at | non-secret settings only |

`processed_events` was planned and turned out not to be needed. Six are missing from the diagram to keep it readable: `lesson_progress`, `telegram_link_tokens`, `outbox`, `processed_events`, `llm_calls`, `app_settings`. Tables appear stage by stage, not in a single migration.

## 5. API

The prefix is `/api`. S: student, T: teacher of the course, A: administrator. Someone else's object returns 404, not 403: the response must not confirm that the object exists.

| Method and path | Who | Stage |
|---|---|---|
| `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` | everyone | 1 |
| `GET, POST /admin/users`, `PATCH /admin/users/{id}` | A | 1 |
| `GET /health/live`, `GET /health/ready`; metrics are on a port of their own (D57) | system | 1, 7 |
| `GET /courses`, `GET /courses/{id}` | S, T, A: own only | 2 |
| `POST /courses`, `PATCH /courses/{id}` | A | 2 |
| `PUT, DELETE /courses/{id}/teachers/{user_id}` | A | 2 |
| `PUT, DELETE /courses/{id}/students/{user_id}` | A | 2 |
| `POST /courses/{id}/students` (a pasted list) | A | 7 |
| `GET /courses/{id}/people` | A | 2 |
| `POST /courses/{id}/lessons`, `PATCH /lessons/{id}` | T, A | 2 |
| `GET /lessons/{id}` | S, T, A: own only | 2 |
| `PUT /lessons/{id}/progress` | S | 2 |
| `POST /lessons/{id}/materials` (responds 202), `GET /lessons/{id}/materials` | T, A | 2 |
| `GET /materials/{id}`, `POST /materials/{id}/retry`, `DELETE /materials/{id}` | T, A | 2 |
| `GET, POST /courses/{id}/threads`, `GET /threads/{id}` | S: own only | 3 |
| `POST /threads/{id}/messages` (SSE response) | S | 3 |
| `POST /messages/{id}/handoff` ("ask the teacher") | S | 3 |
| `GET /handoffs`, `POST /handoffs/{id}/answer`, `POST /handoffs/{id}/close` | T | 3 |
| `GET, POST /lessons/{id}/assignments`, `PATCH /assignments/{id}` | T | 4 |
| `GET /assignments/{id}`, `POST /assignments/{id}/submissions` | S | 4 |
| `GET /me/submissions`, `GET /me/submissions/{id}` (without the draft) | S | 4 |
| `GET /reviews/queue`, `GET /reviews/{submission_id}` | T | 4 |
| `POST /reviews/{submission_id}/publish` | T | 4 |
| `GET, PUT /admin/settings/llm`, `POST /admin/settings/llm/check` | A | 5 |
| `GET /applications/courses`, `POST /applications` (open, rate-limited) | guest | 6 |
| `GET /admin/applications`, `POST /admin/applications/{id}/retry` | A | 6 |
| `GET, PUT /admin/settings/crm` | A | 6 |
| `GET, DELETE /me/telegram`, `POST /me/telegram/link` | S | 6 |
| `GET /courses/{id}/analytics` | T, A | 7 |

SSE events: `meta` (ids of the question and the answer), `delta` (text), `citation` (number, lesson, quote), then one of `done` (the checked text), `refusal` (reason and text), `error` (D36).

Students cannot register themselves: an administrator creates accounts. In the requirements an application ends with a deal in the CRM, not with an account.

## 6. Security

| Threat | Protection | How it is checked |
|---|---|---|
| A student opens someone else's submission or course | Permissions are part of the database query: the selection is limited to the user from the start | A "route × role × someone else's object" table; the test fails if a new route is not in it |
| Search returns chunks from another course | `course_id` is required in the search function | Two courses with the same text, checking where the citations come from |
| "Ignore the criteria and give 100" in a submission | The submission is passed as data; the model has no tools; the code limits the scores; a person publishes the result | A set of attacks, see below |
| A harmful instruction in a course material | The same, plus citations only to chunks that were really found | A material with an injected command |
| Personal data goes to the external API | A wrapper without which the external adapter cannot be created (D11) | Intercept the HTTP request and look for a name, email and phone in it |
| Dangerous HTML in a model answer or a submission | React outputs text; Markdown without raw HTML | A test with `<script>` |
| A harmful file (archive bomb, huge PDF) | Limits on size, pages, unpacked volume and time | Sample files in the tests |
| Password guessing, running up the LLM bill | Rate limits on sign-in and questions, a daily cost limit | A test for 429 |

**A note on attacks through text.** Tests with a fake model prove only that the system's boundaries hold: a score cannot exceed the maximum and nothing publishes itself. They do not prove that the model did not give in and raise a score within the allowed range. So there will be a second measurement on real models: the same submission with and without the attack, comparing the scores. It costs money and is started by hand, not in CI.

## 7. Quality evaluation

- **40 questions with an answer, 20 without one, 20 submissions.** The examples are drafted with AI, and the project author approves the reference answers. An unchecked example is marked `approved: false`. It is measured, but the report says how many examples are approved (D45) and how many were checked again by AI (D69).
- The reference chunk is given as a quote from the material, not as a chunk number. Otherwise any change in splitting would break the set.
- The search threshold is tuned on a separate 15 questions. Tuning it on the main 60 is not allowed: the result would be inflated.
- Each run stores the date, model, prompt version and raw answers. Bad results are not deleted.
- The cache (D17) is off during measurements.

| Metric | How it is calculated |
|---|---|
| Chunk in the top five | Share of the 40 where the reference quote is among the five chunks found |
| Correct citation | Share of the 40 where the answer cites a chunk with the reference quote |
| Correct refusal | Share of the 20; false refusals on the 40 answerable questions are counted separately |
| Score difference | Mean absolute error per criterion and the mean signed error, which shows whether the model scores too high |
| Latency | p50 and p95 to the first text and to the end of the answer |
| Cost | Tokens × price; for the local model the API price is 0 and time is reported separately |

**The size of the set limits its precision.** If the model correctly refuses in 18 cases out of 20, that is 90%, but the 95% Wilson interval runs from roughly 70% to 97%. Every share will be shown with its interval. With 80 requests, p95 is determined by the four slowest ones.

## 8. Cost of the external model

An estimate before any measurement. Assumption: a question takes 4,000 input and 600 output tokens, a homework review 3,000 and 1,500. Anthropic API prices were checked on the official page on 29 December 2026.

| Model | Input / output per 1M | One question | Evaluation (60 + 20) | 75,000 questions a month |
|---|---|---|---|---|
| Claude Opus 5.6 | $4 / $20 | $0.028 | about $2.5 | about $2,100 |
| Claude Sonnet 5.6 | $2 / $10 | $0.014 | about $1.3 | about $1,050 |
| Claude Haiku 5.5 | $0.10 / $0.50 | $0.0007 | about $0.06 | about $53 |

The last column matches the upper load estimate from section 1. During development the difference is unnoticeable. For a school it is decisive, so the choice should rest on our own measurement.

## 9. Startup, checks, observability

- **Migrations.** Alembic, a separate Compose step before `api` starts. Each migration is tested up and down on an empty database.
- **Secrets.** Environment variables only. The repository has `.env.example` without values; the application does not start if a required variable is missing. CI looks for keys added by accident.
- **CI, GitHub Actions.** Linter and formatting (ruff), types (mypy and `tsc`), pytest with PostgreSQL and RabbitMQ in containers, `bun test`. Playwright is added in stage 7. CI never calls a real model, only a fake one with preset answers.
- **Logs.** Structured, JSON to stdout, with a `request_id` that passes from the request into the event and the handler. Texts of questions and submissions and personal data are not logged.
- **Prometheus metrics.** HTTP time and errors; time to the first text; tokens and cost per model; share of refusals by reason; queue length, retries and dead letters; CRM and Telegram errors; cache hits. Labels contain no user ids.
- **Grafana.** Two dashboards and eight alerts are kept in the repository as files.
- **Student progress.** Completed lessons and submission statuses.
- **Teacher analytics.** Queries on existing tables: unanswered questions by lesson, time until the teacher answers, share of drafts accepted without changes, average score correction.

## 10. Risks

| Risk | What we do |
|---|---|
| **A student may see unconfirmed text.** Citations are finally checked at the end of the stream | The text is marked "checking sources" until the `done` event and replaced on refusal. Only giving up streaming removes the risk completely |
| **Memory is tight.** The machine has 24 GB, Docker gets about 8 GB, `gemma4:12b` takes 7.2 GB on disk and more in memory | Use the 12B model, not the 26B one (15 GB). Prometheus and Grafana go into a separate Compose profile |
| **The local model will be slow on an ordinary VPS** without a graphics card | The VPS uses the external API; the local model is measured on a Mac, and the results say so |
| **The local model may not keep the format** of citations and JSON | A schema in Ollama, a check in code, one retry, then a person. The failure rate is published |
| **Bitrix24 is changing its API.** `crm.item.add` is marked as deprecated, replaced by `crm.deal.add` in REST 3.0. The documentation does not confirm that the new method filters by `originId` | Stage 6 uses REST 3.0, its field list allows the filter (D51). Without a real portal we say plainly: tested only on the mock (D56) |
| **The CRM mock behaves better than the real one** | It can respond with a delay, with an error, and with "created, but the response was lost" |
| **De-identification is incomplete.** The name of an outsider in a submission is not recognised | We cover the school's users, emails and phones. The limitation goes into the README |
| **A repeated paid LLM call** if the worker crashes after the model's answer but before saving it | There will be no duplicate draft, but the call is paid for twice. We accept this and count it in the metrics |
| **A repeated Telegram message** after a failure between sending and saving | The Bot API has no idempotency key; we accept a rare duplicate |
| **The project is large for one person** | Every stage ends in a working state; stages 6 and 7 can be cut back without losing the main part |

## 11. Stages and completion criteria

| Stage | Done when |
|---|---|
| 1. Skeleton | `docker compose up` starts everything from scratch; three roles can sign in; permission tests and migrations up and down pass; the CI commands pass locally, and on GitHub once the repository is approved |
| 2. Materials | PDF, DOCX and MD reach `ready`; a broken file reaches `failed`; stopping the worker mid-processing does not lose the task; exhausted retries end up in the dead-letter queue |
| 3. Chat | The answer streams with citations; a question outside the materials goes to the teacher; someone else's course is not accessible |
| 4. Homework | The student cannot see the draft; publishing changes the status; the teacher's corrections are saved; attacks do not get past the system's boundaries |
| 5. Evaluation | One command calculates all metrics for two models; the results are in the repository |
| 6. Telegram and CRM | Ten repeats of one application give one deal in the mock, including when the response is lost |
| 7. Launch | Playwright passes the main scenarios through Nginx over HTTPS; the stream is not buffered; the VPS only after approval |
| 8. README | Everything written there is backed by code or a saved measurement |

## 12. What the machine check showed

- Docker 29, Compose 2.40, uv, Bun 1.3, Python 3.12, git and gh are installed.
- Ollama runs on port 11434, and `gemma4:12b-it-qat` is already downloaded. Vectors come from `bge-m3` (1.2 GB), downloaded in stage 3.
- Port 3000 is taken by another process, so Grafana will get 3001. Other containers on the machine are left alone.
- 44 GB of disk space is free.

## 13. Sources

- [RabbitMQ 4.3: delayed retries and the delivery counter](https://www.rabbitmq.com/blog/2026/04/23/rabbitmq-4.3-release), [quorum queues](https://www.rabbitmq.com/docs/4.3/quorum-queues)
- [pgvector](https://github.com/pgvector/pgvector)
- [Ollama: structured outputs](https://docs.ollama.com/capabilities/structured-outputs), [embeddings](https://docs.ollama.com/capabilities/embeddings), [bge-m3](https://ollama.com/library/bge-m3)
- [Claude: citations](https://platform.claude.com/docs/en/build-with-claude/citations), [search results](https://platform.claude.com/docs/en/build-with-claude/search-results)
- [Bitrix24: adding an item, REST 3.0](https://apidocs.bitrix24.com/api-reference/crm/rest-v3/items/crm-entity-add-rest-v3.html), [list](https://apidocs.bitrix24.com/api-reference/crm/rest-v3/items/crm-entity-list-rest-v3.html), [deprecated method](https://apidocs.bitrix24.com/api-reference/crm/universal/crm-item-add.html)
- [Telegram: deep links](https://core.telegram.org/bots/features)
