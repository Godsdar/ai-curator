# Decision log

Format: decision, options, why it was chosen, what is bad about it. All entries dated 28 December 2026 (stage 0) are preliminary. If the check at the stated stage shows otherwise, the entry is not erased: a new one is added below.

## D1. One codebase, several processes

- **Decision.** A modular monolith: one package and one image, with separate `api`, `worker`, `scheduler` and `bot` processes.
- **Options.** Microservices; one process with FastAPI background tasks.
- **Why.** A load of about 0.1 requests per second does not justify microservices. FastAPI background tasks live in memory and are lost on restart.
- **Downsides.** The shared database ties the modules together, and the boundaries rest on discipline and an import test.

## D2. Events go through an outbox table

- **Decision.** The event is written to PostgreSQL in the same transaction as the data. `scheduler` publishes it to RabbitMQ with confirmation from the broker.
- **Options.** Publish directly from the request handler.
- **Why.** The database and the broker have no shared transaction. If the process crashes between saving and publishing, the file stays "queued" forever.
- **Downsides.** An extra table and a small delay. An event may be sent twice, so handlers must be idempotent.
- **Check.** Stage 2: kill the process between saving and publishing.

## D3. RabbitMQ's built-in delayed retries

- **Decision.** RabbitMQ 4.4, quorum queues, `x-delayed-retry-type=failed`, a delivery limit of 5, then the dead-letter queue.
- **Options.** The classic "waiting queue with a TTL"; the delayed message plugin; Celery.
- **Why.** The delay has been built in since version 4.3, and the documentation recommends it over the TTL scheme. Celery would hide exactly what I need to be able to explain.
- **Downsides.** Tied to version 4.3 and later. The delay grows linearly, not exponentially.
- **Trap.** According to the table in the release notes, `basic.nack` does not increase the failure counter, while `basic.reject` does. With `nack` the delivery limit never triggers and a broken message goes round in circles.
- **Check.** Done in stage 2 on RabbitMQ 4.4.2. With `reject` a message was delivered 4 times with a limit of 3, so the limit counts repeats, not attempts, and then it moved to the dead-letter queue. With `nack` it came back 5,361 times in 6 seconds and never left. On the full stack with the real pauses, five attempts came 30, 60, 90 and 120 seconds apart.
- **Side effect.** The pause also applies when a worker is killed: its file waits about 30 seconds before another attempt.

## D4. A session in a cookie, not a JWT

- **Decision.** A random token in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie. The database holds only its hash. `Origin` is checked for requests that change data.
- **Options.** A JWT in `localStorage`; a pair of access and refresh tokens.
- **Why.** A session can be revoked at once, for example when a student is blocked. A script on the page cannot read the cookie. There is one client, so the advantages of a JWT are not needed.
- **Downsides.** A database query on every request. Protection against CSRF is needed.

## D5. Permissions in the database query, someone else's object returns 404

- **Decision.** Data access functions take the current user and limit the selection from the start.
- **Options.** Check the role at the route; Row Level Security in PostgreSQL.
- **Why.** Checking the role is not enough: a student may open a submission, but not someone else's. RLS is more reliable but requires passing the user into every pooled connection and makes debugging harder.
- **Downsides.** A new query can be written that bypasses this. The safety net is a test that compares the list of routes with the permission table.

## D6. Hybrid search, exact scan instead of a vector index

- **Decision.** Vector search and full-text search (`russian`) each return 20 chunks independently, and the lists are merged by rank (Reciprocal Rank Fusion). No HNSW index at the start.
- **Options.** Vectors only; a weighted sum of scores; HNSW from the start; a separate vector database.
- **Why.** Vectors understand paraphrasing, full-text search catches exact terms such as `LEFT JOIN`. The two searches score on different scales, but ranks are comparable. A course has thousands of chunks, not millions: an exact scan within a course never misses the nearest chunks, while an approximate index can.
- **Downsides.** Time grows linearly with the size of the course. Merging by rank loses the strength of a match, so the refusal threshold uses cosine similarity.
- **Check.** Stage 3: a measurement on 10,000 chunks. HNSW is added if a search takes longer than 100 ms.

## D7. A local model always computes the vectors

