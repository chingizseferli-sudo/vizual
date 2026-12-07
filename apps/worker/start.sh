#!/bin/sh
# Single image, several Railway services: pick the process with WORKER.
#   rss            long-running news/RSS keyword monitor (site_monitor.py)
#   social         long-running social keyword collector: FB, IG, YouTube, X, LinkedIn, Telegram (social/collector.py)
#   broadcast      long-running TV broadcast monitor: ffmpeg + Soniox STT (broadcast/recorder.py)
#   discovery      one-shot fast source discovery   (Railway cron, e.g. "0 */6 * * *")
#   discovery_deep one-shot deep discovery          (Railway cron, e.g. "0 23 * * *")
#   digest         one-shot hourly HTML report to Telegram   (Railway cron "0 * * * *")
#   sync_sources   one-shot JSON -> Supabase sources sync (manual)
#   auto_configure one-shot problem-source auto configuration (manual)
#   readability    one-shot source readability report (manual)
set -eu

case "${WORKER:-}" in
  rss)
    cd /app/rss
    # site_monitor defaults to RUN_ONCE=1 (GitHub Actions); a service must loop.
    export RUN_ONCE="${RUN_ONCE:-0}"
    exec python -u site_monitor.py
    ;;
  social)
    cd /app/social
    exec python -u collector.py
    ;;
  broadcast)
    cd /app/broadcast
    exec python -u recorder.py
    ;;
  discovery)
    cd /app/rss
    exec python -u discovery_bot.py --mode fast
    ;;
  discovery_deep)
    cd /app/rss
    exec python -u discovery_bot.py --mode deep --add-to-config
    ;;
  digest)
    cd /app/rss
    exec python -u hourly_digest.py
    ;;
  sync_sources)
    cd /app/rss
    exec python -u sync_sources_to_supabase.py
    ;;
  auto_configure)
    cd /app/rss
    exec python -u auto_configure_sources.py
    ;;
  readability)
    cd /app/rss
    exec python -u test_sources_readability.py
    ;;
  *)
    echo "Set WORKER to one of: rss, social, broadcast, discovery, discovery_deep, digest, sync_sources, auto_configure, readability" >&2
    exit 64
    ;;
esac
