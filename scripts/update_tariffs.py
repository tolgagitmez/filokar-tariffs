"""
FiloKâr Otomatik Günlük Tarife & Yol Ücreti Güncelleyici (v6.8)
GitHub Actions cron job'u veya yerel komut satırı ile çalışır.

Kullanım Örnekleri:
  1) Tam otomatik günlük mod (canlı motorin + KGM/YİD kontrolü):
     python scripts/update_tariffs.py --auto

  2) Manuel baz şehir motorin güncellemesi (tüm 98 nokta il farklarını koruyarak güncellenir):
     python scripts/update_tariffs.py --istanbul 90.40 --ankara 91.50 --izmir 91.80

  3) Tüm illere sabit TL zammı / indirimi:
     python scripts/update_tariffs.py --delta 1.35

  4) KGM veya YİD otoyol/köprülerine yüzdesel zam uygulama:
     python scripts/update_tariffs.py --kgm-pct 15 --yid-pct 18 --ferry-pct 10
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

TARIFF_PATH = Path(__file__).resolve().parent.parent / "data" / "tariffs.json"
USER_AGENT = "Mozilla/5.0 (compatible; FiloKarTariffBot/6.8; +https://github.com/)"


def fetch_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "tr-TR,tr;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def parse_tr_float(raw: str) -> float | None:
    cleaned = raw.strip().replace(".", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def try_fetch_live_diesel_prices() -> dict[str, float]:
    """
    Kamuya açık akaryakıt dağıtıcı / fiyat sayfalarından İstanbul Avrupa, Ankara ve İzmir
    motorin litre fiyatlarını güvenli aralık kontrolüyle (40–250 TL) çeker.
    """
    found: dict[str, float] = {}

    # 1) Opet kamuya açık fiyat API'si (İstanbul Avrupa = 34, Ankara = 6, İzmir = 35)
    opet_targets = {
        "İstanbul (Avrupa)": "https://api.opet.com.tr/api/fuelprices/prices?ProvinceCode=34&IncludeAllProducts=false",
        "Ankara": "https://api.opet.com.tr/api/fuelprices/prices?ProvinceCode=6&IncludeAllProducts=false",
        "İzmir": "https://api.opet.com.tr/api/fuelprices/prices?ProvinceCode=35&IncludeAllProducts=false",
    }
    for city, url in opet_targets.items():
        try:
            body = fetch_text(url, timeout=10)
            data = json.loads(body)
            districts = data if isinstance(data, list) else data.get("data", [])
            for dist in districts:
                for prod in dist.get("prices", []):
                    pname = str(prod.get("productName", "")).upper()
                    if "MOTOR" in pname or "DIESEL" in pname or "ULTRAFORCE" in pname:
                        val = float(prod.get("amount", 0))
                        if 40.0 <= val <= 250.0:
                            found[city] = round(val, 2)
                            break
                if city in found:
                    break
        except Exception:
            continue

    return found


def try_fetch_live_bridge_tolls() -> dict[str, dict[str, int]]:
    """
    Resmî KGM köprü tarife sayfasında 4. sınıf ve 5. sınıf geçiş tutarlarını kontrol eder.
    HTML değişirse veya değerler mantıksız aralıktaysa mevcut değerleri kesinlikle bozmaz.
    """
    updates: dict[str, dict[str, int]] = {}
    urls = [
        "https://www.kgm.gov.tr/Sayfalar/KGM/SiteTr/Otoyollar/OtoyolGecisUcretleri.aspx",
    ]
    for url in urls:
        try:
            html = fetch_text(url, timeout=12)
            # Basit yapısal tarama: YSS, Osmangazi, 1915 Çanakkale satırları
            for toll_id, keyword, min_v, max_v in [
                ("yss", r"Yavuz\s+Sultan\s+Selim", 400, 5000),
                ("osmangazi", r"Osmangazi", 1500, 15000),
                ("canakkale1915", r"1915\s+Çanakkale", 1500, 20000),
            ]:
                m = re.search(keyword + r".{0,1200}", html, flags=re.IGNORECASE | re.DOTALL)
                if not m:
                    continue
                nums = [
                    parse_tr_float(x)
                    for x in re.findall(r"\b\d{1,2}\.?\d{3}(?:,\d{2})?\b|\b\d{3}(?:,\d{2})?\b", m.group(0))
                ]
                valid = [int(round(v)) for v in nums if v and min_v <= v <= max_v]
                if len(valid) >= 2 and valid[-2] <= valid[-1]:
                    updates[toll_id] = {"class4": valid[-2], "class5": valid[-1]}
        except Exception:
            continue
    return updates


def propagate_regional_diesel(fuels: dict[str, float], new_ist: float | None, new_ank: float | None, new_izm: float | None) -> bool:
    """
    Baz şehirlerdeki fiyat değişimini mevcut il-bazlı nakliye farklarını koruyarak 98 noktaya yayar.
    """
    changed = False
    old_ist = fuels.get("İstanbul (Avrupa)", 89.20)
    if new_ist and abs(new_ist - old_ist) >= 0.01:
        delta = new_ist - old_ist
        for city in fuels:
            fuels[city] = round(fuels[city] + delta, 2)
        fuels["İstanbul (Avrupa)"] = round(new_ist, 2)
        fuels["İstanbul (Anadolu / Gebze)"] = round(new_ist - 0.10, 2)
        changed = True

    if new_ank and abs(new_ank - fuels.get("Ankara", 0)) >= 0.01:
        fuels["Ankara"] = round(new_ank, 2)
        if "OSTİM / Kazan Lojistik (Ankara)" in fuels:
            fuels["OSTİM / Kazan Lojistik (Ankara)"] = round(new_ank, 2)
        changed = True

    if new_izm and abs(new_izm - fuels.get("İzmir", 0)) >= 0.01:
        fuels["İzmir"] = round(new_izm, 2)
        if "Aliağa / Nemport Limanı (İzmir)" in fuels:
            fuels["Aliağa / Nemport Limanı (İzmir)"] = round(new_izm - 0.05, 2)
        changed = True

    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description="FiloKâr v6.8 Dinamik Tarife Güncelleyici")
    parser.add_argument("--auto", action="store_true", help="Canlı motorin ve KGM kaynaklarını otomatik kontrol et")
    parser.add_argument("--delta", type=float, default=0.0, help="Tüm illerde motorine eklenecek TL farkı")
    parser.add_argument("--istanbul", type=float, help="İstanbul Avrupa motorin fiyatı")
    parser.add_argument("--ankara", type=float, help="Ankara motorin fiyatı")
    parser.add_argument("--izmir", type=float, help="İzmir motorin fiyatı")
    parser.add_argument("--kgm-pct", type=float, default=0.0, help="KGM otoyollarına yüzdesel artış (örn. 15)")
    parser.add_argument("--yid-pct", type=float, default=0.0, help="YİD köprü/otoyollarına yüzdesel artış")
    parser.add_argument("--ferry-pct", type=float, default=0.0, help="Feribot/Ro-Ro hatlarına yüzdesel artış")
    args = parser.parse_args()

    data = json.loads(TARIFF_PATH.read_text(encoding="utf-8"))
    fuels = data["fuelByCity"]
    tolls = data["tolls"]
    any_change = False

    if args.auto:
        live_diesel = try_fetch_live_diesel_prices()
        if live_diesel:
            print(f"Canlı motorin bulundu: {live_diesel}")
            if propagate_regional_diesel(
                fuels,
                live_diesel.get("İstanbul (Avrupa)"),
                live_diesel.get("Ankara"),
                live_diesel.get("İzmir"),
            ):
                any_change = True
        else:
            print("Uyarı: Canlı motorin kaynağı yanıt vermedi, mevcut fiyatlar korundu.")

        live_bridges = try_fetch_live_bridge_tolls()
        if live_bridges:
            print(f"Canlı KGM köprü tarife kontrolü: {live_bridges}")
            for t in tolls:
                if t["id"] in live_bridges:
                    u = live_bridges[t["id"]]
                    if u["class4"] != t["class4"] or u["class5"] != t["class5"]:
                        t["class4"] = u["class4"]
                        t["class5"] = u["class5"]
                        t["effectiveDate"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                        any_change = True

    if args.delta:
        for city in fuels:
            fuels[city] = round(fuels[city] + args.delta, 2)
        any_change = True

    if args.istanbul or args.ankara or args.izmir:
        if propagate_regional_diesel(fuels, args.istanbul, args.ankara, args.izmir):
            any_change = True

    for t in tolls:
        op = str(t.get("operator", "")).upper()
        pct = 0.0
        if t.get("type") == "ferry" and args.ferry_pct:
            pct = args.ferry_pct
        elif "KGM" in op and args.kgm_pct:
            pct = args.kgm_pct
        elif "YİD" in op and args.yid_pct:
            pct = args.yid_pct
        if pct:
            factor = 1.0 + (pct / 100.0)
            t["class4"] = int(round((t["class4"] * factor) / 5.0) * 5)
            t["class5"] = int(round((t["class5"] * factor) / 5.0) * 5)
            t["effectiveDate"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            any_change = True

    now_utc = datetime.now(timezone.utc)
    if any_change or not args.auto:
        data["updatedAt"] = now_utc.strftime("%Y-%m-%d")
        data["revision"] = int(now_utc.strftime("%Y%m%d%H"))
        TARIFF_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Güncellendi -> {TARIFF_PATH} (updatedAt={data['updatedAt']}, rev={data['revision']})")
    else:
        print("Değişiklik yok; tariffs.json zaten güncel.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