- **Decision.** `bge-m3` through Ollama, whichever model writes the answers.
- **Options.** Vectors from the external provider; a separate vector model for each provider.
- **Why.** Vectors from different models cannot be compared: changing the model means recomputing all materials. This way switching the chat model stays instant, and comparing models stays fair because the search is the same for both. Anthropic has no vector model of its own.
- **Downsides.** Ollama is needed even with the external API, including on the VPS. Quality in Russian will be measured, not taken on trust.
- **Check.** Stage 2: 1024 dimensions. Stage 5: the chunk is in the top five.

## D8. Citations as [1] markers, not the API's built-in citations

- **Decision.** Both models get numbered chunks and place markers. The server accepts only the numbers it sent.
- **Options.** Claude's built-in citations.
- **Why.** Ollama has no equivalent, so we would have to keep two paths with different errors. One format means one parser, one set of tests and a comparable measurement.
- **Downsides.** We lose the API's guarantee that a citation points to existing text and check this ourselves. A valid number does not mean the chunk supports the sentence: only the evaluation set measures that.

## D9. Three reasons to refuse

- **Decision.** Refuse if the best chunk's similarity is below the threshold, if the model returned the agreed "no answer" sign, or if the finished answer has no valid citations.
- **Options.** Only an instruction in the prompt; only a threshold.
- **Why.** The threshold is cheap but crude: a similar topic is not yet an answer. The model is more precise but sometimes wrong. The third check does not depend on the model.
- **Downsides.** There will be false refusals. The third check happens at the end of the stream, when the student has already seen part of the text.

## D10. The model suggests scores, the code does the maths

- **Decision.** The response follows a JSON schema. The code checks the criteria, the range and the quote, and adds up the total. The draft and the teacher's decision are in different tables.
- **Options.** One record that gets overwritten; a total from the model.
- **Why.** A schema guarantees the form, not the meaning. Overwriting would destroy the data needed for quality evaluation.
- **Downsides.** A word-for-word check rejects a quote in which a typo was corrected. Such a quote is not deleted but marked for the teacher.

## D11. De-identification by known names

- **Decision.** Before the external API, emails, phones and usernames are replaced by pattern, and the names of the school's users are replaced from a list in the database, in all grammatical cases. The placeholders are swapped back in the response.
- **Options.** A named entity recognition (NER) model; asking the LLM not to remember the data.
- **Why.** NER would also replace Pushkin in an essay and Codd in a lesson about databases. The names that matter are the students', and we know them.
- **Downsides.** The name of an outsider stays. A surname that matches an ordinary word causes an unnecessary replacement.
- **Also.** Claude Opus 5.6 requires Anthropic to retain data for 30 days. A real school would have to agree to this.

## D12. Protection against duplicates in the CRM

- **Decision.** Three levels: an idempotency key from the form, one open application per course and email, and a search for a deal by `originId` before creating one, under a row lock.
- **Options.** Only a local "sent" mark.
- **Why.** Bitrix24 may have created the deal while the response was lost. A local mark knows nothing about that. The documentation does not say that `originId` is unique, so we cannot rely on it.
- **Downsides.** An extra request. If a deal appears in search with a delay, a narrow window for a duplicate remains.
- **Check.** Stage 6: the mock creates a deal and drops the response.

## D13. The database stores reminders, not the broker

- **Decision.** Once a minute `scheduler` picks the reminders that are due from PostgreSQL.
- **Options.** Delayed messages in RabbitMQ 4.4; a separate scheduler service.
- **Why.** A deadline may be moved. A row in the database can be changed, a message already sent to the broker cannot.
- **Downsides.** Accurate to a minute, with constant light polling.

## D14. Files on disk behind an interface

- **Decision.** A Docker volume shared by `api` and `worker`.
- **Options.** MinIO or S3; storing files in PostgreSQL.
- **Why.** There is one server and no object storage in the stack. Files in the database bloat the backups.
- **Downsides.** It will not work on two servers, and the volume has to be backed up separately from the database.

## D15. Ollama on the host, not in a container

- **Decision.** Containers call `host.docker.internal:11434`. On the VPS Ollama runs in Compose in a separate profile, only for vectors.
- **Options.** Ollama in Compose everywhere.
- **Why.** Docker on macOS gives containers no access to the GPU, so the model would run on the CPU.
- **Downsides.** Running on a Mac requires Ollama to be installed, a step outside `docker compose up`.

## D16. What was added beyond the required stack

No new services, only libraries and tools:

