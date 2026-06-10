#!/usr/bin/env bash
# Lance bot Discord + API Flask en parallele dans le meme container Render.
# Le bot tient la connexion gateway, l'API repond aux requetes HTTP.
# cron-job.org pinge /health toutes les 5min -> jamais de cold-start.

set -e

# Bot Discord en background (avec restart auto si crash)
(
  while true; do
    echo "[start.sh] launching bot.py..."
    python bot.py || true
    echo "[start.sh] bot.py exited, restarting in 5s..."
    sleep 5
  done
) &

# API Flask en foreground (Render attend un port HTTP)
exec gunicorn app:app --workers 2 --bind 0.0.0.0:$PORT --timeout 120
