"""TV broadcast monitoring: live stream -> audio segments -> Soniox STT -> keywords.

One ffmpeg process per channel records only the audio of the channel's live
HLS stream, in its active hours (Baku time), into SEGMENT_SECONDS long Opus
files. Each finished file is sent to Soniox async speech-to-text (about $0.10
per audio hour, Azerbaijani supported) with the customers' keywords as context
terms, so names are spelled the way customers track them.

The transcript is matched against every active keyword, like a news site.
A match stores one monitored_items row whose link is the site's own
/monitor/efir/<segment id> page (text and time; the recording is never kept) and
alerts by Telegram/email like news. Every transcript is kept in
broadcast_segments for the admin's quality check: 7 days without a match,
31 days with one.

broadcast_settings.enabled is the master switch; the monthly budget stops
recording once the month's estimated STT cost reaches it.
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "rss"))

import requests  # noqa: E402

import site_monitor as sm  # noqa: E402

SONIOX_API_KEY = os.getenv("SONIOX_API_KEY", "").strip()
SONIOX_BASE = "https://api.soniox.com/v1"
SONIOX_MODEL = os.getenv("SONIOX_MODEL", "stt-async-v6").strip()
SONIOX_WAIT_SECONDS = 600
APP_URL = os.getenv("APP_URL", "https://www.vizual.az").strip().rstrip("/")
WORK_DIR = os.getenv("BROADCAST_WORK_DIR", "/tmp/broadcast")
TICK_SECONDS = 10
CHANNEL_RELOAD_SECONDS = 60
RESTART_DELAY_SECONDS = 60
STT_WORKERS = 4
# Shorter leftovers (a stream that stopped at once) are not worth a request.
MIN_SEGMENT_SECONDS = 20
# A segment whose loudest moment is below this is a dead or muted stream.
SILENCE_MAX_DB = -45.0
MAX_CONTEXT_TERMS = 400
SNIPPET_CHARS = 480
SOURCE_BASE_URL = "tv://broadcast"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
FILE_TIME_FORMAT = "%Y%m%dT%H%M%SZ"
WINDOW_RE = re.compile(r"^\s*(\d{2}):(\d{2})\s*-\s*(\d{2}):(\d{2})\s*$")
SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+")
USAGE_LOCK = threading.Lock()


def utcnow():
    return datetime.now(timezone.utc)


# Active hours --------------------------------------------------------------------------


def parse_windows(text):
    """'09:00-10:00, 19:00-22:00' -> [(540, 600), (1140, 1320)] in minutes of the Baku day.
    Empty text = the whole day. A window may cross midnight ('23:00-01:00')."""
    windows = []
    for part in (text or "").split(","):
        if not part.strip():
            continue
        found = WINDOW_RE.match(part)
        if not found:
            raise ValueError(f"active_hours: {part.strip()!r}")
        h1, m1, h2, m2 = (int(value) for value in found.groups())
        windows.append((h1 * 60 + m1, h2 * 60 + m2))
    return windows or [(0, 24 * 60)]


def in_active_hours(text, now):
    local = now.astimezone(sm.BAKU_TZ)
    minute = local.hour * 60 + local.minute
    for start, end in parse_windows(text):
        if start <= end:
            if start <= minute < end:
                return True
        elif minute >= start or minute < end:
            return True
    return False


# Supabase ------------------------------------------------------------------------------


def rest(method, table, params=None, json=None, prefer=None):
    response = requests.request(
        method,
        f"{sm.SUPABASE_URL}/rest/v1/{table}",
        headers=sm.supabase_headers({"Prefer": prefer} if prefer else None),
        params=params,
        json=json,
        timeout=sm.REQUEST_TIMEOUT,
    )
    if response.status_code not in (200, 201, 204):
        raise RuntimeError(f"{table}:{response.status_code}:{response.text[:160]}")
    return response.json() if response.status_code != 204 and response.text else []


def load_settings():
    rows = rest("GET", "broadcast_settings", {"select": "*", "id": "eq.1", "limit": "1"})
    return rows[0] if rows else {}


def load_channels():
    return rest("GET", "broadcast_channels", {"select": "*", "active": "eq.true", "order": "name"})


def source_id():
    rows = rest("GET", "sources", {"select": "id", "base_url": f"eq.{SOURCE_BASE_URL}", "limit": "1"})
    return rows[0]["id"] if rows else None


def update_channel(channel_id, fields):
    try:
        rest("PATCH", "broadcast_channels", {"id": f"eq.{channel_id}"}, fields, "return=minimal")
    except Exception as exc:
        print(f"Kanal statusu yazılmadı: {sm.redact_secrets(exc)}", flush=True)


def usage_key(now):
    return f"broadcast_usage_{now.astimezone(sm.BAKU_TZ):%Y-%m}"


def load_usage(now):
    ok, value = sm.load_runtime_state(usage_key(now))
    return value if ok and isinstance(value, dict) else {"usd": 0.0, "seconds": 0}


def add_usage(now, seconds, usd_per_hour):
    with USAGE_LOCK:
        return _add_usage(now, seconds, usd_per_hour)


def _add_usage(now, seconds, usd_per_hour):
    usage = load_usage(now)
    usage["seconds"] = int(usage.get("seconds") or 0) + int(seconds)
    usage["usd"] = round(float(usage.get("usd") or 0) + seconds / 3600 * usd_per_hour, 4)
    sm.save_runtime_state(usage_key(now), usage)
    return usage


def budget_left(settings, usage):
    budget = settings.get("monthly_budget_usd")
    return budget in (None, "") or float(usage.get("usd") or 0) < float(budget)


def cleanup_segments(now):
    """Unmatched transcripts live 7 days, matched ones 31 (news retention is 30)."""
    try:
        rest("DELETE", "broadcast_segments",
             {"item_id": "is.null", "started_at": f"lt.{(now - timedelta(days=7)).isoformat()}"})
        rest("DELETE", "broadcast_segments", {"started_at": f"lt.{(now - timedelta(days=31)).isoformat()}"})
    except Exception as exc:
        print(f"Efir seqmentləri silinmədi: {sm.redact_secrets(exc)}", flush=True)


# Recording -----------------------------------------------------------------------------


def ffmpeg_command(channel, out_dir, segment_seconds):
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-user_agent", USER_AGENT]
    if channel.get("referer"):
        command += ["-headers", f"Referer: {channel['referer']}\r\n"]
    command += [
        "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_on_network_error", "1",
        "-reconnect_delay_max", "10", "-rw_timeout", "30000000",
        "-i", channel["stream_url"],
        "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "24k",
        "-f", "segment", "-segment_time", str(segment_seconds), "-reset_timestamps", "1",
        "-strftime", "1", os.path.join(out_dir, f"{FILE_TIME_FORMAT}.ogg"),
    ]
    return command


# Segment names are UTC times; ffmpeg's strftime uses TZ.
FFMPEG_ENV = {"PATH": os.environ.get("PATH", os.defpath), "HOME": "/tmp", "TZ": "UTC"}


class Recorder:
    """One ffmpeg per channel that should be recording now."""

    def __init__(self, work_dir=WORK_DIR, popen=subprocess.Popen):
        self.work_dir = work_dir
        self.popen = popen
        self.processes = {}
        self.not_before = {}

    def channel_dir(self, channel_id):
        path = os.path.join(self.work_dir, channel_id)
        os.makedirs(path, exist_ok=True)
        return path

    def running(self, channel_id):
        process = self.processes.get(channel_id)
        return process is not None and process.poll() is None

    def start(self, channel, segment_seconds, now):
        channel_id = channel["id"]
        if self.running(channel_id) or now < self.not_before.get(channel_id, now):
            return
        out_dir = self.channel_dir(channel_id)
        log = open(os.path.join(out_dir, "ffmpeg.log"), "wb")
        self.processes[channel_id] = self.popen(
            ffmpeg_command(channel, out_dir, segment_seconds),
            stdout=subprocess.DEVNULL,
            stderr=log,
            env=FFMPEG_ENV,
        )
        log.close()
        print(f"Efir yazılır: {channel['name']}", flush=True)

    def stop(self, channel_id):
        process = self.processes.pop(channel_id, None)
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)  # ffmpeg closes the current file cleanly
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()

    def reap(self, channel, now):
        """A process that died: back off, and report the end of its log."""
        process = self.processes.get(channel["id"])
        if process is None or process.poll() is None:
            return None
        self.processes.pop(channel["id"], None)
        self.not_before[channel["id"]] = now + timedelta(seconds=RESTART_DELAY_SECONDS)
        try:
            with open(os.path.join(self.channel_dir(channel["id"]), "ffmpeg.log"), "rb") as handle:
                tail = handle.read().decode("utf-8", "replace").strip().splitlines()[-3:]
        except OSError:
            tail = []
        return " | ".join(tail)[-300:] or f"ffmpeg çıxdı (kod {process.returncode})"

    def finished_segments(self, channel_id):
        """Files ffmpeg no longer writes: all but the newest while it runs."""
        path = os.path.join(self.work_dir, channel_id)
        if not os.path.isdir(path):
            return []
        files = sorted(name for name in os.listdir(path) if name.endswith(".ogg"))
        if self.running(channel_id) and files:
            files = files[:-1]
        return [os.path.join(path, name) for name in files]

    def stop_all(self):
        for channel_id in list(self.processes):
            self.stop(channel_id)


def segment_start(path):
    try:
        return datetime.strptime(os.path.basename(path)[:-4], FILE_TIME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def audio_stats(path):
    """(duration seconds, loudest dB) from ffmpeg's volumedetect."""
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120, env=FFMPEG_ENV,
    )
    log = result.stderr or ""
    duration = 0.0
    for found in re.finditer(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", log):
        h, m, s = found.groups()
        duration = int(h) * 3600 + int(m) * 60 + float(s)
    loudest = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", log)
    max_db = float(loudest.group(1)) if loudest and loudest.group(1) != "-inf" else -200.0
    return duration, max_db


# Speech-to-text ------------------------------------------------------------------------


def soniox_headers():
    return {"Authorization": f"Bearer {SONIOX_API_KEY}"}


def context_terms(keyword_cache):
    """Customers' keywords and their variants, as Soniox context terms."""
    terms = []
    seen = set()
    for row in keyword_cache:
        for term in sm.keyword_terms(row):
            term = " ".join(sm.clean_text(term).split())
            if term and term.casefold() not in seen:
                seen.add(term.casefold())
                terms.append(term)
    return terms[:MAX_CONTEXT_TERMS]


def soniox_transcribe(path, terms, http=requests, sleep=time.sleep):
    """Transcript text of one audio file. Deletes the upload and the job afterwards."""
    with open(path, "rb") as handle:
        upload = http.post(f"{SONIOX_BASE}/files", headers=soniox_headers(),
                           files={"file": (os.path.basename(path), handle)}, timeout=120)
    if upload.status_code not in (200, 201):
        raise RuntimeError(f"soniox upload {upload.status_code}: {upload.text[:160]}")
    file_id = upload.json()["id"]
    transcription_id = None
    try:
        body = {"model": SONIOX_MODEL, "file_id": file_id, "language_hints": ["az", "ru", "tr"]}
        if terms:
            body["context"] = {"general": [{"key": "domain", "value": "Azərbaycan televiziyası, xəbərlər"}], "terms": terms}
        created = http.post(f"{SONIOX_BASE}/transcriptions", headers=soniox_headers(), json=body, timeout=60)
        if created.status_code not in (200, 201):
            raise RuntimeError(f"soniox create {created.status_code}: {created.text[:160]}")
        transcription_id = created.json()["id"]
        waited = 0
        while True:
            status = http.get(f"{SONIOX_BASE}/transcriptions/{transcription_id}", headers=soniox_headers(), timeout=30)
            data = status.json() if status.status_code == 200 else {}
            if data.get("status") == "completed":
                break
            if data.get("status") == "error" or status.status_code != 200:
                raise RuntimeError(f"soniox: {data.get('error_message') or status.status_code}")
            if waited >= SONIOX_WAIT_SECONDS:
                raise RuntimeError("soniox: timeout")
            sleep(3)
            waited += 3
        transcript = http.get(f"{SONIOX_BASE}/transcriptions/{transcription_id}/transcript",
                              headers=soniox_headers(), timeout=60)
        if transcript.status_code != 200:
            raise RuntimeError(f"soniox transcript {transcript.status_code}")
        return " ".join((transcript.json().get("text") or "").split())
    finally:
        if transcription_id:
            http.delete(f"{SONIOX_BASE}/transcriptions/{transcription_id}", headers=soniox_headers(), timeout=30)
        http.delete(f"{SONIOX_BASE}/files/{file_id}", headers=soniox_headers(), timeout=30)


# Matching and alerts -------------------------------------------------------------------


def matched_sentences(transcript, rows, limit=SNIPPET_CHARS):
    """The sentences that carry the matched keywords, in order, up to limit chars."""
    picked = []
    size = 0
    for sentence in SENTENCE_RE.split(transcript):
        text = sm.normalize_text(sentence)
        if any(sm.row_matches(row, sm.keyword_matches_title, text) for row in rows):
            picked.append(sentence.strip())
            size += len(sentence)
            if size >= limit:
                break
    snippet = " … ".join(picked) or transcript[:limit]
    return snippet if len(snippet) <= limit else snippet[: limit - 1].rstrip() + "…"


def item_title(channel_name, started_at, snippet):
    return f"{channel_name}, {started_at.astimezone(sm.BAKU_TZ):%d.%m %H:%M} efiri: {snippet}"


def alert_text(channel_name, started_at, snippet, keywords, url):
    return (
        "Yeni uyğun TV efiri\n\n"
        f"Kanal:\n{channel_name}\n\n"
        f"Vaxt:\n{started_at.astimezone(sm.BAKU_TZ):%d.%m.%Y %H:%M}\n\n"
        f"Mətn:\n{snippet}\n\n"
        f"Açar sözlər:\n{keywords}\n\n"
        f"Link:\n{url}\n"
    )


def store_segment(channel_id, started_at, duration, transcript):
    rows = rest("POST", "broadcast_segments", json={
        "channel_id": channel_id,
        "started_at": started_at.isoformat(),
        "duration_seconds": int(round(duration)),
        "transcript": transcript,
    }, prefer="return=representation")
    return rows[0]["id"]


def store_item(source, segment_id, title, started_at):
    url = f"{APP_URL}/monitor/efir/{segment_id}"
    rows = rest("POST", "monitored_items", json={
        "source_id": source,
        "title": title,
        "url": url,
        "published_at": started_at.isoformat(),
        "detected_at": utcnow().isoformat(),
        "item_hash": f"tv:{segment_id}",
        "status": "new",
    }, prefer="resolution=ignore-duplicates,return=representation")
    return (rows[0]["id"] if rows else None), url


def handle_transcript(channel, started_at, duration, transcript, keyword_cache, source):
    """Stores the segment; on a match stores the item, matches and alerts. Returns users matched."""
    segment_id = store_segment(channel["id"], started_at, duration, transcript)
    if not transcript or not keyword_cache:
        return 0
    rows = [row for row in keyword_cache
            if sm.keyword_is_active(row) and sm.row_matches(row, sm.keyword_matches_title, sm.normalize_text(transcript))]
    if not rows:
        return 0
    snippet = matched_sentences(transcript, rows)
    item_id, url = store_item(source, segment_id, item_title(channel["name"], started_at, snippet), started_at)
    if not item_id:
        return 0
    rest("PATCH", "broadcast_segments", {"id": f"eq.{segment_id}"}, {"item_id": item_id}, "return=minimal")
    matches = sm.match_user_monitors(item_id, transcript, rows)
    all_keywords = ", ".join(sm.clean_matched_keywords([m.get("keyword") for m in matches]))
    sm.email_marked_alerts(matches, source, alert_text(channel["name"], started_at, snippet, all_keywords, url), key=url)
    chats = {}
    for match in matches:
        chat_id = sm.clean_text(match.get("telegram_chat_id"))
        if match.get("notify_telegram", True) and chat_id:
            chats.setdefault(chat_id, []).append(match)
    for chat_id, chat_matches in chats.items():
        keywords = ", ".join(sm.clean_matched_keywords([m.get("keyword") for m in chat_matches]))
        marks = sm.user_alert_marks(chat_matches, source)
        sm.send_telegram(sm.alert_rules.headline(marks) + alert_text(channel["name"], started_at, snippet, keywords, url),
                         chat_id=chat_id)
    return len({m.get("user_id") for m in matches})


# Main loop -----------------------------------------------------------------------------


class Service:
    def __init__(self, recorder=None, transcribe=soniox_transcribe):
        self.recorder = recorder or Recorder()
        self.transcribe = transcribe
        self.pool = ThreadPoolExecutor(max_workers=STT_WORKERS)
        self.in_flight = {}
        self.channels = {}
        self.settings = {}
        self.loaded_at = None
        self.cleaned_at = None
        self.keyword_cache = []
        self.terms = []
        self.source = None
        self.usage = {}

    def reload(self, now):
        self.settings = load_settings()
        self.channels = {channel["id"]: channel for channel in load_channels()}
        self.keyword_cache = sm.load_active_monitor_keywords() or []
        self.terms = context_terms(self.keyword_cache)
        self.source = self.source or source_id()
        sm.alert_rules.refresh(sm.requests, sm.SUPABASE_URL, sm.supabase_headers(), sm.REQUEST_TIMEOUT)
        self.usage = load_usage(now)
        self.loaded_at = now
        self.write_heartbeat(now)

    def should_record(self, channel, now, usage):
        return (bool(self.settings.get("enabled")) and bool(SONIOX_API_KEY) and budget_left(self.settings, usage)
                and in_active_hours(channel.get("active_hours"), now))

    def tick(self, now=None):
        now = now or utcnow()
        if self.loaded_at is None or (now - self.loaded_at).total_seconds() >= CHANNEL_RELOAD_SECONDS:
            self.reload(now)
        if self.cleaned_at is None or now - self.cleaned_at >= timedelta(hours=24):
            cleanup_segments(now)
            self.cleaned_at = now
        usage = self.usage
        segment_seconds = int(self.settings.get("segment_seconds") or 180)

        for channel_id in list(self.recorder.processes):
            channel = self.channels.get(channel_id)
            if channel is None or not self.should_record(channel, now, usage):
                self.recorder.stop(channel_id)
        for channel in self.channels.values():
            error = self.recorder.reap(channel, now)
            if error:
                print(f"{channel['name']}: {error}", flush=True)
                update_channel(channel["id"], {"last_error": error, "last_error_at": now.isoformat()})
            if self.should_record(channel, now, usage):
                self.recorder.start(channel, segment_seconds, now)

        self.collect_finished()
        for channel_id in list(self.channels) + [cid for cid in self.recorder.processes if cid not in self.channels]:
            for path in self.recorder.finished_segments(channel_id):
                if path not in self.in_flight:
                    self.in_flight[path] = self.pool.submit(self.process_file, channel_id, path)

    def collect_finished(self):
        for path, future in list(self.in_flight.items()):
            if future.done():
                self.in_flight.pop(path)
                exc = future.exception()
                if exc:
                    print(f"Seqment xətası {os.path.basename(path)}: {sm.redact_secrets(exc)}", flush=True)

    def process_file(self, channel_id, path):
        """Runs in the pool. The file is deleted whatever happens: audio is never kept."""
        channel = self.channels.get(channel_id)
        try:
            started_at = segment_start(path)
            if channel is None or started_at is None:
                return
            duration, max_db = audio_stats(path)
            if duration < MIN_SEGMENT_SECONDS or max_db < SILENCE_MAX_DB:
                return
            try:
                transcript = self.transcribe(path, self.terms)
            except Exception as exc:
                update_channel(channel_id, {"last_error": f"STT: {sm.redact_secrets(exc)}"[:300],
                                            "last_error_at": utcnow().isoformat()})
                raise
            add_usage(utcnow(), duration, float(self.settings.get("usd_per_hour") or 0.10))
            users = handle_transcript(channel, started_at, duration, transcript, self.keyword_cache, self.source)
            update_channel(channel_id, {"last_segment_at": started_at.isoformat(), "last_error": None})
            print(f"{channel['name']} {started_at.astimezone(sm.BAKU_TZ):%H:%M}: {len(transcript)} simvol, "
                  f"{users} müştəriyə uyğun", flush=True)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def write_heartbeat(self, now):
        usage = self.usage
        sm.save_runtime_state("broadcast_heartbeat", {
            "at": now.isoformat(),
            "enabled": bool(self.settings.get("enabled")),
            "soniox_key": bool(SONIOX_API_KEY),
            "recording": sorted(self.channels[cid]["name"] for cid in self.recorder.processes if cid in self.channels),
            "queued": len(self.in_flight),
            "usage_usd": float(usage.get("usd") or 0),
            "usage_seconds": int(usage.get("seconds") or 0),
        })


def main():
    if not sm.supabase_ready():
        raise SystemExit(1)
    if shutil.which("ffmpeg") is None:
        print("ffmpeg yoxdur.", flush=True)
        raise SystemExit(1)
    if not SONIOX_API_KEY:
        print("SONIOX_API_KEY yoxdur: kanallar yazılmayacaq.", flush=True)
    service = Service()
    signal.signal(signal.SIGTERM, lambda *_: (service.recorder.stop_all(), sys.exit(0)))
    print("TV efir monitorinqi işə düşdü.", flush=True)
    while True:
        try:
            service.tick()
        except Exception as exc:
            print(f"Efir dövr xətası: {sm.redact_secrets(exc)}", flush=True)
        time.sleep(TICK_SECONDS)


if __name__ == "__main__":
    main()
