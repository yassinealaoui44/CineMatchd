#!/usr/bin/env bash
set -o errexit
set -o nounset
set -o pipefail
: "${PORT:?The deployment platform must supply PORT}"
export OMP_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export MKL_NUM_THREADS=1
python manage.py migrate --noinput
python manage.py bootstrap_production
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT}" --workers 1 --threads 1 --timeout 120 --access-logfile - --error-logfile - --access-logformat '%(h)s %(m)s %(U)s %(s)s %(L)s'
