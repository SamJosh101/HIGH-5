#!/bin/sh
# Started by Render (see Dockerfile). Brings the database up to date, then runs
# the site. migrate is safe to repeat: it only applies what is new.
set -e
python manage.py migrate --noinput
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-10000}" --workers 2 --timeout 60 --access-logfile -
