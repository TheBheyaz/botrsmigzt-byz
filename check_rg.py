import datetime
import io
import json
import os
import re
import smtplib
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

SEEN_FILE = Path("seen_links.json")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}
# Varsayilan kelimeler: "arastirma gorevlisi" VEYA "psikoloji" (veya ikisi birlikte)
DEFAULT_KEYWORDS = ("araştırma görevlisi", "arastirma gorevlisi", "psikoloji")


def normalize_tr(text):
    text = (text or "").lower()
    replacements = {
        "ı": "i",
        "İ": "i",
        "ğ": "g",
        "ü": "u",
        "ş": "s",
        "ö": "o",
        "ç": "c",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return re.sub(r"\s+", " ", text).strip()


def get_candidate_urls():
    tz = datetime.timezone(datetime.timedelta(hours=3))
    now = datetime.datetime.now(tz)
    test_date = os.environ.get("TEST_TARIH", "").strip()

    if re.fullmatch(r"\d{8}", test_date):
        y, m, d = test_date[:4], test_date[4:6], test_date[6:8]
        return [
            f"https://www.resmigazete.gov.tr/eskiler/{y}/{m}/{test_date}.htm",
        ]

    date_str = now.strftime("%Y%m%d")
    return [
        "https://www.resmigazete.gov.tr/",
        f"https://www.resmigazete.gov.tr/eskiler/{now.year}/{now.month:02d}/{date_str}.htm",
    ]


def fetch_response(url):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=25)
        if resp.status_code == 200 and len(resp.content) > 500:
            return resp
    except requests.RequestException:
        pass
    return None


def extract_pdf_text(content):
    if not PdfReader:
        return ""
    try:
        reader = PdfReader(io.BytesIO(content))
        parts = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        return "\n".join(parts)
    except Exception:
        return ""


def load_seen():
    if SEEN_FILE.exists():
        try:
            return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
        except Exception:
            return set()
    return set()


def save_seen(seen_set):
    trimmed = list(seen_set)[-2000:]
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


def is_pdf_url(url, content_type=""):
    return ".pdf" in url.lower() or "application/pdf" in (content_type or "").lower()


def collect_links(base_url, html_text):
    soup = BeautifulSoup(html_text, "html.parser")
    links = []
    seen = set()
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip()).split("#")[0]
        if href in seen:
            continue
        seen.add(href)
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)) or "Baglanti"
        links.append((title, href))
    return links


def find_matched_keywords(text, keywords):
    norm_raw = re.sub(r"\s+", " ", (text or "")).lower()
    norm_ascii = normalize_tr(text)
    found = []
    for kw in keywords:
        kw_raw = kw.lower().strip()
        kw_ascii = normalize_tr(kw)
        if (kw_raw and kw_raw in norm_raw) or (kw_ascii and kw_ascii in norm_ascii):
            label = "araştırma görevlisi" if "arastirma gorevlisi" in kw_ascii else kw_raw
            if label not in found:
                found.append(label)
    return found


def main():
    base_url = None
    main_resp = None
    for url in get_candidate_urls():
        resp = fetch_response(url)
        print(f"DENENEN URL: {url} -> {'HTTP 200' if resp else 'ERISILEMEDI'}")
        if resp:
            base_url = url
            main_resp = resp
            break

    if not main_resp:
        send_email(
            "Resmi Gazete Bot Uyarisi: Sayfaya Ulasilamadi",
            "Resmi Gazete sayfasina bugun ulasilamadi.",
        )
        return

    main_resp.encoding = main_resp.apparent_encoding or "utf-8"
    main_links = collect_links(base_url, main_resp.text)

    # 1) "Cesitli Ilanlar" baglantisini bul
    cesitli_urls = []
    for title, href in main_links:
        t_norm = normalize_tr(title)
        h_norm = normalize_tr(href)
        if any(k in t_norm for k in ("cesitli ilanlar", "ilanlar")) or "ilan" in h_norm:
            if href not in cesitli_urls:
                cesitli_urls.append(href)

    print(f"CESITLI ILANLAR SAYFA SAYISI: {len(cesitli_urls)}")

    # 2) Cesitli Ilanlar sayfalarindan PDF linklerini topla
    pdf_candidates = []
    seen_pdf = set()
    visited_pages = set()

    queue = list(cesitli_urls[:5])
    while queue and len(visited_pages) < 10:
        page_url = queue.pop(0)
        if page_url in visited_pages:
            continue
        visited_pages.add(page_url)

        resp = fetch_response(page_url)
        if not resp:
            continue

        ct = resp.headers.get("Content-Type", "")
        if is_pdf_url(page_url, ct):
            if page_url not in seen_pdf:
                seen_pdf.add(page_url)
                pdf_candidates.append(("Ilan PDF", page_url))
            continue

        resp.encoding = resp.apparent_encoding or "utf-8"
        page_links = collect_links(page_url, resp.text)
        for title, href in page_links:
            if is_pdf_url(href):
                if href not in seen_pdf:
                    seen_pdf.add(href)
                    pdf_candidates.append((title, href))
            elif "resmigazete.gov.tr" in href and href not in visited_pages and len(queue) < 15:
                if any(w in normalize_tr(f"{title} {href}") for w in ("ilan", "universite", "kadro", "tarih")):
                    queue.append(href)

    print(f"BULUNAN PDF SAYISI: {len(pdf_candidates)}")

    # Istege bagli ek kelimeler varsa (ve/veya mantigina) ekle
    raw_filters = os.environ.get("ALAN_FILTRESI", "").strip()
    extra_filters = [f.strip().lower() for f in raw_filters.split(",") if f.strip()]
    keywords = list(DEFAULT_KEYWORDS) + extra_filters

    seen = load_seen()
    matches = []

    checked_pdfs = 0
    for title, pdf_url in pdf_candidates[:60]:
        if pdf_url in seen:
            continue
        resp = fetch_response(pdf_url)
        if not resp:
            continue
        checked_pdfs += 1
        pdf_text = extract_pdf_text(resp.content)

        matched_kws = find_matched_keywords(f"{title} {pdf_url} {pdf_text}", keywords)
        if matched_kws:
            seen.add(pdf_url)
            matches.append((title, pdf_url, matched_kws))

    save_seen(seen)
    print(f"INCELENEN PDF SAYISI: {checked_pdfs} | Yeni eslesme sayisi: {len(matches)}")

    if matches:
        lines = [f"Resmi Gazete - Cesitli Ilanlar PDF ({len(matches)} yeni eslesme):\n"]
        for title, pdf_url, matched_kws in matches[:40]:
            kw_text = ", ".join(matched_kws)
            lines.append(f"- [{kw_text}] {title}\n  {pdf_url}")
        send_email(
            f"Resmi Gazete: {len(matches)} Yeni Ilan (Arastirma Gorevlisi / Psikoloji)",
            "\n".join(lines),
        )
    else:
        print("Yeni eslesme bulunamadi.")


if __name__ == "__main__":
    main()
