import os
import sys
from datetime import datetime, timedelta
from unittest import mock

os.environ.setdefault("SUPABASE_URL", "")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "")
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import site_monitor as sm  # noqa: E402


def reply(status, body=None):
    response = mock.Mock(status_code=status, text="" if body is None else str(body))
    response.json.return_value = body
    return response


def run_cleanup(replies):
    """Runs the cleanup against scripted replies; returns (calls made, LAST_MONITOR_CLEANUP)."""
    sm.LAST_MONITOR_CLEANUP = None
    with mock.patch.object(sm, "supabase_ready", return_value=True), \
         mock.patch.object(sm, "supabase_headers", return_value={}), \
         mock.patch.object(sm, "cleanup_old_log_rows"), \
         mock.patch.object(sm.requests, "post", side_effect=replies) as post:
        sm.cleanup_old_monitor_data_if_needed()
    return post.call_count, sm.LAST_MONITOR_CLEANUP


def test_cleanup_repeats_while_batches_are_full():
    calls, last = run_cleanup([reply(200, sm.MONITOR_CLEANUP_BATCH), reply(200, sm.MONITOR_CLEANUP_BATCH), reply(200, 40)])
    assert calls == 3
    assert last is not None


def test_failed_cleanup_waits_before_the_next_try():
    calls, last = run_cleanup([reply(500, "statement timeout")])
    assert calls == 1
    now = datetime.now(sm.BAKU_TZ)
    # Retried in about an hour, not on the next cycle and not a day later.
    assert timedelta(minutes=50) < (last + timedelta(hours=24)) - now < timedelta(minutes=70)
