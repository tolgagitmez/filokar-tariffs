"""
FiloKâr Otomatik Dinamik Tarife Güncelleyici (Nihai Sürüm)
- 81 il paralel Opet motorin çekimi + Petrol Ofisi İstanbul yedeği
- KGM / YİD köprü & otoyol tablo tarayıcısı (BeautifulSoup + anomali koruması)
- İDO & Gestaş feribot/Ro-Ro kontrolü
- TCMB canlı USD/EUR kuru + bakım endeksi + AdBlue otomatik ölçekleme
- data/tariff_history.json zam günlüğü + opsiyonel Telegram bildirimi
"""
from __future__ import annotations

import time
import argparse
import concurrent.futures
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent.parent
TARIFF_PATH = BASE_DIR / "data" / "tariffs.json"
HISTORY_PATH = BASE_DIR / "data" / "tariff_history.json"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) FiloKarTariffBot/9.0"

CITY_TO_PLATE: dict[str, int] = {
    "Adana": 1, "Adıyaman": 2, "Afyonkarahisar": 3, "Ağrı / Gürbulak": 4,
    "Amasya": 5, "Ankara": 6, "OSTİM / Kazan Lojistik (Ankara)": 6,
    "Antalya": 7, "Artvin / Sarp": 8, "Sarp Sınır Kapısı (Artvin)": 8,
    "Aydın": 9, "Balıkesir": 10, "Bandırma Limanı (Balıkesir)": 10,
    "Bilecik": 11, "Bingöl": 12, "Bitlis": 13, "Bolu": 14, "Burdur": 15,
    "Bursa": 16, "Gemlik Limanı / OSB (Bursa)": 16, "Çanakkale": 17,
    "Çankırı": 18, "Çorum": 19, "Denizli": 20, "Diyarbakır": 21,
    "Edirne / Kapıkule": 22, "İpsala Sınır Kapısı (Edirne)": 22,
    "Hamzabeyli Sınır Kapısı (Edirne)": 22, "Elazığ": 23, "Erzincan": 24,
    "Erzurum": 25, "Eskişehir": 26, "Gaziantep": 27, "Gaziantep 5. OSB": 27,
    "Giresun": 28, "Gümüşhane": 29, "Hakkari": 30,
    "Hatay / İskenderun": 31, "İskenderun Limanı (Hatay)": 31,
    "Cilvegözü Sınır Kapısı (Hatay)": 31, "Isparta": 32,
    "Mersin": 33, "Mersin Limanı (MIP)": 33,
    "İstanbul (Avrupa)": 34, "İstanbul (Anadolu / Gebze)": 34,
    "Ambarlı Limanı (İstanbul)": 34, "İzmir": 35,
    "Aliağa / Nemport Limanı (İzmir)": 35,
    "Çeşme Ulusoy Ro-Ro Limanı (İzmir)": 35,
    "Kars": 36, "Kastamonu": 37, "Kayseri": 38, "Kırklareli": 39,
    "Kırşehir": 40, "Kocaeli / İzmit": 41, "Gebze / Dilovası OSB (Kocaeli)": 41,
    "Konya": 42, "Kütahya": 43, "Malatya": 44, "Manisa": 45,
    "Kahramanmaraş": 46, "Mardin": 47, "Muğla": 48, "Muş": 49,
    "Nevşehir": 50, "Niğde": 51, "Ordu": 52, "Rize": 53, "Sakarya": 54,
    "Samsun": 55, "Siirt": 56, "Sinop": 57, "Sivas": 58,
    "Tekirdağ / Çorlu": 59, "Çerkezköy / Çorlu OSB (Tekirdağ)": 59,
    "Tokat": 60, "Trabzon": 61, "Tunceli": 62, "Şanlıurfa": 63, "Uşak": 64,
    "Van": 65, "Yozgat": 66, "Zonguldak": 67, "Aksaray": 68, "Bayburt": 69,
    "Karaman": 70, "Kırıkkale": 71, "Batman": 72,
    "Şırnak / Habur": 73, "Habur Sınır Kapısı (Şırnak)": 73,
    "Bartın": 74, "Ardahan": 75, "Iğdır": 76, "Yalova": 77, "Karabük": 78,
    "Kilis": 79, "Osmaniye": 80, "Düzce": 81,
}