| Library | What it solves |
|---|---|
| uv | Exact versions of Python dependencies |
| asyncpg, redis, aio-pika | Async clients for PostgreSQL, Redis and RabbitMQ |
| argon2-cffi | Password hashing |
| pypdf, python-docx, markdown-it-py | Text extraction. PyMuPDF is faster but has an AGPL licence |
| pymorphy3 | Grammatical cases of names for de-identification |
| anthropic, httpx | The external LLM and other HTTP requests |
| prometheus-client | Metrics |
| testcontainers | PostgreSQL and RabbitMQ in tests |
| React Router | Page addresses |
| email-validator | Email format check |
| react-markdown, remark-gfm | Lesson text with tables. HTML in it stays text, dangerous links are removed |
| cryptography | PDF files encrypted with AES: many open without a password and only restrict printing |
| happy-dom, Testing Library | Interface tests in `bun test` |
| Golos Text, Literata | Fonts with Cyrillic, kept in the project: no requests to Google |
| gitleaks (CI only) | Finds keys added by accident |

The frontend is built with Bun, without Vite. The downside: fewer ready-made examples.

## D17. What exactly Redis caches

- **Decision.** Question vectors, finished answers to an identical first question in a course, and rate-limit counters. The answer key includes the course, the version of the materials, the model and the prompt version.
- **Options.** Cache answers to similar questions; do without Redis.
- **Why.** Repeated questions are part of the problem itself. The version of the materials in the key prevents showing an outdated answer. Similar questions are not cached: "how does A differ from B" and "how does B differ from C" are close, but the answers differ.
- **Downsides.** There may be few exact repeats, and then it helps very little. A metric will show the hit rate.
- **On failure.** A running system works without Redis: the cache is skipped and rate limits are temporarily off. Compose still waits for Redis at startup. The daily cost limit is counted in PostgreSQL and stays.

# Stage 1 (28 December 2026)

## D18. RabbitMQ arrives in stage 2, not in the skeleton

- **Decision.** For now Compose has PostgreSQL, Redis, `api`, Nginx and a one-off migration container.
- **Options.** Start everything on the required list at once.
- **Why.** Nothing uses the queue yet. A service without code takes memory and makes things look more finished than they are.
- **Downsides.** The set of Compose services will change, which matters when comparing stages.

## D19. A sign-in attempt is counted before the password check

- **Decision.** The counter goes up first, and a successful sign-in takes it back. There are two keys: "email + IP" (5 per 15 minutes) and "IP" (100). A refused attempt is taken back too: it never reached the password check.
- **Options.** Read the counter, check the password, increase on failure. The first version worked this way.
- **Why.** In the first version a hundred simultaneous requests all saw zero and all got through. The test sends 20 parallel requests: exactly 5 reach the password check.
- **Why not by email alone.** Then anyone could lock another person out by entering a wrong password.
- **What testing changed.** With a limit of 30 per IP and refused attempts still counted, one student with a wrong password locked out everyone behind the same address, and so did a class of 40 signing in at once. Now 40 people sign in together three times in a row.
- **Downsides.** It does not stop guessing from thousands of different IPs. Behind one shared address, 100 real mistakes in 15 minutes still lock everyone out. If Redis fails, there is no limit.

## D20. Row locks protect the last administrator

- **Decision.** Before rights are taken away, the rows of all active administrators are locked in the same order, and only then counted.
- **Options.** A plain `count > 1` check; the SERIALIZABLE isolation level.
- **Why.** Two administrators demoting each other at the same moment would both see "there are two of us". Locking in the same order rules out a deadlock.
- **Downsides.** An extra query. SERIALIZABLE would protect more broadly, but transactions would have to be retried throughout the code.

## D21. Tests on real PostgreSQL and Redis

- **Decision.** Containers for the duration of the run, the schema from migrations, tables cleared before each test.
- **Options.** SQLite in memory; a shared transaction with a rollback.
- **Why.** SQLite does not handle `FOR UPDATE` and `lower()` in a unique index the way PostgreSQL does. Rolling back a shared transaction would hide errors in simultaneous requests: they need real commits.
- **Downsides.** Docker is required, and a run takes about 9 seconds instead of a fraction of a second.

## D22. The role is stored as text with a check, not as an ENUM

- **Decision.** `VARCHAR` and a `CHECK` with the list of roles.
- **Options.** A PostgreSQL ENUM type; a separate table of roles.
- **Why.** A value cannot be removed from an ENUM, and rolling back a migration has to work. A table of roles makes sense when permissions are configurable, but we have three roles and they are in the code.
- **Downsides.** Changing the list recreates the constraint and checks the whole table.

