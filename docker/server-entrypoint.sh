#!/bin/sh
# Entry point of the Stackweight server image.
#
#   api             apply database migrations, then serve the HTTP API on port 8000
#   worker          run the background job worker (Dramatiq; parse and evaluation queue)
#   pricing-worker  run the price refresh worker (Dramatiq; pricing queue, needs internet)
#   scheduler       enqueue price refreshes on the PRICING_REFRESH_CRON schedule
#   migrate         apply database migrations and exit
#   anything else is run as a command, for example `stackweight-server create-superadmin`
set -eu

command="${1:-api}"

case "$command" in
  api)
    shift || true
    case "$(printf '%s' "${MIGRATE_ON_START:-true}" | tr '[:upper:]' '[:lower:]')" in
      false | 0 | no | off | n | f) ;;
      *) stackweight-server migrate ;;
    esac
    # Migrations ran above (or were turned off); the application must not run them again.
    export MIGRATE_ON_START=false
    # Connections are kept longer than a proxy in front keeps them (Caddy: 2 minutes), so that
    # the proxy never sends a request on one that is being closed here.
    exec uvicorn stackweight_server.main:create_app \
      --factory \
      --host 0.0.0.0 \
      --port 8000 \
      --workers "${API_WORKERS:-1}" \
      --proxy-headers \
      --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      --no-server-header \
      --timeout-keep-alive 130 \
      "$@"
    ;;
  worker)
    shift || true
    exec dramatiq "${WORKER_MODULE:-stackweight_server.jobs.worker}" \
      --processes "${WORKER_PROCESSES:-2}" \
      --threads "${WORKER_THREADS:-1}" \
      --queues "${WORKER_QUEUES:-default}" \
      "$@"
    ;;
  pricing-worker)
    shift || true
    exec dramatiq "${WORKER_MODULE:-stackweight_server.jobs.worker}" \
      --processes "${PRICING_WORKER_PROCESSES:-1}" \
      --threads "${PRICING_WORKER_THREADS:-1}" \
      --queues pricing \
      "$@"
    ;;
  scheduler)
    shift || true
    exec python -m stackweight_server.jobs.scheduler "$@"
    ;;
  migrate)
    exec stackweight-server migrate
    ;;
  *)
    exec "$@"
    ;;
esac
