import importlib.util
import os
import shutil
import subprocess
from datetime import datetime, timezone

import pytest


def load_recorder():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recorder.py")
    spec = importlib.util.spec_from_file_location("broadcast_recorder_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rec = load_recorder()
sm = rec.sm

# 10:30 UTC = 14:30 Baku
NOW = datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc)
CHANNEL = {
    "id": "ch-1",
    "name": "AzTV",
    "stream_url": "https://example.test/live.m3u8",
    "referer": "https://player.example.test/",
    "active_hours": "14:00-15:00",
}


def keyword_row(keyword, user="user-a", monitor="mon-a", aliases=None):
    return {
        "id": f"kw-{keyword}",
        "monitor_id": monitor,
        "keyword": keyword,
        "aliases": aliases or [],
        "status": "active",
        "user_monitors": {"id": monitor, "user_id": user, "status": "active", "notify_telegram": True},
    }


# Active hours ---------------------------------------------------------------------------


def test_active_hours_windows_in_baku_time():
    assert rec.in_active_hours("14:00-15:00", NOW)
    assert not rec.in_active_hours("09:00-10:00, 19:00-22:00", NOW)
    assert rec.in_active_hours("09:00-10:00, 14:15-14:45", NOW)
    assert rec.in_active_hours("", NOW)


def test_active_hours_window_over_midnight():
    late = datetime(2026, 12, 7, 20, 30, tzinfo=timezone.utc)  # 00:30 Baku
    assert rec.in_active_hours("23:00-01:00", late)
    assert not rec.in_active_hours("23:00-01:00", NOW)


def test_active_hours_rejects_garbage():
    with pytest.raises(ValueError):
        rec.parse_windows("səhər")


# Recording ------------------------------------------------------------------------------


def test_ffmpeg_records_audio_only_with_referer(tmp_path):
    command = rec.ffmpeg_command(CHANNEL, str(tmp_path), 180)
    assert command[command.index("-i") + 1] == CHANNEL["stream_url"]
    assert "Referer: https://player.example.test/\r\n" in command
    assert command[command.index("-map") + 1] == "0:a:0"
    assert "-vn" in command
    assert command[command.index("-segment_time") + 1] == "180"
    assert command[-1].endswith("%Y%m%dT%H%M%SZ.ogg")


class FakeProcess:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.returncode = None

    def poll(self):
        return self.returncode

    def send_signal(self, _sig):
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


def test_recorder_holds_back_the_file_being_written(tmp_path):
    recorder = rec.Recorder(str(tmp_path), popen=FakeProcess)
    recorder.start(CHANNEL, 180, NOW)
    env = recorder.processes["ch-1"].kwargs["env"]
    assert env["TZ"] == "UTC" and set(env) == {"PATH", "HOME", "TZ"}
    folder = tmp_path / "ch-1"
    for name in ("20261207T103000Z.ogg", "20261207T103300Z.ogg"):
        (folder / name).write_bytes(b"x")
    assert [os.path.basename(p) for p in recorder.finished_segments("ch-1")] == ["20261207T103000Z.ogg"]
    recorder.stop("ch-1")
    assert len(recorder.finished_segments("ch-1")) == 2


def test_recorder_backs_off_and_reports_a_dead_stream(tmp_path):
    recorder = rec.Recorder(str(tmp_path), popen=FakeProcess)
    recorder.start(CHANNEL, 180, NOW)
    (tmp_path / "ch-1" / "ffmpeg.log").write_text("Server returned 403 Forbidden\n")
    recorder.processes["ch-1"].returncode = 1
    assert "403" in recorder.reap(CHANNEL, NOW)
    recorder.start(CHANNEL, 180, NOW)
    assert "ch-1" not in recorder.processes