TOLL_MATCHERS: dict[str, list[str]] = {
    "yss": ["yavuz sultan selim"],
    "osmangazi": ["osmangazi"],
    "canakkale1915": ["1915 çanakkale", "1915 canakkale"],
    "o3_avrupa": ["mahmutbey", "edirne"],
    "o4_anadolu": ["çamlıca", "akıncı"],
    "o5_gebze_bursa": ["gebze", "orhangazi", "izmir"],
    "o7_kmo_avrupa": ["kınalı", "odayeri"],
    "o7_kmo_anadolu": ["kurtköy", "akyazı"],
}

FERRY_SOURCES: list[dict] = [
    {
        "id": "eskihisar_topcular",
        "url": "https://www.ido.com.tr/eskihisar-topcular-ucret-tarifesi",
        "keywords": ["tır", "çekici", "kamyon"],
    },
    {
        "id": "gelibolu_lapseki",
        "url": "https://www.gdu.com.tr/ucret-tarifesi",
        "keywords": ["tır", "çekici", "ağır vasıta"],
    },
]


def fetch_text(url: str, timeout: int = 12) -> str:
    proxy_base = os.getenv("PROXY_BASE_URL", "").strip()
    target_url = f"{proxy_base}?url={urllib.parse.quote(url, safe='')}" if proxy_base else url
    req = urllib.request.Request(
        target_url,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "tr-TR,tr;q=0.9"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def parse_tr_float(raw: str) -> float | None:
    cleaned = re.sub(r"[^\d,\.]", "", raw.strip())
    if not cleaned:
        return None
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif cleaned.count(".") == 1 and len(cleaned.split(".")[1]) == 3:
        cleaned = cleaned.replace(".", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _fetch_single_opet_plate(plate: int) -> tuple[int, float | None]:
    url = f"https://api.opet.com.tr/api/fuelprices/prices?ProvinceCode={plate}&IncludeAllProducts=false"
    for attempt in range(2):
        try:
            data = json.loads(fetch_text(url, timeout=15))
            districts = data if isinstance(data, list) else data.get("data", [])
            for dist in districts:
                for prod in dist.get("prices", []):
                    pname = str(prod.get("productName", "")).upper()
                    if "MOTOR" in pname or "DIESEL" in pname or "ULTRAFORCE" in pname:
                        val = float(prod.get("amount", 0))
                        if 40.0 <= val <= 250.0:
                            return plate, round(val, 2)
        except Exception:
            if attempt == 0:
                time.sleep(0.6)
    return plate, None


def fetch_all_provinces_diesel() -> dict[int, float]:
    plate_prices: dict[int, float] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        for plate, price in ex.map(_fetch_single_opet_plate, range(1, 82)):
            if price is not None:
                plate_prices[plate] = price
    return plate_prices

def fetch_direct_text(url: str, timeout: int = 12) -> str:
    """Proxy kullanmadan doğrudan istek atar (yurtdışına açık kaynaklar için)."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
            "Accept-Language": "tr-TR,tr;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def fetch_fallback_istanbul_diesel() -> tuple[float | None, str]:
    """Yurtdışına açık kaynaklardan İstanbul (Avrupa) motorin fiyatını çeker."""
    # 1. Kaynak: Doviz.com Akaryakıt
    try:
        soup = BeautifulSoup(
            fetch_direct_text("https://www.doviz.com/akaryakit-fiyatlari/istanbul-avrupa", timeout=12),
            "html.parser",
        )
        for row in soup.find_all("tr"):
            text = row.get_text(" ", strip=True).lower()
            if any(k in text for k in ("opet", "petrol ofisi", "shell", "bp", "aytemiz")):
                nums = [parse_tr_float(c.get_text(" ", strip=True)) for c in row.find_all("td")]
                valid = [n for n in nums if n and 40.0 <= n <= 250.0]
                if len(valid) >= 2:
                    return round(valid[1], 2), "doviz_com"
    except Exception:
        pass

    # 2. Kaynak: Bigpara Akaryakıt
    try:
        soup = BeautifulSoup(
            fetch_direct_text("https://bigpara.hurriyet.com.tr/akaryakit-fiyatlari/", timeout=12),
            "html.parser",
        )
        for row in soup.find_all("tr"):
            text = row.get_text(" ", strip=True).lower()
            if "istanbul" in text and "avrupa" in text:
                nums = [parse_tr_float(c.get_text(" ", strip=True)) for c in row.find_all("td")]
                valid = [n for n in nums if n and 40.0 <= n <= 250.0]
                if len(valid) >= 2:
                    return round(valid[1], 2), "bigpara"
    except Exception:
        pass

    # 3. Kaynak: Petrol Ofisi
    try:
        soup = BeautifulSoup(
            fetch_direct_text("https://www.petrolofisi.com.tr/akaryakit-fiyatlari/istanbul-akaryakit-fiyatlari", timeout=10),
            "html.parser",
        )
        for row in soup.find_all("tr"):
            text = row.get_text(" ", strip=True).lower()
            if "avrupa" in text or "beşiktaş" in text:
                nums = [parse_tr_float(c.get_text(" ", strip=True)) for c in row.find_all("td")]
                valid = [n for n in nums if n and 40.0 <= n <= 250.0]
                if len(valid) >= 2:
                    return round(valid[1], 2), "petrol_ofisi"
    except Exception:
        pass

    return None, "failed"


def is_sane_toll_update(old_c4: int, old_c5: int, new_c4: int, new_c5: int) -> bool:
    if new_c4 <= 0 or new_c5 <= 0 or new_c4 > new_c5:
        return False
    if old_c4 > 0 and not (0.75 * old_c4 <= new_c4 <= 2.20 * old_c4):
        return False
    if old_c5 > 0 and not (0.75 * old_c5 <= new_c5 <= 2.20 * old_c5):
        return False
    return True


def _extract_toll_rows_from_html(html: str, current_map: dict[str, dict]) -> dict[str, dict[str, int]]:
    soup = BeautifulSoup(html, "html.parser")
    updates: dict[str, dict[str, int]] = {}
    price_cell_re = re.compile(r"^\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?\s*(?:TL|₺)?$", re.IGNORECASE)

    for row in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
        if len(cells) < 5:
            continue
        row_text = " ".join(cells).lower()
        for toll_id, keywords in TOLL_MATCHERS.items():
            if toll_id in updates or toll_id not in current_map:
                continue
            if not all(k in row_text for k in keywords):
                continue
            price_nums = [
                int(round(parse_tr_float(c)))
                for c in cells
                if price_cell_re.match(c) and parse_tr_float(c) is not None
            ]
            # 1., 2., 3., 4., 5. sınıf sırasıyla gelir -> index 3 = 4. sınıf, index 4 = 5. sınıf
            if len(price_nums) >= 5:
                c4, c5 = price_nums[3], price_nums[4]
                old_t = current_map[toll_id]
                if is_sane_toll_update(old_t["class4"], old_t["class5"], c4, c5):
                    updates[toll_id] = {"class4": c4, "class5": c5}
    return updates


def fetch_kgm_tolls(current_tolls: list[dict]) -> tuple[dict[str, dict[str, int]], str]:
    current_map = {t["id"]: t for t in current_tolls}

    # 1. Resmî KGM kaynağı
    try:
        html = fetch_text("https://www.kgm.gov.tr/Sayfalar/KGM/SiteTr/Otoyollar/OtoyolGecisUcretleri.aspx", timeout=12)
        updates = _extract_toll_rows_from_html(html, current_map)
        if updates:
            return updates, f"kgm_ok ({len(updates)} matched)"
    except Exception:
        pass

    # 2. Yurtdışına açık yedek kaynak (KGM + YİD köprü ve otoyolları tek sayfada)
    try:
        html = fetch_direct_text("https://ehliyetsinavsorulari.io/kopru-otoyol-gecis-ucretleri/", timeout=12)
        updates = _extract_toll_rows_from_html(html, current_map)
        if updates:
            return updates, f"fallback_ok ({len(updates)} matched)"
    except Exception as exc:
        return {}, f"error: {exc}"

    return {}, "no_match"

    current_map = {t["id"]: t for t in current_tolls}
    for row in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
        if len(cells) < 5:
            continue
        row_text = " ".join(cells).lower()
        for toll_id, keywords in TOLL_MATCHERS.items():
            if toll_id in updates or toll_id not in current_map:
                continue
            if not all(k in row_text for k in keywords):
                continue
            nums = [parse_tr_float(c) for c in cells]
            valid_nums = [int(round(n)) for n in nums if n is not None and n >= 50]
            if len(valid_nums) >= 5:
                c4, c5 = valid_nums[3], valid_nums[4]
                old_t = current_map[toll_id]
                if is_sane_toll_update(old_t["class4"], old_t["class5"], c4, c5):
                    updates[toll_id] = {"class4": c4, "class5": c5}

    return updates, (f"ok ({len(updates)} matched)" if updates else "no_match")


def fetch_ferry_tolls(current_tolls: list[dict]) -> tuple[dict[str, dict[str, int]], str]:
    updates: dict[str, dict[str, int]] = {}
    current_map = {t["id"]: t for t in current_tolls}
    for src in FERRY_SOURCES:
        fid = src["id"]
        if fid not in current_map:
            continue
        try:
            soup = BeautifulSoup(fetch_text(src["url"], timeout=12), "html.parser")
            for row in soup.find_all("tr"):
                row_text = row.get_text(" ", strip=True).lower()
                if any(k in row_text for k in src["keywords"]):
                    nums = [parse_tr_float(c.get_text(" ", strip=True)) for c in row.find_all(["td", "th"])]
                    valid = [int(round(n)) for n in nums if n is not None and 200 <= n <= 25000]
                    if len(valid) >= 2:
                        c4, c5 = valid[0], valid[-1]
                        old_t = current_map[fid]
                        if is_sane_toll_update(old_t["class4"], old_t["class5"], c4, c5):
                            updates[fid] = {"class4": c4, "class5": c5}
                            break
        except Exception:
            continue
    return updates, (f"ok ({len(updates)} matched)" if updates else "fallback")


def fetch_tcmb_fx() -> dict[str, float]:
    fx: dict[str, float] = {}
    try:
        root = ET.fromstring(fetch_text("https://www.tcmb.gov.tr/kurlar/today.xml", timeout=10))
        for curr in root.findall("Currency"):
            code = curr.attrib.get("CurrencyCode")
            if code in ("USD", "EUR"):
                val = curr.findtext("BanknoteSelling") or curr.findtext("ForexSelling")
                if val:
                    fx[code] = round(float(val.strip()), 4)
    except Exception:
        pass
    return fx


def validate_data(data: dict) -> None:
    assert len(data.get("fuelByCity", {})) >= 81, "81 ilden az yakıt verisi var"
    for city, price in data["fuelByCity"].items():
        assert 40.0 <= float(price) <= 250.0, f"Anormal motorin fiyatı: {city}={price}"
    for t in data.get("tolls", []):
        assert t["class4"] > 0 and t["class5"] >= t["class4"], f"Hatalı gişe: {t['id']}"


def append_history(revision: int, updated_at: str, changes: list[str], ist_diesel: float) -> None:
    history: list[dict] = []
    if HISTORY_PATH.exists():
        try:
            history = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        except Exception:
            history = []
    history.insert(0, {"revision": revision, "date": updated_at, "istDiesel": ist_diesel, "changes": changes})
    HISTORY_PATH.write_text(json.dumps(history[:50], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def send_telegram(message: str) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return
    try:
        payload = urllib.parse.urlencode({"chat_id": chat_id, "text": message, "parse_mode": "HTML"}).encode()
        urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=payload), timeout=10)
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="FiloKâr Dinamik Tarife Güncelleyici")
    parser.add_argument("--auto", action="store_true", help="Tüm canlı kaynakları otomatik çek")
    parser.add_argument("--dry-run", action="store_true", help="Dosyaya yazmadan test et")
    parser.add_argument("--delta", type=float, default=0.0, help="Tüm illerde motorine TL farkı")
    parser.add_argument("--kgm-pct", type=float, default=0.0, help="KGM otoyollarına %% zam")
    parser.add_argument("--yid-pct", type=float, default=0.0, help="YİD köprü/otoyollarına %% zam")
    parser.add_argument("--ferry-pct", type=float, default=0.0, help="Feribot/Ro-Ro hatlarına %% zam")
    args = parser.parse_args()

    data = json.loads(TARIFF_PATH.read_text(encoding="utf-8"))
    fuels: dict[str, float] = data["fuelByCity"]
    tolls: list[dict] = data["tolls"]
    changes: list[str] = []
    source_status: dict[str, str] = {}
    old_ist = fuels.get("İstanbul (Avrupa)", 89.20)

    if args.auto:
        plate_prices = fetch_all_provinces_diesel()
        if plate_prices:
            source_status["opet_diesel"] = f"ok ({len(plate_prices)}/81)"
            ist_delta = (plate_prices[34] - old_ist) if 34 in plate_prices else 0.0
        else:
            fb_ist, fb_src = fetch_fallback_istanbul_diesel()
            ist_delta = (fb_ist - old_ist) if fb_ist else 0.0
            source_status["opet_diesel"] = f"{fb_src} ({fb_ist})" if fb_ist else "failed"

        updated_cities = 0
        for city_name, old_price in list(fuels.items()):
            plate = CITY_TO_PLATE.get(city_name)
            if plate and plate in plate_prices:
                new_price = round(plate_prices[plate] - (0.10 if city_name == "İstanbul (Anadolu / Gebze)" else 0.0), 2)
            elif abs(ist_delta) >= 0.01:
                new_price = round(old_price + ist_delta, 2)
            else:
                continue
            if abs(new_price - old_price) >= 0.01:
                fuels[city_name] = new_price
                updated_cities += 1

        if updated_cities:
            new_ist = fuels.get("İstanbul (Avrupa)", old_ist)
            changes.append(f"Motorin: {updated_cities} nokta (İst: {new_ist} ₺)")
            if old_ist > 0 and abs(new_ist - old_ist) >= 1.50:
                new_adblue = round((data.get("adbluePricePerLiter", 24.5) * (new_ist / old_ist)) * 2) / 2
                if 15.0 <= new_adblue <= 120.0:
                    data["adbluePricePerLiter"] = new_adblue

        live_tolls, source_status["kgm_tolls"] = fetch_kgm_tolls(tolls)
        live_ferries, source_status["ferries"] = fetch_ferry_tolls(tolls)
        for t in tolls:
            u = live_tolls.get(t["id"]) or live_ferries.get(t["id"])
            if u and (u["class4"] != t["class4"] or u["class5"] != t["class5"]):
                changes.append(f"{t['name']}: {t['class4']}/{t['class5']} -> {u['class4']}/{u['class5']} ₺")
                t["class4"], t["class5"] = u["class4"], u["class5"]
                t["effectiveDate"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        live_fx = fetch_tcmb_fx()
        if live_fx:
            base_eur = data.get("baseFxEur", live_fx.get("EUR", 1.0))
            data.setdefault("baseFxEur", base_eur)
            data["fxRates"] = live_fx
            if "EUR" in live_fx and base_eur > 0:
                data["maintenanceIndex"] = round(live_fx["EUR"] / base_eur, 4)
            source_status["tcmb_fx"] = f"ok (USD:{live_fx.get('USD')} EUR:{live_fx.get('EUR')})"

    if args.delta:
        for city in fuels:
            fuels[city] = round(fuels[city] + args.delta, 2)
        changes.append(f"Manuel motorin: {args.delta:+.2f} ₺")

    for t in tolls:
        op = str(t.get("operator", "")).upper()
        pct = args.ferry_pct if (t.get("type") == "ferry" and args.ferry_pct) else (
            args.kgm_pct if ("KGM" in op and args.kgm_pct) else (
                args.yid_pct if ("YİD" in op and args.yid_pct) else 0.0
            )
        )
        if pct:
            factor = 1.0 + (pct / 100.0)
            t["class4"] = int(round((t["class4"] * factor) / 5.0) * 5)
            t["class5"] = int(round((t["class5"] * factor) / 5.0) * 5)
            t["effectiveDate"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if f"Manuel %{pct}" not in changes:
                changes.append(f"Manuel %{pct}")

    now_utc = datetime.now(timezone.utc)
    if source_status:
        data["sourceStatus"] = source_status
        data["lastAutoCheckUtc"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    validate_data(data)

    if not changes:
        print(f"Değişiklik yok. Durum: {source_status}")
        return 0

    data["updatedAt"] = now_utc.strftime("%Y-%m-%d")
    data["revision"] = int(now_utc.strftime("%Y%m%d%H"))
    summary = "\n• ".join(changes)

    if args.dry_run:
        print(f"[DRY-RUN] Değişiklikler:\n• {summary}\nDurum: {source_status}")
        return 0

    TARIFF_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    append_history(data["revision"], data["updatedAt"], changes, fuels.get("İstanbul (Avrupa)", old_ist))
    print(f"Güncellendi -> rev={data['revision']}\n• {summary}")
    send_telegram(f"<b>🚚 FiloKâr Tarife Güncellendi</b>\n• {summary}\n\n<code>rev: {data['revision']}</code>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
