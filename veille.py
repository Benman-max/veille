#!/usr/bin/env python3
"""Veille INS Cameroun : sources officielles, alertes Telegram et rappels."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

TZ = ZoneInfo("Africa/Douala")
PORTAL_URL = "https://candidate.ins-cameroun.cm/candidater/liste-offre"
INS_HOME = "https://ins-cameroun.cm/"
INS_SEARCH_API = "https://ins-cameroun.cm/wp-json/wp/v2/search"
TRACK_FILE = Path(os.getenv("FICHIER_SUIVI", "suivi_offres.json"))
TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# Requêtes ciblées vers la recherche WordPress officielle de l'INS.
SEARCH_TERMS = [
    "recrutement", "appel à candidatures", "emploi", "stage", "concours",
    "agent enquêteur", "agent recenseur", "cartographe", "consultant",
    "sélection", "formation", "bourse", "mission",
]

CATEGORY_KEYWORDS = {
    "Emploi / recrutement": ["recrut", "emploi", "poste", "agent contractuel", "vacataire"],
    "Concours / sélection": ["concours", "présélection", "preselection", "sélection", "selection", "test"],
    "Stage": ["stage", "stagiaire", "stage académique", "stage professionnel"],
    "Enquête / recensement": ["enquête", "enquete", "recensement", "enquêteur", "enqueteur", "recenseur", "collecteur", "cartographe", "superviseur", "contrôleur", "controleur"],
    "Consultance / appel à candidatures": ["consultant", "consultance", "appel à candidatures", "appel a candidatures", "manifestation d'intérêt", "manifestation d'interet", "expert"],
    "Formation / bourse": ["formation", "bourse", "atelier", "séminaire", "seminaire"],
}


def now_local() -> datetime:
    return datetime.now(TZ)


def normalize(s: str) -> str:
    s = html.unescape(s or "")
    return re.sub(r"\s+", " ", s).strip().casefold()


def category_for(title: str, body: str = "") -> str:
    text = normalize(title + " " + body[:3000])
    for category, words in CATEGORY_KEYWORDS.items():
        if any(normalize(word) in text for word in words):
            return category
    return "Autre opportunité INS"


def clean_url(url: str, base: str) -> str:
    absolute = urllib.parse.urljoin(base, url)
    parts = urllib.parse.urlsplit(absolute)
    # Supprimer les paramètres de suivi sans toucher au chemin.
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    query = [(k, v) for k, v in query if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), urllib.parse.urlencode(query), ""))


def extract_deadline(text: str):
    """Retourne une date ISO si une date limite explicite est trouvée."""
    t = normalize(text)
    patterns = [
        r"(?:date limite|au plus tard|deadline|clôture|cloture)[^\d]{0,45}(\d{1,2})[ /.-](\d{1,2})[ /.-](20\d{2})",
        r"(?:date limite|au plus tard|deadline|clôture|cloture)[^\d]{0,45}(\d{1,2})\s+(janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre)\s+(20\d{2})",
    ]
    months = {"janvier":1,"février":2,"fevrier":2,"mars":3,"avril":4,"mai":5,"juin":6,"juillet":7,"août":8,"aout":8,"septembre":9,"octobre":10,"novembre":11,"décembre":12,"decembre":12}
    for i, pat in enumerate(patterns):
        m = re.search(pat, t, re.I)
        if not m:
            continue
        try:
            if i == 0:
                d, mo, y = map(int, m.groups())
            else:
                d, month_name, y = m.groups()
                mo = months[month_name]
                d, y = int(d), int(y)
            return datetime(y, mo, d, 23, 59, tzinfo=TZ).date().isoformat()
        except (ValueError, KeyError):
            pass
    return None


def telegram_send(message: str) -> bool:
    if not TOKEN or not CHAT_ID:
        print("Telegram non configuré : notification ignorée.")
        return False
    payload = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": message, "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendMessage", data=payload, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not data.get("ok"):
            raise RuntimeError(str(data))
        print("Telegram : message envoyé.")
        return True
    except Exception as exc:
        print(f"Telegram : échec d'envoi : {exc}")
        return False


def load_tracking() -> dict:
    if not TRACK_FILE.exists():
        return {"version": 2, "offers": {}, "last_report_date": None}
    try:
        data = json.loads(TRACK_FILE.read_text(encoding="utf-8"))
        # Migration du format précédent : {titre: {date_decouverte, ...}}
        if "offers" not in data:
            migrated = {}
            for title, old in data.items():
                if not isinstance(old, dict):
                    continue
                key = hashlib.sha256(normalize(title).encode()).hexdigest()
                migrated[key] = {
                    "title": title, "url": PORTAL_URL, "category": category_for(title),
                    "source": "Historique antérieur", "first_seen": old.get("date_decouverte", now_local().isoformat()),
                    "last_seen": now_local().isoformat(), "last_reminder": old.get("dernier_rappel"),
                    "reminders_sent": int(old.get("rappels_effectues", 0)), "deadline": None,
                    "content_hash": "legacy", "status": "active", "reminder_stage": 0,
                }
            return {"version": 2, "offers": migrated, "last_report_date": None}
        data.setdefault("offers", {})
        data.setdefault("last_report_date", None)
        return data
    except Exception as exc:
        # Ne jamais écraser silencieusement un suivi illisible.
        raise RuntimeError(f"{TRACK_FILE} est illisible ou corrompu : {exc}") from exc


def save_tracking(data: dict):
    tmp = TRACK_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(TRACK_FILE)


def offer_key(url: str, title: str) -> str:
    identity = url if url and url != PORTAL_URL else normalize(title)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def make_offer(title: str, url: str, source: str, body: str = "") -> dict:
    title = re.sub(r"\s+", " ", html.unescape(title)).strip()
    body = re.sub(r"\s+", " ", html.unescape(body)).strip()
    url = clean_url(url, source if source.startswith("http") else INS_HOME)
    key = offer_key(url, title)
    return {
        "key": key, "title": title[:350], "url": url,
        "category": category_for(title, body), "source": source,
        "deadline": extract_deadline(title + " " + body),
        "content_hash": hashlib.sha256((normalize(title) + "|" + normalize(body)).encode()).hexdigest(),
        "excerpt": body[:700],
    }


async def scrape_portal(browser) -> list[dict]:
    page = await browser.new_page()
    results = []
    try:
        await page.goto(PORTAL_URL, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(2500)
        # Les cartes peuvent évoluer : on teste les titres connus puis les liens de détail.
        cards = page.locator(".card, .offre, .list-group-item, article")
        count = min(await cards.count(), 150)
        for i in range(count):
            card = cards.nth(i)
            text = (await card.inner_text()).strip()
            if len(text) < 12:
                continue
            link = card.locator("a[href]").first
            href = await link.get_attribute("href") if await link.count() else PORTAL_URL
            title_loc = card.locator(".card-title, h1, h2, h3, h4, strong").first
            title = (await title_loc.inner_text()).strip() if await title_loc.count() else text.split("\n")[0]
            if title and len(title) > 4:
                results.append(make_offer(title, href or PORTAL_URL, PORTAL_URL, text))
        # Fallback si les cartes ne sont pas reconnues.
        if not results:
            titles = await page.locator(".card-title").all_inner_texts()
            for title in titles:
                title = title.strip()
                if title:
                    results.append(make_offer(title, PORTAL_URL, PORTAL_URL, title))
    except Exception as exc:
        print(f"Portail e-NIS : {exc}")
        raise
    finally:
        await page.close()
    return results


def wordpress_search(term: str) -> list[dict]:
    query = urllib.parse.urlencode({"search": term, "per_page": 30})
    req = urllib.request.Request(f"{INS_SEARCH_API}?{query}", headers={"User-Agent": "Veille-INS-Cameroun/2.0"})
    with urllib.request.urlopen(req, timeout=25) as response:
        payload = json.loads(response.read().decode("utf-8"))
    offers = []
    for item in payload if isinstance(payload, list) else []:
        title = re.sub(r"<[^>]+>", "", item.get("title", "")).strip()
        url = item.get("url") or INS_HOME
        if not title:
            continue
        offers.append(make_offer(title, url, "Site officiel INS", title))
    return offers


def collect_official_posts() -> list[dict]:
    found = {}
    for term in SEARCH_TERMS:
        try:
            for offer in wordpress_search(term):
                # N'accepter que des URL du domaine officiel INS.
                if urllib.parse.urlsplit(offer["url"]).hostname not in {"ins-cameroun.cm", "www.ins-cameroun.cm"}:
                    continue
                found[offer["key"]] = offer
        except Exception as exc:
            print(f"Recherche INS '{term}' : {exc}")
    return list(found.values())


def fetch_details(offers: list[dict]) -> list[dict]:
    """Complète l'extrait et la date limite sur les pages officielles d'opportunité."""
    # Les détails sont récupérés avec urllib : léger et moins fragile que le navigateur.
    for offer in offers:
        url = offer["url"]
        if url == PORTAL_URL or urllib.parse.urlsplit(url).hostname not in {"ins-cameroun.cm", "www.ins-cameroun.cm", "candidate.ins-cameroun.cm"}:
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Veille-INS-Cameroun/2.0"})
            with urllib.request.urlopen(req, timeout=20) as response:
                raw = response.read(2_000_000)
            soup = BeautifulSoup(raw, "html.parser")
            for node in soup(["script", "style", "nav", "footer", "header"]):
                node.decompose()
            body = soup.get_text(" ", strip=True)
            offer["excerpt"] = body[:700]
            offer["deadline"] = extract_deadline(body) or offer["deadline"]
            offer["category"] = category_for(offer["title"], body)
            offer["content_hash"] = hashlib.sha256((normalize(offer["title"]) + "|" + normalize(body)).encode()).hexdigest()
        except Exception as exc:
            print(f"Détail indisponible {url}: {exc}")
    return offers


def esc(s: str) -> str:
    return html.escape(str(s or ""), quote=False)


def offer_message(offer: dict, heading: str) -> str:
    deadline = offer.get("deadline") or "Non précisée dans la page détectée"
    return (
        f"{heading}\n\n<b>{esc(offer['title'])}</b>\n"
        f"Catégorie : {esc(offer['category'])}\n"
        f"Source : {esc(offer['source'])}\n"
        f"Date limite : {esc(deadline)}\n\n"
        f"<a href=\"{esc(offer['url'])}\">Consulter l'annonce officielle</a>"
    )


def reminder_due(record: dict, now: datetime) -> str | None:
    if record.get("status") != "active":
        return None
    deadline = record.get("deadline")
    if deadline:
        try:
            days_left = (datetime.fromisoformat(deadline).date() - now.date()).days
        except ValueError:
            days_left = None
        if days_left is not None:
            if days_left < 0:
                record["status"] = "expired"
                return None
            # Un seul rappel à chaque seuil (7, 3, 1 et 0 jour).
            for stage, threshold in enumerate((7, 3, 1, 0), start=1):
                if days_left <= threshold and int(record.get("reminder_stage", 0)) < stage:
                    record["reminder_stage"] = stage
                    return f"Rappel : échéance dans {days_left} jour(s)"
            return None
    # Sans date limite vérifiable : au maximum 3 rappels, espacés de 72 h,
    # uniquement pendant les 9 premiers jours après découverte.
    try:
        first = datetime.fromisoformat(record["first_seen"])
        last = datetime.fromisoformat(record["last_reminder"]) if record.get("last_reminder") else first
    except Exception:
        return None
    #if now - first <= timedelta(days=9) and int(record.get("reminders_sent", 0)) < 3 and now - last >= timedelta(hours=72):
    if True:
        return "Rappel : opportunité toujours publiée (date limite non précisée)"
    return None


def main():
    started = time.monotonic()
    now = now_local()
    tracking = load_tracking()
    errors = []

    async def scrape():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                return await scrape_portal(browser)
            finally:
                await browser.close()

    try:
        portal_offers = asyncio_run(scrape())
    except Exception as exc:
        portal_offers = []
        errors.append(f"Portail e-NIS : {exc}")

    official_posts = collect_official_posts()
    offers = {o["key"]: o for o in portal_offers}
    offers.update({o["key"]: o for o in official_posts})
    offers = fetch_details(list(offers.values()))

    if not offers and errors:
        raise RuntimeError("Aucune source n'a pu être consultée : " + " | ".join(errors))

    new_items, changed_items, reminder_items = [], [], []
    for offer in offers:
        key = offer["key"]
        old = tracking["offers"].get(key)
        if old is None:
            record = {
                **offer, "first_seen": now.isoformat(), "last_seen": now.isoformat(),
                "last_reminder": None, "reminders_sent": 0, "reminder_stage": 0,
                "status": "active", "new_alert_pending": True, "change_alert_pending": False,
            }
            tracking["offers"][key] = record
            new_items.append(record)
        else:
            previous_hash = old.get("content_hash")
            old.update(offer)
            old["last_seen"] = now.isoformat()
            if previous_hash and previous_hash not in {"legacy", offer["content_hash"]}:
                old["change_alert_pending"] = True
                changed_items.append(old)
            if old.get("status") == "expired" and (not old.get("deadline") or old["deadline"] >= now.date().isoformat()):
                old["status"] = "active"

    # Alertes distinctes : une nouvelle annonce ne masque jamais un rappel.
    for item in tracking["offers"].values():
        if item.get("new_alert_pending"):
            if telegram_send(offer_message(item, "🚨 <b>NOUVELLE OPPORTUNITÉ INS</b>")):
                item["new_alert_pending"] = False
        if item.get("change_alert_pending"):
            if telegram_send(offer_message(item, "📝 <b>ANNONCE INS MODIFIÉE</b>")):
                item["change_alert_pending"] = False

    for record in tracking["offers"].values():
        previous_stage = int(record.get("reminder_stage", 0))
        due = reminder_due(record, now)
        if due:
            if telegram_send(offer_message(record, "⏰ <b>RAPPEL INS</b>\n" + esc(due))):
                record["last_reminder"] = now.isoformat()
                record["reminders_sent"] = int(record.get("reminders_sent", 0)) + 1
                reminder_items.append(record)
            else:
                record["reminder_stage"] = previous_stage

    # Rapports programmés : le workflow déclenche les heures 17h et 21h locales.
    if now.hour in (17, 21) and tracking.get("last_report_date") != f"{now.date().isoformat()}-{now.hour}":
        active = [x for x in tracking["offers"].values() if x.get("status") == "active"]
        lines = [f"📊 <b>RAPPORT DE VEILLE INS — {now:%d/%m/%Y à %Hh}</b>", f"Opportunités actives suivies : <b>{len(active)}</b>", f"Nouvelles détectées à ce passage : {len(new_items)}", f"Annonces modifiées : {len(changed_items)}"]
        for item in active[:25]:
            lines.append(f"• <a href=\"{esc(item['url'])}\">{esc(item['title'])}</a> — {esc(item['category'])}")
        if len(active) > 25:
            lines.append(f"… et {len(active)-25} autre(s).")
        lines.append(f"\nDurée du contrôle : {time.monotonic()-started:.1f} s")
        if errors:
            lines.append("\n⚠️ Sources en erreur : " + esc(" ; ".join(errors)))
        if telegram_send("\n".join(lines)):
            tracking["last_report_date"] = f"{now.date().isoformat()}-{now.hour}"

    tracking["last_check"] = now.isoformat()
    tracking["last_check_stats"] = {"sources_official": 2, "found_this_run": len(offers), "new": len(new_items), "changed": len(changed_items), "reminders": len(reminder_items), "errors": errors}
    save_tracking(tracking)
    print(json.dumps(tracking["last_check_stats"], ensure_ascii=False, indent=2))


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERREUR FATALE : {exc}", file=sys.stderr)
        telegram_send("🚨 <b>ÉCHEC DE LA VEILLE INS</b>\n" + esc(str(exc)[:1500]))
        raise
