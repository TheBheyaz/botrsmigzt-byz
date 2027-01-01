import datetime
import json
import os
import re
import smtplib
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

SEEN_FILE = Path("seen_links.json")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def get_candidate_urls():
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3)))
    date_str = now.strftime("%Y%m%d")
    return [
        "https://www.resmigazete.gov.tr/",
        f"https://www.resmigazete.gov.tr/eskiler/{now.year}/{now.month:02d}/{date_str}.htm",
    ]


def fetch_html():
    for url in get_candidate_urls():
        try:
            resp = requests.get(url, headers=HEADERS, timeout=25)
            print(f"DENENEN URL: {url} -> HTTP {resp.status_code}, boyut: {len(resp.text)}")
            if resp.status_code == 200 and len(resp.text) > 500:
                return url, resp.text
        except requests.RequestException as exc:
            print(f"DENENEN URL: {url} -> HATA: {exc}")
            continue
    return None, None


def load_seen():
    if SEEN_FILE.exists():
        try:
            return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
        except Exception:
            return set()
    return set()


def save_seen(seen_set):
    trimmed = list(seen_set)[-1000:]
    SEEN_FILE.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")


def send_email(subject, body):
    sender = os.environ.get("MAIL_SENDER", "").strip()
    password = os.environ.get("MAIL_PASSWORD", "").strip()
    recipient = os.environ.get("MAIL_TO", "").strip() or sender

    if not sender or not password or not recipient:
        print("Mail bilgileri eksik, konsola yazdiriliyor:\n" + body)
        return

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
        server.login(sender, password)
        server.sendmail(sender, [recipient], msg.as_string())


def main():
    base_url, html = fetch_html()
    if not html:
        send_email(
            "Resmi Gazete Bot Uyarisi: Sayfaya Ulasilamadi",
            "Resmi Gazete sayfasina bugun ulasilamadi (zaman asimi veya koruma).",
        )
        return

    soup = BeautifulSoup(html, "html.parser")
    all_links = soup.find_all("a", href=True)
    print(f"SECILEN SAYFA: {base_url} | Toplam link: {len(all_links)}")

    raw_filters = os.environ.get("ALAN_FILTRESI", "").strip()
    area_filters = [f.strip().lower() for f in raw_filters.split(",") if f.strip()]

    seen = load_seen()
    matches = []

    for a in all_links:
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        href = urljoin(base_url, a["href"].strip())
        haystack = f"{title} {href}".lower()

        if "araştırma görevlisi" not in haystack and "arastirma gorevlisi" not in haystack:
            continue
        if area_filters and not any(af in haystack for af in area_filters):
            continue
        if href in seen:
            continue

        seen.add(href)
        matches.append((title or "Ilan", href))

    save_seen(seen)
    print(f"Yeni eslesme sayisi: {len(matches)}")

    if matches:
        lines = [f"Resmi Gazete - {len(matches)} yeni Arastirma Gorevlisi ilani:\n"]
        for title, href in matches[:30]:
            lines.append(f"- {title}\n  {href}")
        send_email(
            f"Resmi Gazete: {len(matches)} Yeni Arastirma Gorevlisi Ilani",
            "\n".join(lines),
        )
    else:
        print("Yeni eslesme bulunamadi.")


if __name__ == "__main__":
    main()
