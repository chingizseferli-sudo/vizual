"""One-shot daily digest: sends every Telegram-linked customer the report (HTML, PDF, CSV)
(HTML in the look of the Results page export) of the matches found in the previous
24 hours. Run by a Railway cron once a day (WORKER=digest). Stateless: the
window is derived from the clock, so no table or column is needed."""
import csv
import html
import io
import json
import os
import sys
from datetime import datetime, timedelta
from urllib.parse import urlparse

import requests

import site_monitor as sm

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE_LIMIT = 1000
MAX_PAGES = 20


def window_for(now):
    """The 24 hours before the current full hour in Baku time: [start, end)."""
    end = now.astimezone(sm.BAKU_TZ).replace(minute=0, second=0, microsecond=0)
    return end - timedelta(hours=24), end


def interval_text(start, end):
    return f"{start:%d.%m.%Y %H:%M} – {end:%d.%m.%Y %H:%M}"


def fetch_json(path, params):
    response = requests.get(
        f"{sm.SUPABASE_URL}/rest/v1/{path}",
        headers=sm.supabase_headers(),
        params=params,
        timeout=max(sm.REQUEST_TIMEOUT, 20),
    )
    if response.status_code != 200:
        raise RuntimeError(f"{path} oxuna bilmədi: {response.status_code} | {response.text[:200]}")
    return response.json() or []


def load_recipients():
    """chat_id -> set of monitor ids (telegram linked, notifications on, owner active)."""
    inactive = sm.inactive_account_user_ids()
    if inactive is None:
        raise RuntimeError("hesab statusu oxuna bilmədi")
    rows = fetch_json(
        "user_monitors",
        {"select": "id,user_id,status,notify_telegram,telegram_chat_id", "status": "eq.active"},
    )
    recipients = {}
    for row in rows:
        chat_id = sm.clean_text(row.get("telegram_chat_id"))
        if not chat_id or row.get("notify_telegram") is False or row.get("user_id") in inactive:
            continue
        recipients.setdefault(chat_id, set()).add(row.get("id"))
    return recipients


def load_window_matches(start, end):
    matches = []
    for page in range(MAX_PAGES):
        batch = fetch_json(
            "monitor_matches",
            {
                "select": "monitor_id,matched_keyword,created_at,monitored_items(title,url,published_at,detected_at)",
                "and": f"(created_at.gte.{start.isoformat()},created_at.lt.{end.isoformat()})",
                "order": "created_at.desc",
                "limit": str(PAGE_LIMIT),
                "offset": str(page * PAGE_LIMIT),
            },
        )
        matches.extend(batch)
        if len(batch) < PAGE_LIMIT:
            break
    return matches


def build_rows(matches, monitor_ids):
    """One row per news item, keywords merged, newest first."""
    by_url = {}
    for match in matches:
        if match.get("monitor_id") not in monitor_ids:
            continue
        item = match.get("monitored_items") or {}
        url = sm.clean_text(item.get("url"))
        if not url:
            continue
        row = by_url.setdefault(
            url,
            {
                "url": url,
                "title": sm.clean_text(item.get("title")) or url,
                "source": (urlparse(url).hostname or "-").removeprefix("www."),
                "when": item.get("published_at") or item.get("detected_at") or match.get("created_at"),
                "keywords": [],
            },
        )
        keyword = sm.clean_text(match.get("matched_keyword"))
        if keyword and keyword not in row["keywords"]:
            row["keywords"].append(keyword)
    return sorted(by_url.values(), key=lambda row: row["when"] or "", reverse=True)


