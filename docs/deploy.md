# Deployment to a server

One server, Docker Compose, HTTPS by Nginx itself. The reasons are in the [decision log](decisions.md), D57–D63.

**Status.** There is no server and no domain yet. Everything below was tried on one computer with a test certificate authority ([Pebble](https://github.com/letsencrypt/pebble)). What only a real server can show is listed [at the end](#not-checked-on-a-real-server).

## 1. The server

| | Answers by the external model | Answers by a local model |
|---|---|---|
| Memory | 4 GB with 2 GB of swap, better 8 GB | plus 8 GB for `gemma4:12b-it-qat`, and a graphics card |
| Processors | 2, better 4: they compute the vectors | the same |
| Disk | 40 GB | 50 GB |

Vectors for the search always come from a local model, `bge-m3`. Any Linux with Docker Engine 25 or newer and Compose 2.24.4 or newer, plus `git`, `make` and `python3`. The images exist for both amd64 and arm64.

Where the numbers come from. Memory of the containers on a stand with demo data, without load, in MB:

| api | worker | scheduler | bot | postgres | rabbitmq | redis | web | grafana | prometheus | ollama with `bge-m3` |
|---|---|---|---|---|---|---|---|---|---|---|
| 138 | 123 | 131 | 128 | 41–62 | 87 | 6 | 5–12 | 229–253 | 31–35 | 1,280, peak 1,750 |

Together about 0.7 GB for the application, 0.3 for monitoring, 1.3 for the vectors. The rest is for peaks: four sign-ins at once take 256 MB, reading one file may take up to 1 GB. The limits are in `compose.prod.yaml`. The images take 4 GB, Ollama 6.4 GB more, the model 1.2 GB.

`gemma4:12b-it-qat` took 7.7 GB on a Mac with a graphics processor. It was not tried on a server without one.

**The vectors are slow without a graphics card.** On 4 processors a fragment of 1,200 characters takes 1.7 seconds, a question 0.8. Three consequences:

- A large file takes long: 1,000 fragments are about half an hour (calculated, not measured). After 30 minutes it is shown as failed, although the worker goes on.
- While a file is being processed, a question waits 4 to 6 seconds longer (D67).
- After a restart the first question waits about 9 seconds until the model is loaded.

## 2. Before the first start

1. **Domain.** An `A` record with the address of the server. No `AAAA` record: ports are open for IPv4 only, see D61. Check: `dig +short A school.example` shows the address, `dig +short AAAA school.example` shows nothing.
2. **Firewall.** Open 22, 80 and 443. Port 80 is necessary: Let's Encrypt checks the domain there. Docker bypasses `ufw`, so a published port is open whatever `ufw` says. Here only 80 and 443 are published, and Grafana for the server itself.
3. **Docker** from the [official repository](https://docs.docker.com/engine/install/), not from the packages of the distribution.

## 3. First start

```sh
git clone <address of the repository> ai-curator && cd ai-curator
make env-prod DOMAIN=school.example    # .env with random passwords
nano .env                              # ANTHROPIC_API_KEY, DAILY_COST_LIMIT_USD, BITRIX_WEBHOOK_URL, TELEGRAM_BOT_*
make deploy
```

The copies go to `backups/`. For another folder change `BACKUP_DIR` and create it yourself.

`make deploy` first checks the settings and refuses unsafe ones: demo passwords, a cookie without `Secure`, no HTTPS, the imitation of a model. Then it builds the images on the server, applies the migrations and waits until everything is healthy, including a certificate that browsers trust. By starting it you accept the [terms of Let's Encrypt](https://letsencrypt.org/repository/). The first start also downloads `bge-m3`; until that ends, files wait in the queue and the curator cannot answer. Progress: `docker compose logs -f ollama-model`.

Without `ANTHROPIC_API_KEY`, or after the daily limit, the local model has to answer. The server does not download it by itself: `docker compose exec ollama ollama pull gemma4:12b-it-qat`, and `mem_limit` of `ollama` in `compose.prod.yaml` must become `11g`.

**A rehearsal of the certificate.** Let's Encrypt allows [few failed attempts](https://letsencrypt.org/docs/rate-limits/). If you are not sure about DNS, uncomment `ACME_DIRECTORY` in `.env` first. `make deploy` will end with an unhealthy `web`, because this certificate is not trusted, but `docker compose logs web` shows whether it was issued. Then comment the line out again and forget the test certificate:

```sh
docker compose rm -sf web && docker volume rm ai-curator_acme && make deploy
```

**The first administrator.** The password is asked for and not shown:

```sh
docker compose exec api python -m app.cli create-admin --email you@school.example --name "Имя Фамилия"
```

Everyone else is created on the page of users. Demo users cannot be created on a server.

## 4. Does it work

```sh
docker compose ps                                        # healthy or running, only migrate and ollama-model have ended
curl -i https://school.example/api/health/ready          # 200, {"postgres":"ok","redis":"ok"}
curl -I http://school.example                            # 301 to https://
curl -s -o /dev/null -w '%{http_code}\n' https://school.example/api/metrics    # 404
docker compose exec backup bash /scripts/backup.sh list  # the first copy is already there
```

Then in the browser: sign in, create a course with a lesson, upload a file, wait for "Готово", enrol a student and ask a question. The answer has to appear word by word. `scripts/smoke.py` does the same automatically, but it needs demo users, so it is not for a server.

After the first visit browsers remember for two years that this domain works only over HTTPS. There is no way back to http.

## 5. Update

```sh
make backup
git rev-parse --short HEAD    # write it down
git pull
make env                      # adds new settings, never changes the old ones
make deploy
```

Migrations run by themselves before the new version starts. If one fails, the API does not start, and its message is on the screen. The site does not work while the containers are replaced; how long, was not measured on a server.

**Back to the old version.** If `git diff --stat OLD HEAD -- backend/migrations` is empty, the data has not changed: `git checkout OLD && make deploy`.

Otherwise the old version does not start with the new database ("Can't locate revision"). Return the copy made before the update. **Everything written after it is lost**, but the current state is copied first:

```sh
git checkout OLD
docker compose build
make restore FROM=2026-12-29T03-00-00Z
```

## 6. Backups

A copy is made once a day by the container `backup`, and at any time by `make backup`. It holds the database and the uploaded files. The last `BACKUP_KEEP` copies stay, 7 by default. If the last copy is older than 25 hours, `docker compose ps` shows `backup` as unhealthy.

```sh
docker compose run --rm backup list
make restore FROM=2026-12-29T03-00-00Z
```

Before a restore the checksums are compared, a copy of the current state is made, and the copy is unpacked next to the current data. A damaged copy changes nothing. The site does not work during the restore. If it was interrupted, run it again.

**The copies are on the same disk.** They do not help if the server is lost. Take them to another computer, for example every night from there:

```sh
rsync -a server:ai-curator/backups/ ./curator-backups/
```

They are not encrypted and contain names, email addresses and questions of students. `.env` is not in them: keep the passwords and the key separately.

On a new server: steps 2 and 3, put the copy into `backups/`, then `make restore FROM=...`. This also works when the school is still empty.

## 7. Logs and metrics

```sh
make logs                      # api, worker, scheduler, bot, migrate
docker compose logs -f web     # requests and certificates
docker compose logs --since 1h | grep <request id>
```

One JSON line per event, at most 50 MB per container. The request id is in the header `X-Request-ID` of every answer of the API, in the log of Nginx and in the log of the API. The logs have no texts of questions, but the log of Nginx has IP addresses.

Grafana is not open to the internet. From your own computer:

```sh
ssh -L 3001:127.0.0.1:3001 server    # then http://localhost:3001, user admin, GRAFANA_PASSWORD
```

- "Состояние системы": alerts, processes, disk, certificate, requests, queues, memory.
- "Куратор": answers and refusals, waiting time, cost, tokens, cache.

**Nobody receives a message about an alert.** They are only visible in Grafana, so look there once a day. `GRAFANA_PASSWORD` works only for the first start. Later: `docker compose exec grafana grafana cli admin reset-admin-password NEW`.

## 8. When something is wrong

| What you see | What to do |
|---|---|
| `web` is unhealthy after the first start | `docker compose logs web`. Usually DNS has another address or port 80 is closed |
| "Certificate" is red in Grafana, or fewer than 7 days are left | The same. Nginx repeats the attempts by itself |
| Files stay "В очереди" | `docker compose ps`, `docker compose logs worker ollama` |
| "Есть невыполненные задачи" | `docker compose logs worker`, the reason is there. After the cause is gone, the teacher presses "Повторить" at the file. The alert stays for 14 days or until you empty the queue that it names: `docker compose exec rabbitmq rabbitmqctl purge_queue materials.process.dead`. Nothing is lost by this, the state of every task is in the database |
| The curator passes every question to the teacher | "Почему вопрос ушёл преподавателю" in Grafana |
| The disk is full | `docker image ls`: old versions stay after updates |

## Not checked on a real server

- A certificate from the real Let's Encrypt and its renewal. Checked with Pebble: the first certificate, the redirect, a renewal without a restart, all eight browser scenarios over HTTPS.
- Work on amd64: everything was run on arm64.
- The download of `bge-m3` by the container. A small model was downloaded the same way, and `bge-m3` itself was run in the container from the files of this computer.
- Memory and speed under load, the time of an update, a building on 2 processors and 4 GB.
- The firewall and the real IP addresses of visitors in the limits.
- A real key of the external model.