## D23. The user is read again after the password check

- **Decision.** Before a session is created, the row is read again with `FOR SHARE`: the password hash must be the one that was checked, and the user must be active.
- **Options.** Trust the first read; hold a lock on the row during the whole check.
- **Why.** Argon2 takes tens of milliseconds. If an administrator changed the password in that time, all sessions were revoked, and then the sign-in with the old password created a new one. It would have lived for 14 days. Testing reproduced this with ordinary parallel requests.
- **Why not one long lock.** Anyone could hold another person's row by sending wrong passwords.
- **Downsides.** One more query per successful sign-in.

## D24. A dependency that hangs is treated as one that is down

- **Decision.** 3 seconds to connect to PostgreSQL, 10 for a query, 3 for Nginx to reach the API. The answer is a 503 in the usual error format, with one line in the log instead of a traceback. Migrations have no time limit on queries.
- **Options.** Default settings.
- **Why.** With the defaults a paused database held every request for 60 seconds until Nginx gave up, and the API could not stop cleanly.
- **Downsides.** A legitimate query longer than 10 seconds fails. The worker has the same limit; the largest file so far, 3,300 fragments, is saved well within it.

## D25. The page stays in memory when the session ends

- **Decision.** The sign-in form covers the page, and the page is kept hidden. The same person returns to an unfinished form. Another person gets a new page.
- **Options.** Drop the page; save a draft in `localStorage`.
- **Why.** Losing a filled-in form is bad now and will be worse with homework in stage 4. `localStorage` would leave personal data on a shared computer after the browser is closed.
- **Downsides.** Until someone signs in or closes the tab, the data is in the memory of the browser, and developer tools can show it. Pressing "Sign out" removes the page.

# Stage 2 (28 December 2026)

## D26. The upload is the file itself, not a form

- **Decision.** The request body is the file, its name is in the `Content-Disposition` header. The API checks permissions, returns the database connection, and only then reads the body, counting bytes and the checksum on the way to disk.
- **Options.** `multipart/form-data`; a direct upload to S3-like storage.
- **Why.** With a form, FastAPI reads the whole file before the handler starts, so an outsider could make the server store 20 MB before being refused. It also needs one more library. The type is decided by content, because the name and `Content-Type` come from the user.
- **Downsides.** A plain HTML form cannot send such a request, only a script. One file per request.
- **Behind Nginx.** Nginx still receives the whole file before the API sees the request. That is on purpose: a slow client occupies Nginx, not the application.

## D27. Files are read in a separate process

- **Decision.** The worker starts a child process for each file. It gets 60 seconds, 1 GB of memory, no passwords in its environment, and a volume that is read only. Limits: 1,000 pages, 3 million characters, 10,000 fragments, 200 MB unpacked, 200 characters per heading.
- **Options.** Read the file inside the worker; run a separate container for each file.
- **Why.** A PDF is untrusted input, and the libraries that read it are large. A file that hangs or eats the memory now ends with an error on that file, not with a dead worker. A Python thread cannot be stopped by a timeout, a process can.
- **An empty environment was not enough.** The child runs as the same user, so it could read the worker's passwords from `/proc/<pid>/environ`. The worker now forbids that with `prctl(PR_SET_DUMPABLE, 0)`; in the container the child gets `PermissionError`.
- **Why headings and fragments have limits.** Every fragment repeats the headings above it. A 110 KB file with one huge heading took the worker to 956 MB. After the limit, a similar file peaked at 93 MB.
- **Downsides.** About 0.2 seconds per file, almost all of it the start of the process (measured in the container). The child process still has network access and could read the other files in the volume. The memory limit works on Linux, not on macOS.

## D28. No table of processed events yet

- **Decision.** Processing a file twice gives the same result: the row is locked, all fragments are replaced in one transaction, and an event for a finished or deleted file does nothing. The only exception is a file that the scheduler gave up on (D29): its late event is handled as usual. `processed_events` from the plan is not created.
- **Options.** Store the id of every handled event.
- **Why.** The table would protect against a repeat, but here a repeat is harmless. It becomes necessary when an action cannot be undone, such as a message in Telegram or a deal in the CRM, so it moves to stage 6.
- **Downsides.** A repeat costs the time of reading the file again.

## D29. The scheduler looks for stuck files

