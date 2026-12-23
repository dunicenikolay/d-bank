#!/bin/sh
set -eu
cd "$(dirname "$0")"
case "${1:-lite}" in
  lite) mode=lite ;;
  full) mode=full ;;
  *) echo "Use ./bank.sh [lite|full] [up|stop|down|logs|test|ps]" >&2; exit 2 ;;
esac
dc() {
  if [ "$mode" = full ]; then
    docker compose -f compose.yaml -f compose.full.yaml "$@"
  else
    docker compose -f compose.yaml "$@"
  fi
}
case "${2:-up}" in
  up)
    dc build api
    dc up -d --wait --wait-timeout 420
    echo "D-Bank → http://127.0.0.1:${DBANK_PORT:-8780}/"
    echo "Панель QA → http://127.0.0.1:${DBANK_PORT:-8780}/lab" ;;
  stop|down|ps) dc "$2" ;;
  logs) dc logs --tail 100 ;;
  test) dc exec -T api python -m pytest -q -p no:cacheprovider ;;
  *) echo "Unknown command" >&2; exit 2 ;;
esac
