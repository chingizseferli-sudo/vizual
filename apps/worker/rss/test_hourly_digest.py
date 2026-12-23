import os
import sys
from datetime import datetime
from unittest import mock

os.environ.setdefault("SUPABASE_URL", "")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "")
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import hourly_digest as hd  # noqa: E402

BAKU = hd.sm.BAKU_TZ


def match(monitor, keyword, url="https://a.az/x.html", title="Başlıq <b>"):
    return {
        "monitor_id": monitor,
        "matched_keyword": keyword,
        "created_at": "2026-11-02T10:10:00+00:00",
        "monitored_items": {"title": title, "url": url, "published_at": "2026-11-02T10:05:00+00:00", "detected_at": None},
    }


def test_window_is_previous_24_hours():
    start, end = hd.window_for(datetime(2026, 11, 2, 9, 0, 3, tzinfo=BAKU))
    assert (start, end) == (datetime(2026, 11, 1, 9, 0, tzinfo=BAKU), datetime(2026, 11, 2, 9, 0, tzinfo=BAKU))


def test_rows_merge_keywords_and_scope_to_chat_monitors():
    rows = hd.build_rows(
        [match("m1", "neft"), match("m1", "qaz"), match("m2", "başqa", url="https://b.az/y.html")],
        {"m1"},
    )
    assert len(rows) == 1
    assert rows[0]["keywords"] == ["neft", "qaz"]
    assert rows[0]["source"] == "a.az"


def test_html_escapes_and_embeds_logo():
    rows = hd.build_rows([match("m1", "neft")], {"m1"})
    start, end = hd.window_for(datetime(2026, 11, 2, 15, 0, tzinfo=BAKU))
    out = hd.render_html(rows, start, end, "02.11.2026 15:00")
    assert "Başlıq &lt;b&gt;" in out
    assert "data:image/svg+xml" in out and "Vizual.Az" in out


def test_run_sends_only_to_chats_with_matches():
    sent = []
    with mock.patch.object(hd.sm, "supabase_ready", return_value=True), \
         mock.patch.object(hd.sm, "notifications_paused", return_value=False), \
         mock.patch.object(hd, "load_recipients", return_value={"1": {"m1"}, "2": {"m2"}}), \
         mock.patch.object(hd, "load_window_matches", return_value=[match("m1", "neft")]), \
         mock.patch.object(hd, "send_report", side_effect=lambda chat, text, files: sent.append((chat, [f[0] for f in files])) or True):
        assert hd.run(datetime(2026, 11, 2, 15, 0, tzinfo=BAKU)) == 0
    assert sent == [("1", ["vizual-2026-11-02-gunluk.html", "vizual-2026-11-02-gunluk.pdf", "vizual-2026-11-02-gunluk.csv"])]


def test_paused_sends_nothing():
    with mock.patch.object(hd.sm, "supabase_ready", return_value=True), \
         mock.patch.object(hd.sm, "notifications_paused", return_value=True), \
         mock.patch.object(hd, "send_report") as send:
        assert hd.run(datetime(2026, 11, 2, 15, 0, tzinfo=BAKU)) == 0
    send.assert_not_called()


def test_caption_is_three_lines():
    start, end = hd.window_for(datetime(2026, 11, 2, 15, 0, tzinfo=BAKU))
    caption = hd.build_caption(hd.build_rows([match("m1", "neft")], {"m1"}), start, end)
    assert caption.splitlines() == [
        "📰 <b>Vizual.Az · Gündəlik hesabat</b>",
        "🕐 01.11.2026 15:00 – 02.11.2026 15:00",
        "📌 1 xəbər",
    ]


def test_csv_and_pdf_are_valid():
    rows = hd.build_rows([match("m1", "neft"), match("m1", "qaz")], {"m1"})
    start, end = hd.window_for(datetime(2026, 11, 2, 15, 0, tzinfo=BAKU))
    data = hd.build_csv(rows)
    assert data.startswith("\ufeff".encode("utf-8"))
    assert "neft, qaz" in data.decode("utf-8") and "Mənbə" in data.decode("utf-8")
    pdf = hd.build_pdf(rows, start, end, "02.11.2026 15:00")
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000


def test_csv_keeps_titles_as_text():
    row = {"source": "a.az", "title": "=1+1", "keywords": ["neft"], "when": None, "url": "https://a.az/x"}
    assert ",'=1+1,neft," in hd.build_csv([row]).decode("utf-8")


def test_text_goes_first_then_album_without_caption():
    calls = []
    with mock.patch.object(hd, "telegram_post", side_effect=lambda method, chat, **kw: calls.append((method, kw)) or True):
        assert hd.send_report("1", "özet", [("a.html", b"x", "text/html"), ("a.pdf", b"y", "application/pdf")])
    assert [c[0] for c in calls] == ["sendMessage", "sendMediaGroup"]
    assert calls[0][1]["data"]["text"] == "özet"
    assert "caption" not in calls[1][1]["data"]["media"]


def test_album_not_sent_when_text_fails():
    with mock.patch.object(hd, "telegram_post", return_value=False) as post:
        assert not hd.send_report("1", "özet", [("a.html", b"x", "text/html")])
    assert post.call_count == 1
