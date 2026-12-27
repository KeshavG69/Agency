#!/bin/sh
# Entry-point that dispatches on $SERVICE_ROLE so the same image can run the API,
# the Celery worker, the Celery beat scheduler, or all of them together.
#
#   SERVICE_ROLE=web          -> API only
#   SERVICE_ROLE=worker       -> Celery worker only
#   SERVICE_ROLE=beat         -> Celery beat (scheduler) only — run exactly ONE
#   SERVICE_ROLE=worker-beat  -> worker + beat in one container
#   SERVICE_ROLE=web-worker   -> API + worker, NO scheduler: the site and its buttons work, but
#                                nothing runs on a timetable (another deployment owns the schedule)
#   SERVICE_ROLE=all (default)-> API + worker + beat in one container
set -e

ROLE="${SERVICE_ROLE:-all}"
PORT="${PORT:-8000}"
CONCURRENCY="${CELERY_CONCURRENCY:-15}"

# numpy (pulled in by the document libraries) starts one BLAS thread per CPU the HOST has, in
# every process that imports it: the API, the worker and beat. On a 32-64 core host that is up to
# 190 idle threads counted against this container's limit, for maths we never do. One is enough.
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"
export NUMEXPR_NUM_THREADS="${NUMEXPR_NUM_THREADS:-1}"

WEB="uvicorn app.server:app --host 0.0.0.0 --port ${PORT}"
WORKER="celery -A app.worker.celery_app worker --pool=threads --concurrency=${CONCURRENCY} --loglevel=info"
BEAT="celery -A app.worker.celery_app beat --loglevel=info"



echo "Starting Collecct backend with SERVICE_ROLE=${ROLE}"

# Several processes in one container: if ANY of them exits, stop the rest and exit non-zero, so
# Railway restarts the whole container. Before, a dead (or watchdog-stopped) worker left the web
# server running and the container "healthy", and nothing ever brought the worker back
# (utils/worker_watchdog.py; the 6-day freeze of 2026-11-25).
supervise() {
  PIDS=""
  for CMD in "$@"; do
    $CMD &
    PIDS="$PIDS $!"
  done
  trap 'kill -TERM $PIDS 2>/dev/null; wait; exit 0' TERM INT
  while :; do
    for P in $PIDS; do
      if ! kill -0 "$P" 2>/dev/null; then
        echo "A backend process (pid $P) exited: stopping the container so it restarts"
        kill -TERM $PIDS 2>/dev/null
        sleep 10
        kill -KILL $PIDS 2>/dev/null
        exit 1
      fi
    done
    sleep 5
  done
}

# A move to a new host (utils/copy_from_live.py): with COPY_SOURCE_MONGODB_URL set, pull the
# other deployment's data in, in the background so the health check is not kept waiting. It
# refuses on its own unless this deployment is safe to hold real accounts.
if [ -n "${COPY_SOURCE_MONGODB_URL:-}" ]; then
  python -m utils.copy_from_live &
fi

case "$ROLE" in
  web)         exec $WEB ;;
  worker)      exec $WORKER ;;
  beat)        exec $BEAT ;;
  worker-beat) supervise "$WORKER" "$BEAT" ;;
  web-worker)  supervise "$WORKER" "$WEB" ;;
  all)         supervise "$WORKER" "$BEAT" "$WEB" ;;
  *) echo "Unknown SERVICE_ROLE='${ROLE}' (use web|worker|beat|worker-beat|web-worker|all)"; exit 1 ;;
esac