- **Decision.** Once a minute: a file that has been processing for over 30 minutes becomes failed, and the teacher can retry it. A file that has been waiting for over 20 minutes gets a new event.
- **Options.** Trust the queue.
- **Why.** The queue and the database are two systems. If the broker loses its disk, or a worker is killed on its last attempt, nothing else would ever change the status, and the teacher would wait forever. A database outage longer than all five attempts has the same effect: the message goes to the dead letters, and the status stays "queued".
- **Downsides.** Both times are guesses. An extra event is possible, D28 makes it safe.

## D30. Vectors move to stage 3

- **Decision.** Stage 2 stores text fragments with their headings and pages. The vector column, the `bge-m3` model and the full-text index arrive together with the search.
- **Options.** Compute vectors now, as the plan said.
- **Why.** Nothing reads them yet, so an error in them would go unnoticed. The model is a 1.2 GB download, and that needs a separate approval.
- **Downsides.** Files uploaded now will have to be processed again in stage 3.

## D31. What was left out of the plan for courses

- **Decision.** No `slug`, no enrolment status, no index version yet. Lessons cannot be reordered or deleted, only hidden. Students do not see the files, only lesson texts.
- **Why.** Nothing uses these fields. The index version comes in stage 3 with the cache that needs it.
- **Added beyond the plan.** `GET /courses/{id}/people` and a search in the list of users: without them an administrator cannot enrol anyone from the interface.
- **Downsides.** A lesson created by mistake stays in the list as a draft.

## D32. The type check in the API does not open archives

- **Decision.** The API looks for the name `word/document` in the bytes of a DOCX and does not read the list of files. Text is checked in pieces of 64 KB. The worker opens the file properly later.
- **Options.** `zipfile` in the API; no check of the content before the queue.
- **Why.** A 20 MB archive can list 400,000 files. Ten such uploads at once took the API to 1,318 MB and slowed the health check to 1.06 seconds. Now the same test peaks at 285 MB and 0.02 seconds.
- **Downsides.** An archive that only contains these bytes passes the check. The worker then marks it as a broken file.

# Stage 7, operations (29 December 2026)

## D57. Metrics have their own port, one process per container

- **Decision.** `api`, `worker` and `scheduler` each open port 9000 with nothing but metrics. The port is not published, and Nginx does not know it. One uvicorn process per container; more capacity means more containers (`--scale api=3`), and Prometheus finds them through the DNS of Docker.
- **Options.** `/metrics` in the API, closed by a rule in Nginx; several uvicorn workers with the multiprocess mode of `prometheus-client`.
- **Why.** A rule in Nginx can be forgotten when the file changes, a port that nobody can reach cannot. The multiprocess mode needs a shared folder that must be cleaned at every start, and it loses some kinds of metrics. A copy of a container is a simpler unit: it has its own memory limit and its own line on the chart.
- **Downsides.** Whoever gets into the network of the containers can read the metrics without a password. They have no personal data.
- **Check.** `scripts/smoke.py` asks for `/metrics` in four ways from the outside.

## D58. What is counted, and where

- **Decision.** Each metric lives next to the code it describes. Labels are only values from the code and the settings: the template of a route, a topic, a model, a reason of a refusal. An answer is counted when its row in the database changes for the last time. Queue depth comes from the plugin of RabbitMQ, the numbers of the outbox and today's cost from the scheduler.
- **Options.** One module with all metrics; exporters for PostgreSQL, Redis and the host; labels with a course or a user.
- **Why.** A label with an id creates a new row for every person and keeps it for a month, and it is personal data. A method of HTTP is a word chosen by the client, so unknown ones become `other`. The cost is read from the database, because counters start from zero after a restart and the limit does not.
- **Downsides.** No metrics of PostgreSQL itself and of the host, apart from free disk, which RabbitMQ reports. Nobody can see one course on its own.

## D59. Prometheus and Grafana as a profile, alerts without messages

- **Decision.** `COMPOSE_PROFILES=monitoring` starts Prometheus 3.13 (long-term support) and Grafana 13.4 with two dashboards and eight alerts from the repository. Grafana listens on 127.0.0.1:3001 only. Metrics are kept for 30 days or 1 GB.
- **Options.** Always on; a paid cloud; Alertmanager with messages.
- **Why.** They take about 300 MB, and nobody needs them for development. Every alert is something a person can act on, and each one has a test in `alerts.test.yml`. That test found a mistake: two dead processes looked like one.
- **Downsides.** Nobody receives a message, someone has to look. Messages need an address or a bot, and that is a question for the owner. If the whole server is down, nothing here notices it: that takes a check from the outside. The image of Grafana takes 1.9 GB, the slim one cannot read Prometheus without a download.