def format_when(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(sm.BAKU_TZ)
    except (TypeError, ValueError):
        return "-", "-"
    return parsed.strftime("%d.%m.%Y"), parsed.strftime("%H:%M")


def logo_uri():
    from urllib.parse import quote

    with open(os.path.join(HERE, "assets", "vizual-icon.svg"), encoding="utf-8") as handle:
        return "data:image/svg+xml;charset=utf-8," + quote(handle.read(), safe="")


STYLE = """
*{box-sizing:border-box}
body{margin:0;color:#172033;background:#f5f8ff;font-family:"Segoe UI",Tahoma,Arial,sans-serif}
.page{max-width:1180px;margin:0 auto;padding:34px}
.hero{border-radius:22px;padding:28px;color:#fff;background:linear-gradient(135deg,#1463ff 0%,#14b8a6 58%,#f59e0b 120%)}
.brand{display:flex;align-items:center;gap:12px;margin-bottom:26px}
.logo{width:52px;height:52px;border-radius:14px}
.brand strong{font-size:20px}
h1{margin:0;font-size:34px;line-height:1.05}
.hero p{margin:12px 0 0;color:rgba(255,255,255,.88);font-size:16px}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:22px}
.stat{border:1px solid rgba(255,255,255,.22);border-radius:14px;padding:14px;background:rgba(255,255,255,.14)}
.stat span{display:block;color:rgba(255,255,255,.78);font-size:12px;font-weight:800;text-transform:uppercase}
.stat strong{display:block;margin-top:6px;font-size:24px}
.table-wrap{margin-top:24px;overflow:hidden;border:1px solid #dce6f3;border-radius:18px;background:#fff}
table{width:100%;border-collapse:collapse}
th,td{padding:14px 16px;text-align:left;vertical-align:top;border-bottom:1px solid #e8eef7}
th{color:#315078;background:#eef5ff;font-size:12px;text-transform:uppercase;font-weight:900}
th:last-child,td:last-child{width:150px}
tr:nth-child(even) td{background:#fbfdff}
a{color:#0f4fd7;font-weight:800;text-decoration:none}
.keyword-pill{display:inline-block;border-radius:999px;padding:4px 10px;margin:0 4px 4px 0;font-size:12px;font-weight:900;color:#0f766e;background:#dcfdfa}
.date-cell strong{display:block;font-size:14px;white-space:nowrap}
.date-cell span{display:inline-block;margin-top:6px;border-radius:999px;padding:4px 10px;color:#0f4fd7;background:#eaf1ff;font-size:12px;font-weight:900}
.footer{margin-top:18px;color:#61708a;font-size:12px}
@media (max-width:760px){.page{padding:18px}.stats{grid-template-columns:1fr}.table-wrap{overflow-x:auto}table{min-width:820px}}
"""


def render_html(rows, start, end, generated_at):
    esc = lambda value: html.escape(str(value), quote=True)
    body = []
    for row in rows:
        day, hour = format_when(row["when"])
        pills = "".join(f'<span class="keyword-pill">{esc(keyword)}</span>' for keyword in row["keywords"])
        body.append(
            f"<tr><td>{esc(row['source'])}</td>"
            f'<td><a href="{esc(row["url"])}" target="_blank" rel="noreferrer">{esc(row["title"])}</a></td>'
            f"<td>{pills}</td>"
            f'<td><div class="date-cell"><strong>{esc(day)}</strong><span>{esc(hour)}</span></div></td></tr>'
        )
    interval = interval_text(start, end)
    return f"""<!doctype html>
<html lang="az"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vizual.Az · Media Monitorinq Hesabatı</title><style>{STYLE}</style></head>
<body><main class="page">
<section class="hero">
<div class="brand"><img class="logo" src="{logo_uri()}" alt="Vizual.Az"><strong>Vizual.Az</strong></div>
<h1>Media Monitorinq Hesabatı</h1>
<p>Son 24 saat üzrə tapılan uyğun xəbər nəticələri.</p>
<div class="stats">
<div class="stat"><span>Interval</span><strong>{esc(interval)}</strong></div>
<div class="stat"><span>Nəticə sayı</span><strong>{len(rows)}</strong></div>
<div class="stat"><span>Hazırlandı</span><strong>{esc(generated_at)}</strong></div>
</div></section>
<section class="table-wrap"><table><thead><tr><th>Mənbə</th><th>Başlıq</th><th>Açar söz</th><th>Dərc vaxtı</th></tr></thead>
<tbody>{''.join(body)}</tbody></table></section>
<div class="footer">Vizual.Az tərəfindən avtomatik yaradılıb.</div>
</main></body></html>"""


def build_caption(rows, start, end):
    """Short summary message (HTML parse mode); the files carry the details."""
    return (
        "📰 <b>Vizual.Az · Gündəlik hesabat</b>\n"
        f"🕐 {interval_text(start, end)}\n"
        f"📌 {len(rows)} xəbər"
    )


def csv_text(value):
    """Text that a spreadsheet shows as written instead of reading it as a formula."""
    value = str(value or "")
    return f"'{value}" if len(value) > 1 and value[0] in "=+-@\t\r" else value


def build_csv(rows):
    """UTF-8 with BOM so Excel shows Azerbaijani letters correctly."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Mənbə", "Başlıq", "Açar söz", "Tarix", "Saat", "Link"])
    for row in rows:
        day, hour = format_when(row["when"])
        writer.writerow([
            csv_text(row["source"]), csv_text(row["title"]), csv_text(", ".join(row["keywords"])),
            day, hour, csv_text(row["url"]),
        ])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def build_pdf(rows, start, end, generated_at):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    for name, file in (("DejaVu", "DejaVuSans.ttf"), ("DejaVu-Bold", "DejaVuSans-Bold.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, os.path.join(HERE, "assets", file)))

    esc = lambda value: html.escape(str(value), quote=True)
    title = ParagraphStyle("t", fontName="DejaVu-Bold", fontSize=16, leading=20, textColor=colors.HexColor("#0f2a6b"))
    sub = ParagraphStyle("s", fontName="DejaVu", fontSize=9, leading=13, textColor=colors.HexColor("#61708a"))
    cell = ParagraphStyle("c", fontName="DejaVu", fontSize=8.5, leading=11.5)
    head = ParagraphStyle("h", parent=cell, fontName="DejaVu-Bold", textColor=colors.white)

    data = [[Paragraph(label, head) for label in ("Mənbə", "Başlıq", "Açar söz", "Tarix və saat")]]
    for row in rows:
        day, hour = format_when(row["when"])
        data.append(
            [
                Paragraph(esc(row["source"]), cell),
                Paragraph(f'<a href="{esc(row["url"])}" color="#0f4fd7">{esc(row["title"])}</a>', cell),
                Paragraph(esc(", ".join(row["keywords"])), cell),
                Paragraph(f"{esc(day)}<br/>{esc(hour)}", cell),
            ]
        )
    table = Table(data, colWidths=[28 * mm, 90 * mm, 34 * mm, 22 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1463ff")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f7ff")]),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#dce6f3")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title="Vizual.Az · Gündəlik hesabat", author="Vizual.Az")
    doc.build(
        [
            Paragraph("Vizual.Az · Gündəlik media hesabatı", title),
            Spacer(1, 3 * mm),
            Paragraph(f"{interval_text(start, end)} · {len(rows)} xəbər · Hazırlandı: {esc(generated_at)}", sub),
            Spacer(1, 5 * mm),
            table,
        ]
    )
    return buffer.getvalue()


def telegram_post(method, chat_id, **kwargs):
    """POST to the Telegram Bot API; returns True on success. Respects pause and DISABLE_TELEGRAM_SEND."""
    if sm.DISABLE_TELEGRAM_SEND or sm.notifications_paused() or not sm.BOT_TOKEN or not chat_id:
        return False
    try:
        with sm.TELEGRAM_LOCK:
            response = requests.post(
                f"https://api.telegram.org/bot{sm.BOT_TOKEN}/{method}",
                data=dict(kwargs.pop("data", {}), chat_id=chat_id),
                timeout=90,
                **kwargs,
            )
    except Exception as exc:
        print(f"Digest network_error: chat={chat_id} | {sm.redact_secrets(exc)}", flush=True)
        return False
    parsed = sm.parse_telegram_response(response)
    if not parsed["ok"]:
        print(f"Digest Telegram xətası: chat={chat_id} | {method} | {parsed['reason']} | {parsed['description'][:200]}", flush=True)
    return bool(parsed["ok"])


def send_report(chat_id, text, files):
    """The summary text first, then one album with the report files right below it."""
    if not telegram_post("sendMessage", chat_id, data={"text": text, "parse_mode": "HTML"}):
        return False
    media = []
    attachments = {}
    for index, (filename, content, mime) in enumerate(files):
        key = f"file{index}"
        media.append({"type": "document", "media": f"attach://{key}"})
        attachments[key] = (filename, content, mime)
    return telegram_post("sendMediaGroup", chat_id, data={"media": json.dumps(media)}, files=attachments)


def run(now=None):
    now = now or datetime.now(sm.BAKU_TZ)
    start, end = window_for(now)
    if not sm.supabase_ready():
        print("Supabase hazır deyil; digest buraxıldı.", flush=True)
        return 1
    if sm.notifications_paused():
        print("Bildirişlər dayandırılıb; digest göndərilmədi.", flush=True)
        return 0
    recipients = load_recipients()
    matches = load_window_matches(start, end)
    generated_at = now.astimezone(sm.BAKU_TZ).strftime("%d.%m.%Y %H:%M")
    sent = skipped = failed = 0
    for chat_id, monitor_ids in recipients.items():
        rows = build_rows(matches, monitor_ids)
        if not rows:
            skipped += 1
            continue
        base = f"vizual-{end:%Y-%m-%d}-gunluk"
        files = [
            (f"{base}.html", render_html(rows, start, end, generated_at).encode("utf-8"), "text/html"),
            (f"{base}.pdf", build_pdf(rows, start, end, generated_at), "application/pdf"),
            (f"{base}.csv", build_csv(rows), "text/csv"),
        ]
        if send_report(chat_id, build_caption(rows, start, end), files):
            sent += 1
        else:
            failed += 1
    print(
        json.dumps({"window": [start.isoformat(), end.isoformat()], "chats": len(recipients),
                    "sent": sent, "no_matches": skipped, "failed": failed}),
        flush=True,
    )
    return 1 if failed and not sent else 0


if __name__ == "__main__":
    sys.exit(run())
