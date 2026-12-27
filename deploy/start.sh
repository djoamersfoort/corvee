#!/bin/sh
#
set -e

python3 manage.py migrate                  # Apply database migrations
python3 manage.py collectstatic --noinput  # Collect static files

# Start nginx
nginx -e stderr -t
nginx -e stderr -g "daemon off;" &

# Start jobs in a loop
sh /jobs.sh &

# Start Gunicorn processes
echo Starting Gunicorn.
exec gunicorn corvee.wsgi:application \
    --name corvee \
    --bind 0.0.0.0:8000 \
    --workers 3 \
    --log-level=info \
    --log-file=- \
    --access-logfile=- \
    "$@"
