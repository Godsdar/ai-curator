#!/usr/bin/env bash
# Copies of the database and the uploaded files. Runs in the "backup" container.
#   once            make a copy and delete the oldest ones above BACKUP_KEEP
#   daily           make a copy whenever the newest one is a day old
#   restore NAME    replace everything with a copy
#   list            show the copies
set -euo pipefail
shopt -s nullglob
umask 077
cd /backups
export PGOPTIONS='--client-min-messages=warning'

DAY=86400
COPIES='20[0-9][0-9]-*Z'

# Two copies at once would write to the same folder.
lock() {
  exec 9< .
  flock 9
}

copy() {
  local name
  name=$(date -u +%Y-%m-%dT%H-%M-%SZ)
  rm -rf .unfinished
  mkdir .unfinished
  # The database goes first: every file it knows about is already on the disk.
  pg_dump --dbname=curator --format=custom --file=.unfinished/database.dump
  # 1: a file was being uploaded or deleted at this moment. The dump does not need that file.
  tar -C /materials -czf .unfinished/materials.tar.gz . || [ $? -eq 1 ]
  pg_restore --list .unfinished/database.dump > /dev/null
  gzip --test .unfinished/materials.tar.gz
  (cd .unfinished && sha256sum database.dump materials.tar.gz > SHA256SUMS)
  # The copies belong to the owner of the folder, who then can take them to another computer.
  chown -R --reference=. .unfinished
  # An interrupted copy never gets a real name.
  mv .unfinished "$name"
  echo "Saved $name, $(du -sh "$name" | cut -f1)"
}

once() {
  if ! [[ $BACKUP_KEEP =~ ^[1-9][0-9]*$ ]]; then
    echo "BACKUP_KEEP must be a number above zero" >&2
    exit 1
  fi
  lock
  copy
  local all=($COPIES)
  for ((i = 0; i < ${#all[@]} - BACKUP_KEEP; i++)); do
    rm -rf "${all[i]}"
    echo "Deleted ${all[i]}"
  done
}

fresh() {
  local all=($COPIES)
  ((${#all[@]})) && (($(date +%s) - $(stat -c %Y "${all[-1]}") < $1))
}

daily() {
  # INT: that is how the image of PostgreSQL asks to be stopped.
  trap 'exit 0' INT TERM
  while true; do
    # A separate process: "set -e" does not work inside a function called with "||".
    fresh $DAY || bash "$0" once || echo "The copy has failed, next attempt in 10 minutes" >&2
    sleep 600 &
    wait $!
  done
}

sql() {
  psql --dbname=postgres --quiet --set=ON_ERROR_STOP=1 "$@"
}

restore() {
  local from=${1:-}
  if ! [[ $from == $COPIES && -d $from ]]; then
    echo "There is no copy \"$from\". The copies are:" >&2
    list >&2
    exit 1
  fi
  lock
  (cd "$from" && sha256sum --check --quiet SHA256SUMS)
  echo "First a copy of what is here now:"
  copy

  # Everything is unpacked next to the current data. A bad copy stops here and changes nothing.
  sql --command='DROP DATABASE IF EXISTS curator_new' \
    --command='DROP DATABASE IF EXISTS curator_old' --command='CREATE DATABASE curator_new'
  pg_restore --dbname=curator_new --exit-on-error "$from/database.dump"
  rm -rf /materials/.new
  mkdir /materials/.new
  tar -C /materials/.new -xzpf "$from/materials.tar.gz"

  sql --output=/dev/null \
    --command="SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'curator'"
  sql --single-transaction --command='ALTER DATABASE curator RENAME TO curator_old' \
    --command='ALTER DATABASE curator_new RENAME TO curator'
  find /materials -mindepth 1 -maxdepth 1 ! -name .new -exec rm -rf {} +
  # A new volume belongs to root, and the API could not write to it.
  chown --reference=/materials/.new /materials
  chmod --reference=/materials/.new /materials
  find /materials/.new -mindepth 1 -maxdepth 1 -exec mv -t /materials {} +
  rmdir /materials/.new
  sql --command='DROP DATABASE curator_old'
  echo "Restored $from"
}

list() {
  local all=($COPIES)
  ((${#all[@]})) && du -sh "${all[@]}" || echo "none"
}

case "${1:-}" in
  once | daily | list | restore) "$@" ;;
  # For the health check: the last copy is at most a day and an hour old.
  healthy) fresh $((DAY + 3600)) ;;
  *) echo "Unknown command: ${1:-}" >&2; exit 1 ;;
esac