def test_segment_start_is_utc_from_file_name():
    assert rec.segment_start("/x/20261207T103000Z.ogg") == datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc)
    assert rec.segment_start("/x/ffmpeg.log.ogg") is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_audio_stats_tells_sound_from_silence(tmp_path):
    def make(name, source):
        path = str(tmp_path / name)
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", source, "-t", "25",
                        "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "24k", path], check=True)
        return path

    duration, loud = rec.audio_stats(make("tone.ogg", "sine=frequency=440"))
    assert 24 <= duration <= 26
    assert loud > rec.SILENCE_MAX_DB
    _duration, quiet = rec.audio_stats(make("silence.ogg", "anullsrc=r=16000:cl=mono"))
    assert quiet < rec.SILENCE_MAX_DB


# Speech-to-text -------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeSoniox:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/files"):
            return FakeResponse(201, {"id": "file-1"})
        return FakeResponse(201, {"id": "tr-1", "status": "queued"})

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if url.endswith("/transcript"):
            return FakeResponse(200, {"id": "tr-1", "text": "Prezident  İlham Əliyev\nbu gün çıxış etdi."})
        return FakeResponse(200, {"id": "tr-1", "status": self.statuses.pop(0)})

    def delete(self, url, **kwargs):
        self.calls.append(("DELETE", url, kwargs))
        return FakeResponse(204)


def test_soniox_transcribes_with_keyword_terms_and_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "SONIOX_API_KEY", "test-key")
    audio = tmp_path / "20261207T103000Z.ogg"
    audio.write_bytes(b"audio")
    http = FakeSoniox(["processing", "completed"])
    text = rec.soniox_transcribe(str(audio), ["Azərişıq"], http=http, sleep=lambda _s: None)
    assert text == "Prezident İlham Əliyev bu gün çıxış etdi."
    create = next(c for c in http.calls if c[1].endswith("/transcriptions") and c[0] == "POST")
    assert create[2]["json"]["model"] == rec.SONIOX_MODEL
    assert create[2]["json"]["language_hints"][0] == "az"
    assert create[2]["json"]["context"]["terms"] == ["Azərişıq"]
    assert create[2]["headers"]["Authorization"] == "Bearer test-key"
    deleted = [c[1] for c in http.calls if c[0] == "DELETE"]
    assert deleted == [f"{rec.SONIOX_BASE}/transcriptions/tr-1", f"{rec.SONIOX_BASE}/files/file-1"]


def test_soniox_error_still_deletes_the_upload(tmp_path):
    audio = tmp_path / "a.ogg"
    audio.write_bytes(b"audio")
    http = FakeSoniox(["error"])
    with pytest.raises(RuntimeError):
        rec.soniox_transcribe(str(audio), [], http=http, sleep=lambda _s: None)
    assert any(c[0] == "DELETE" and c[1].endswith("/files/file-1") for c in http.calls)


def test_context_terms_include_variants_once():
    rows = [keyword_row("Azərişıq", aliases=["Азеришыг"]), keyword_row("azərişıq", user="user-b")]
    assert rec.context_terms(rows) == ["Azərişıq", "Азеришыг"]


# Matching -------------------------------------------------------------------------------


TRANSCRIPT = (
    "Günün xəbərləri. Bakıda hava küləkli olacaq. "
    "Azərişıq bildirib ki, sabah bəzi küçələrdə işıq olmayacaq. "
    "İdman xəbərlərinə keçək."
)


def test_matched_sentences_quote_only_the_keyword_sentence():
    snippet = rec.matched_sentences(TRANSCRIPT, [keyword_row("Azərişıq")])
    assert snippet == "Azərişıq bildirib ki, sabah bəzi küçələrdə işıq olmayacaq."


