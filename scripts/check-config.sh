#!/bin/sh
# Checks the configuration files with the programs that will read them. Needs Docker and .env.
set -eu
cd "$(dirname "$0")/.."
nginx=$(sed -n 's/^FROM \(nginx:.*\)$/\1/p' frontend/Dockerfile)

echo "Compose, on this computer and on a server"
docker compose -f compose.yaml --profile '*' config --quiet
DOMAIN=school.example docker compose -f compose.yaml -f compose.prod.yaml --profile '*' config --quiet

echo "Nginx, http and HTTPS"
set -- --rm --quiet -v "$PWD/infra/nginx/common.conf:/etc/nginx/common.conf:ro" \
  -v "$PWD/infra/nginx/app.conf:/etc/nginx/app.conf:ro" \
  -v "$PWD/infra/nginx/security-headers.conf:/etc/nginx/security-headers.conf:ro" \
  -e NGINX_ENTRYPOINT_QUIET_LOGS=1
docker run "$@" -v "$PWD/infra/nginx/default.conf:/etc/nginx/conf.d/default.conf:ro" "$nginx" nginx -t -q
docker run "$@" -v "$PWD/infra/nginx/https.conf.template:/etc/nginx/templates/default.conf.template:ro" \
  -e DOMAIN=school.example -e ACME_DIRECTORY=https://acme.example/directory --tmpfs /var/lib/acme \
  "$nginx" nginx -t -q -g "load_module modules/ngx_http_acme_module.so;"

echo "Prometheus: settings, alerts and their tests"
docker compose -f compose.yaml run --rm --no-deps --entrypoint sh prometheus -c \
  "promtool check config /etc/prometheus/prometheus.yml && promtool test rules /etc/prometheus/alerts.test.yml"

echo "All configuration files are fine"