## D60. Nginx asks for the certificate itself

- **Decision.** The official ACME module of Nginx, which is already in the image `nginx:1.30-alpine`. It gets the certificate over port 80, stores it in a volume and renews it without a restart. TLS 1.2 and 1.3 by the "intermediate" profile of Mozilla, HTTP/2, HSTS for two years without subdomains.
- **Options.** certbot in a second container; Caddy or Traefik in front of or instead of Nginx.
- **Why.** certbot needs a shared folder, a schedule, a signal to Nginx, and a temporary certificate for the very first start. Every one of these is a known way to end up with an expired certificate. Nginx is a requirement, so Caddy would be a second proxy.
- **Downsides.** The module is young (0.4), and there is less experience with it. If it breaks, certbot can put its files in the same place. Let's Encrypt no longer sends warnings about expiry, so the scheduler measures the certificate, and there is an alert at seven days.
- **Check.** With Pebble, a test authority: issued at the first start, a certificate for four minutes was replaced after about two, without a restart. The real Let's Encrypt was not tried.

## D61. A server is the same Compose file plus one more

- **Decision.** `compose.prod.yaml` holds only what differs: HTTPS, no root where possible, read-only file systems, no capabilities, limits of memory and processes, rotation of logs, daily copies. `.env` names both files, so all commands stay the same. Images are built on the server. `make deploy` starts with `scripts/check-prod.py`, which refuses unsafe settings.
- **Options.** A separate full file; Kubernetes; images from a registry.
- **Why.** Two full files drift apart. A registry means publishing the images or paying for a private one. The checks are a script and not a list in a document, because a list is not read on the third update.
- **Only IPv4.** For visitors with IPv6 Docker shows its own address instead of theirs. They would share one limit of wrong passwords, and one attacker would lock out everybody. So the domain must not have an `AAAA` record.
- **Ollama.** As D15 says, in a container on a server, for the vectors. Without a graphics card a question takes 0.8 seconds, a fragment 1.7. The model is never unloaded.
- **Downsides.** Building takes memory and time on the server. The site does not work for a moment during an update. The container `backup` works as root with three capabilities: it has to read and return files of other owners. CI checks this file only for mistakes in the settings, it does not start it.

## D62. Backups are plain files, a restore is a rename

- **Decision.** `pg_dump` and `tar` with checksums, in the image of the database. The database is copied first, then the files. A restore unpacks everything next to the current data and swaps the databases by renaming. Before it, the current state is copied too.
- **Options.** A copy of the volumes; continuous archiving with WAL-G or pgBackRest; `pg_restore --clean` over the working database.
- **Why.** A copy of the volume of a running database is broken, and it cannot be read by another version. Continuous archiving would lose minutes instead of a day, but it needs a storage and an owner who understands it. `--clean` over the working database leaves half of it if the copy is bad.
- **Why the database goes first.** A file uploaded in between is then an extra file. The other way round it would be a lost one.
- **Downsides.** Up to a day of work can be lost. The copies are on the same disk and not encrypted: taking them away is a manual step in `docs/deploy.md`. During a restore there are two databases, so the disk needs that much space.
- **Check.** The volumes were deleted and restored: the checksums of 16 tables and of all files are the same. An update with a migration that deletes a table was taken back the same way. CI repeats the first of these on every pull request.

## D63. Nginx limits only the sign-in

- **Decision.** Two sign-ins a second from one address, with a reserve of 150. The chat has no limit in Nginx.
- **Options.** A limit for all requests; none at all.
- **Why.** The API counts wrong passwords precisely, but in Redis, and D17 lets it work without Redis. Each attempt costs 64 MB and tens of milliseconds of Argon2. The limit in Nginx stands before all that. The reserve is for a class that signs in from one address at the start of a lesson.
- **Why not the chat.** The API already allows 30 questions an hour per student, and the money is limited in PostgreSQL. A limit by address would stop a whole class because of one student.
- **Downsides.** It does not help against an attack from many addresses.
- **Check.** 200 sign-ins at once from one address: 153 reached the API, 47 got a 429 in the usual format.