def test_handle_transcript_stores_item_matches_and_alerts(monkeypatch):
    calls = []

    def fake_rest(method, table, params=None, json=None, prefer=None):
        calls.append((method, table, params, json))
        if table == "broadcast_segments" and method == "POST":
            return [{"id": "seg-1"}]
        if table == "monitored_items":
            return [{"id": "item-1"}]
        return []

    matched = []
    sent = []
    monkeypatch.setattr(rec, "rest", fake_rest)
    monkeypatch.setattr(rec, "APP_URL", "https://www.vizual.az")
    monkeypatch.setattr(sm, "match_user_monitors", lambda item_id, text, rows: matched.append((item_id, rows)) or [
        {"keyword": "Azərişıq", "user_id": "user-a", "telegram_chat_id": "42", "notify_telegram": True}])
    monkeypatch.setattr(sm, "email_marked_alerts", lambda *a, **k: None)
    monkeypatch.setattr(sm, "user_alert_marks", lambda *a, **k: [])
    monkeypatch.setattr(sm, "send_telegram", lambda text, chat_id=None: sent.append((chat_id, text)) or True)

    rows = [keyword_row("Azərişıq"), keyword_row("Kapital Bank", user="user-b", monitor="mon-b")]
    users = rec.handle_transcript(CHANNEL, NOW, 180, TRANSCRIPT, rows, "src-tv")

    assert users == 1
    item = next(c[3] for c in calls if c[1] == "monitored_items")
    assert item["url"] == "https://www.vizual.az/monitor/efir/seg-1"
    assert item["title"].startswith("AzTV, 07.12 14:30 efiri: Azərişıq bildirib")
    assert item["source_id"] == "src-tv"
    assert ("PATCH", "broadcast_segments", {"id": "eq.seg-1"}, {"item_id": "item-1"}) in calls
    assert [row["keyword"] for row in matched[0][1]] == ["Azərişıq"]
    assert sent[0][0] == "42" and "Kanal:\nAzTV" in sent[0][1] and "/monitor/efir/seg-1" in sent[0][1]


def test_handle_transcript_without_match_keeps_only_the_segment(monkeypatch):
    calls = []
    monkeypatch.setattr(rec, "rest", lambda method, table, *a, **k: calls.append((method, table)) or [{"id": "seg-1"}])
    assert rec.handle_transcript(CHANNEL, NOW, 180, TRANSCRIPT, [keyword_row("SOCAR")], "src-tv") == 0
    assert calls == [("POST", "broadcast_segments")]


# Service --------------------------------------------------------------------------------


class FakeRecorder:
    def __init__(self):
        self.processes = {}
        self.started = []

    def start(self, channel, _seconds, _now):
        self.processes[channel["id"]] = object()
        self.started.append(channel["id"])

    def stop(self, channel_id):
        self.processes.pop(channel_id, None)

    def reap(self, _channel, _now):
        return None

    def finished_segments(self, _channel_id):
        return []


def service_with(settings, usage, monkeypatch, key="test-key"):
    monkeypatch.setattr(rec, "SONIOX_API_KEY", key)
    service = rec.Service(recorder=FakeRecorder(), transcribe=lambda *_: "")
    monkeypatch.setattr(service, "reload", lambda now: None)
    monkeypatch.setattr(rec, "cleanup_segments", lambda now: None)
    service.loaded_at = service.cleaned_at = NOW
    service.settings = settings
    service.usage = usage
    service.channels = {"ch-1": CHANNEL, "ch-2": {**CHANNEL, "id": "ch-2", "active_hours": "19:00-22:00"}}
    return service


def test_service_records_only_channels_in_their_hours(monkeypatch):
    service = service_with({"enabled": True, "monthly_budget_usd": 20}, {"usd": 1}, monkeypatch)
    service.tick(NOW)
    assert service.recorder.started == ["ch-1"]


def test_service_stops_when_budget_is_spent_or_switched_off(monkeypatch):
    service = service_with({"enabled": True, "monthly_budget_usd": 20}, {"usd": 20.01}, monkeypatch)
    service.recorder.processes["ch-1"] = object()
    service.tick(NOW)
    assert service.recorder.processes == {}
    service = service_with({"enabled": False}, {"usd": 0}, monkeypatch)
    service.tick(NOW)
    assert service.recorder.started == []
    service = service_with({"enabled": True}, {"usd": 0}, monkeypatch, key="")
    service.tick(NOW)
    assert service.recorder.started == []
