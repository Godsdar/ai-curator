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

# Stage 6 (29 December 2026)

There is no Bitrix24 portal and no Telegram bot in this project. Everything below was checked only against the imitations in `backend/mocks/`, which were written from the documentation. D56 lists what that leaves open.

## D50. Secrets of the integrations live in two processes

- **Decision.** The webhook address is in the environment of `worker` only, the bot token in `worker` and `bot`. The API gets two facts instead: whether the CRM is connected and the name of the bot. Compose derives them from the same variables.
- **Options.** One set of settings for all processes; an encrypted secret in the database that an administrator can edit.
- **Why.** The API is the process that talks to strangers, and it needs neither secret. An editable secret would need a key, which is again a secret in the environment.
- **What leaked at first.** `httpx` writes the full address of every request to the log at the `INFO` level, and both secrets are parts of an address. Its logger is now raised to `WARNING`, our errors carry a code and not the address, and tests search the log for both secrets.
- **Downsides.** Connecting a CRM means editing `.env` and restarting. Compose cannot demand the name of the bot only when there is a token, so a forgotten name hides the feature and is reported in the log of `bot`.

## D51. Bitrix24: REST 3.0, with one method from the previous version

- **Decision.** Deals and contacts go through `crm.deal.list`, `crm.deal.add` and `crm.contact.add` of [REST 3.0](https://apidocs.bitrix24.com/api-reference/rest-v3.html). A person is searched by email, then by phone, with `crm.duplicate.findbycomm` of the previous version, because 3.0 has no such method.
- **Options.** Only the previous version; the universal `crm.item.*`.
- **Why.** The documentation marks the old `crm.deal.*`, `crm.contact.*` and `crm.item.*` as deprecated in favour of 3.0. It also lists `originId` among the [fields a deal can be filtered by](https://apidocs.bitrix24.com/api-reference/crm/rest-v3/items/fields-deal.html), which closes the question from the plan on paper.
- **Two protections against a second deal.** First the search by our own number, under a row lock. Second, the documented `Idempotency-Key` header, equal to the application number: for 24 hours a repeat returns the first answer. The documentation says that two simultaneous requests with one key may both run, so the key alone is not enough.
- **Timeout.** We wait 65 seconds. Bitrix24 [stops a request after 60](https://apidocs.bitrix24.com/limits.html). If we gave up earlier, a deal could appear after our next search.
- **Pace.** Half a second between requests. The documented limit drains by two requests a second, so `QUERY_LIMIT_EXCEEDED` can only come from the school's other integrations. It is a temporary error.
- **Errors.** Temporary: limits, 5xx, no answer, an answer we do not understand. The queue repeats them. Permanent: a wrong webhook, missing rights, wrong settings, refused fields. They stop at once with a code that the interface explains. Names come from the [table of errors](https://apidocs.bitrix24.com/error-codes.html).
- **A form is a text from a stranger.** An existing contact is never changed: anyone can type someone else's email. Square brackets are replaced in the comment, because [comments of a deal](https://apidocs.bitrix24.com/api-reference/crm/rest-v3/items/fields-deal.html) support BB codes and could show a disguised link to a manager.
- **Downsides.** The search returns only deals that the owner of the webhook may see. Without that right, or if the search lags by more than 24 hours, a second deal is possible. With two workers one new person who applies for two courses at once can get two contacts.

## D52. A repeated application looks the same as the first one

- **Decision.** The answer is always an empty 204. A partial unique index allows one open application per course and email. An application is closed when its deal is over 30 days old and the same person applies again.
- **Options.** "You have already applied"; one application forever.
- **Why.** Such an answer would tell a stranger who is interested in which course. Someone who comes back in half a year is a new deal, not a double click.
- **The same key with another person or course** gets 409. Saying "accepted" there would lose an application.
- **Personal data.** The queue carries only the number of the application. The log has no names, emails or phones, and neither do the error texts of the CRM, which may repeat them.
- **Downsides.** A person who corrects a typo in the phone and sends the form again changes nothing: the first phone stays. 30 applications per hour from one address may be too few for an open day at a school. Old applications are not deleted, and the text of the consent has not been seen by a lawyer.

## D53. A lock during the call, and still no table of processed events

- **Decision.** The handlers of `crm.create_deal` and `notifications.send` lock their row, call the outside system, save the new status and only then commit. `processed_events` from the plan is not created, although D28 expected it here.
- **Options.** Store the id of every handled event; mark the row "sending" and commit before the call.
- **Why.** Such a record would be committed at the same moment as the status, so it closes exactly the same window and nothing more. The status also covers what the table does not: two different events about one row, which the scheduler creates on purpose (D29). A mark before the call needs someone who removes it after a crash. A lock disappears by itself.
- **When the table would be needed.** For a handler that changes data without a row of its own to look at, such as a counter.
- **Downsides.** One database connection per topic is held during a slow call. That is acceptable in the worker, which takes one message at a time, and is not done in the API. A repeated form does not wait for the lock, a test checks it.

## D54. The bot asks Telegram for messages

- **Decision.** Long polling in a separate process. The address contains a random token of 32 bytes, the database holds its SHA-256 hash for 15 minutes. It works once, and only the latest one works. One account has one chat, and one chat has one account.
- **Options.** A webhook; signing in through Telegram.
- **Why.** A webhook needs a public HTTPS address, and polling works on any computer. `getUpdates` keeps a message until a higher `offset` confirms it, so the bot confirms only what it has handled: a stopped database does not lose `/start`.
- **A chat of another account** is refused with advice to send `/stop`. Silently moving it would let a borrowed phone take over the notifications.
- **Groups are ignored.** Everyone in a group would read what a teacher answers to one student.
- **Downsides.** Only one `bot` process may run. A person who forwards the address within 15 minutes gives the notifications away; the first message of the bot tells how to disconnect.

## D55. A notification is sent at least once

- **Decision.** `notify()` saves a row together with its cause. Once a minute the scheduler puts due rows into the queue, the worker sends them. The text is plain, without `parse_mode`, so markup from a student or a teacher stays a text. At most 200 characters of an answer leave the school, the rest is behind the link.
- **The window that remains.** If the worker dies, or the answer of Telegram is lost, after the message was taken and before the status was saved, the student gets it twice. [`sendMessage`](https://core.telegram.org/bots/api#sendmessage) has no key against repeats. The other choice is to lose the message, and a repeat is better.
- **429.** The row returns to the scheduler for the time in `retry_after`, and the client sends nothing to anyone until then.
- **403.** The person has blocked the bot: the link is removed and the message is skipped.
- **Nobody to send to.** Without a linked chat the row is marked as skipped. Kept rows would arrive all at once on the day of connecting. A reminder that is late for its deadline is skipped too.
- **Downsides.** Up to a minute of delay. A message waiting between attempts of the queue does not overtake or wait for others, so the order is not guaranteed. All three kinds are on or off together.

## D56. What the imitations cannot prove

- **Bitrix24.** Whether a new deal is found by `originId` at once; how phones are compared (we search for three usual spellings); the exact answer when nothing is found; which codes come for missing rights; that a real portal accepts our contact with an email and a phone in one request.
- **Telegram.** The [documentation](https://core.telegram.org/bots/api) describes `retry_after`, but not the codes 400, 401, 403 and 409. Their meaning here is common practice.
- **Decision.** The code treats what it does not recognise carefully: an unknown refusal of the CRM stops and is shown to the administrator, an unknown answer is repeated.
- **Check.** A free portal or a test bot. The first things to look at are `crm.deal.list` right after `crm.deal.add`, and a phone typed as 8 900.
