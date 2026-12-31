#!/usr/bin/env python3
"""Standalone Weedo.live feed refresh (schema 1.3). Python 3.6+, standard library only."""
import argparse
import copy
import datetime as dt
from fractions import Fraction
import errno
import html as htmlmod
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request

SCRIPT_BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_BASE)
from rrdecode import loader_data

SB_ID = "md-frederick-sweet-buds-dispensary"
DEFAULTS = {
    "output_dir": "~/public_html/feed",
    "sweetbuds_file": "sweetbuds.json",
    "seed_feed": "seed-feed.json",
    "lock_file": "refresh.lock",
    "timeout_seconds": 60,
    "max_runtime_seconds": 900,
    "sweetbuds_stale_hours": 24,
    "only_eastern_hours": False,
}
CFG = dict(DEFAULTS)
DEADLINE = None


def load_json(path):
    def bad_constant(value):
        raise ValueError("invalid JSON number: " + value)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f, parse_constant=bad_constant)


def atomic_write(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".weedo-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
            f.write(chr(10))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
CATEGORIES = {"flower", "pre-roll", "vape", "edible", "concentrate", "other"}
STRAIN_TYPES = {"indica", "sativa", "hybrid", None}
PLATFORMS = {"dutchie", "jane", "weedmaps", "leafly", "website", "other", None}
LICENSES = {"rec", "med", "both", None}


def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def http(url, data=None, headers=None, timeout=None):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    for attempt in range(2):
        wait = CFG["timeout_seconds"] if timeout is None else timeout
        if DEADLINE is not None:
            remaining = DEADLINE - time.time()
            if remaining <= 0:
                raise RuntimeError("refresh exceeded max_runtime_seconds")
            wait = min(wait, remaining)
        req = urllib.request.Request(url, data=body, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=wait) as r:
                return r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if attempt == 0 and e.code in (429, 500, 502, 503, 504):
                e.close()
                time.sleep(2)
                continue
            raise
        except (urllib.error.URLError, OSError):
            if attempt == 0:
                time.sleep(2)
                continue
            raise


def save_raw(name, text):
    pass  # Do not accumulate downloaded pages on shared hosting.


def load_raw(name):
    raise RuntimeError("offline replay is not used by the server script")


def slugify(s):
    s = htmlmod.unescape(str(s or "")).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def num(x):
    if x is None or x == "":
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v != v:
        return None
    v = round(v, 2)
    return int(v) if v == int(v) else v


# ------------------------------------------------------------ normalized weight
_SZ_NUM = r"(?:\d+\s*/\s*\d+|\d+(?:\.\d+)?|\.\d+)"
_SZ_START = r"(?<![\w./,+\-])"
_SZ_END = r"(?![\w'’\"″])"
_SZ_WEIGHT = (
    _SZ_START + r"(?:"
    + _SZ_NUM + r"\s*-?\s*(?:grams?|g|ounces?|oz)"
    + r"|(?:eighths?|quarters?|half|one)(?:\s*-\s*|\s+)(?:ounces?|oz)"
    + r"|(?:half|one|two)(?:\s*-\s*|\s+)(?:grams?|g)"
    + r"|eighths?|quarters?"
    + r")" + _SZ_END
)
_SZ_PACKWORD = r"(?:pk|pck|packs?|ct|count|pcs|pieces|pre[- ]?rolls|joints|blunts|pods|carts|cartridges)"
_SZ_X = r"(?:x|×|\*)"


def _sz_normalize(value):
    if not isinstance(value, str):
        return ""
    t = value.lower().strip()
    # Replace unicode fractions, keeping a preceding whole number separate.
    for ch, frac in (("⅛", "1/8"), ("¼", "1/4"), ("½", "1/2")):
        t = t.replace(ch, " " + frac)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _sz_value(text):
    """Grams for one weight expression, or None if unsupported."""
    t = text.strip()
    words = {"eighth": Fraction(7, 2), "eighths": Fraction(7, 2),
             "quarter": Fraction(7), "quarters": Fraction(7)}
    if t in words:
        return words[t]
    m = re.fullmatch(r"(eighths?|quarters?|half|one|two)[\s-]*(.*)", t)
    if m:
        word, unit = m.groups()
        n = {"eighth": Fraction(1, 8), "eighths": Fraction(1, 8),
             "quarter": Fraction(1, 4), "quarters": Fraction(1, 4),
             "half": Fraction(1, 2), "one": Fraction(1), "two": Fraction(2)}[word]
    else:
        m = re.fullmatch("(" + _SZ_NUM + r")[\s-]*(.*)", t)
        if not m:
            return None
        raw, unit = m.groups()
        if "/" in raw:
            a, b = raw.split("/")
            if int(b) == 0:
                return None
            n = Fraction(int(a), int(b))
        else:
            n = Fraction(raw)
    unit = unit.strip()
    if unit in ("oz", "ounce", "ounces", ""):
        if n not in (Fraction(1, 8), Fraction(1, 4), Fraction(1, 2), Fraction(1)):
            return None
        n = n * 28
    elif unit not in ("g", "gram", "grams"):
        return None
    return n if n > 0 else None


def parse_size_g(size, name=None, category=None):
    """Total net weight in grams from this product's own size and name; unknown -> None."""
    s = _sz_normalize(size)
    n = _sz_normalize(name)

    # Edible menus list cannabinoid doses (sometimes written as grams) and fluid ounces.
    if category == "edible":
        return None
    if re.search(r"(?:\d|\.)\s*(?:mg|ml|milligrams?|millilit(?:er|re)s?)\b|\bfl\.?\s*oz\b", s):
        return None
    combined = s + " | " + n
    if re.search(r"(?:\d|\.)\s*(?:ml|millilit(?:er|re)s?)\b|\b(?:fluid ounces?|fl\.?\s*oz)\b", combined):
        return None
    if re.search(r"\d\s*mg", combined) and (
            category == "other" or re.search(
                r"\b(?:tinctures?|capsules?|gummies|edibles?|salves?|lotions?|transdermal|topicals?|beverages?|drinks?)\b",
                combined)):
        return None

    totals = []       # explicit package totals
    units = []        # per-unit weights inside explicit multiplications
    plain = []        # other stated weights
    counts = set()
    bad = [False]

    for idx, text in enumerate((s, n)):
        if not text:
            continue
        # A bare ounce fraction is a size only when it is the whole size label,
        # or a standalone label in the name of a dry cannabis product.
        frac = r"(?:1\s*/\s*[248])"
        def add_fraction_unit(m):
            before = m.string[:m.start()]
            after = m.string[m.end():]
            if re.match(r"\s*-?\s*[a-z0-9/\"″]", after):
                return m.group(0)
            if re.search(r"\d\s+$", before):
                bad[0] = True
                return m.group(0)
            whole_size = idx == 0 and m.start() == 0 and m.end() == len(m.string)
            standalone_name = idx == 1 and category in ("flower", "pre-roll", "concentrate")
            if (whole_size or standalone_name):
                return m.group(0) + " oz"
            return m.group(0)

        text = re.sub(_SZ_START + frac + r"(?![\d/])", add_fraction_unit, text)

        # Ranges, negative values and mixed fractions are not a single weight.
        if re.search(r"(?:\d|\.\d)\s*(?:g|grams?|oz|ounces?)?\s*(?:-|–|—|to|or)\s*" + _SZ_NUM
                     + r"\s*(?:g|grams?|oz|ounces?)\b", text):
            bad[0] = True
        if re.search(r"(?:^|[^\w.])[-−]\s*" + _SZ_NUM + r"\s*(?:g|grams?|oz|ounces?)\b", text):
            # A spaced separator before a weight is fine ("Diamond - 1g").
            for nm in re.finditer(r"[-−](\s*)" + _SZ_NUM + r"\s*(?:g|grams?|oz|ounces?)\b", text):
                before = text[:nm.start()]
                if not nm.group(1) or not before.strip() or before.rstrip().endswith(("(", "[", "|")):
                    bad[0] = True
        if re.search(r"(?:g|grams?|oz|ounces?)\s*(?:\+|/|and)\s*" + _SZ_NUM
                     + r"\s*(?:g|grams?|oz|ounces?)\b", text):
            bad[0] = True
        if re.search(r"\d\s+1\s*/\s*[248]\s*(?:oz|ounces?|g)\b", text):
            bad[0] = True

        if re.search(r"\b(?:eighths?|quarters?|half)\s+(?:of\s+(?:a|an)\s+)?(?:pounds?|lbs?|inch(?:es)?)\b", text):
            bad[0] = True

        def weight(mtext):
            v = _sz_value(mtext)
            if v is None:
                bad[0] = True
            return v

        W = "(" + _SZ_WEIGHT + ")"
        P = r"(?<![\w./])(\d+)"
        patterns = [
            # 5 x 0.5g, 5 x 0.5 g
            (P + r"\s*" + _SZ_X + r"\s*" + W, "cw"),
            # 2pk of 0.5g, 2pck x .5g
            (P + r"\s*-?\s*" + _SZ_PACKWORD + r"\s*(?:of|" + _SZ_X + r")\s*" + W, "cw"),
            # pack of 5 x 0.5g is covered by the first pattern
            # 0.5g x 5
            (W + r"\s*" + _SZ_X + r"\s*(\d+)(?![\w./])(?!\s*(?:g|grams?|mg|ml|oz|ounces?)\b)", "wc"),
        ]

        for pattern, kind in patterns:
            def repl(m, kind=kind):
                if kind == "cw":
                    c, w = int(m.group(1)), weight(m.group(2))
                else:
                    w, c = weight(m.group(1)), int(m.group(2))
                if c <= 0:
                    bad[0] = True
                if w is not None:
                    totals.append(c * w)
                    units.append(w)
                if c != 1:
                    counts.add(c)
                # Prevent nested multiplication from silently losing a factor.
                if re.match(r"\s*" + _SZ_X + r"\s*\d", m.string[m.end():]) or \
                   re.search(r"[\d.]\s*" + _SZ_X + r"\s*$", m.string[:m.start()]):
                    bad[0] = True
                return " | "
            text = re.sub(pattern, repl, text)

        # Unrecognized multiplication involving a weight: don't fall back to one factor.
        if re.search(_SZ_WEIGHT + r"\s*" + _SZ_X + r"\s*[\d.]", text) or \
           re.search(r"[\d.]\s*" + _SZ_X + r"\s*" + _SZ_WEIGHT, text):
            bad[0] = True

        def plain_repl(m):
            v = weight(m.group(0))
            after = m.string[m.end():]
            before = m.string[:m.start()]
            if v is not None:
                if re.match(r"\s*(?:total|net)\b", after) or re.search(r"\b(?:total|net(?:\s+wt|\s+weight)?)\s*:?\s*$", before):
                    totals.append(v)
                else:
                    plain.append(v)
            return " | "
        text = re.sub(_SZ_WEIGHT, plain_repl, text)

        found = []
        found += re.findall(r"(?<![\w./])(\d+)\s*-?\s*" + _SZ_PACKWORD + r"\b", text)
        found += re.findall(r"\b(?:pack|pk|pck)\s+of\s+(\d+)\b", text)
        for c in found:
            c = int(c)
            if c != 1:
                counts.add(c)
                if c == 0:
                    bad[0] = True

    if bad[0] or len(counts) > 1:
        return None
    if not totals and not plain:
        return None

    result = None
    if totals:
        values = set(totals)
        if len(values) != 1:
            return None
        result = totals[0]
        for v in plain:
            if v != result and v not in units:
                return None
    elif not counts:
        values = set(plain)
        if len(values) != 1:
            return None
        result = plain[0]
    else:
        # A pack count stated separately does not say whether the weight is per unit
        # or total. It is resolved only when the two fields show both weights.
        c = next(iter(counts))
        values = set(plain)
        if len(values) == 2:
            small, large = sorted(values)
            if small * c == large:
                result = large
        if result is None:
            return None

    if result is None or result <= 0:
        return None
    if result.denominator == 1:
        return int(result)
    return float(result)


def add_sizes(dispensaries):
    for d in dispensaries:
        for p in d["products"]:
            p["size_g"] = parse_size_g(p.get("size"), p.get("name"), p.get("category"))


def add_menus(dispensaries):
    """Keep recorded menu origins; unknown or legacy products get null."""
    for d in dispensaries:
        for p in d["products"]:
            if "menu" not in p:
                p["menu"] = None


def add_v13(dispensaries):
    """Keep recorded 1.3 fields; unknown or legacy products get null."""
    for d in dispensaries:
        for p in d["products"]:
            if "terpenes" not in p:
                p["terpenes"] = None
            if "total_terpenes_pct" not in p:
                p["total_terpenes_pct"] = None
            if "original_price_usd" not in p:
                p["original_price_usd"] = None


def sweetbuds_menu(row, menu_url=None):
    """Menu type only when the Dutchie row or URL states it explicitly."""
    from urllib.parse import urlsplit, parse_qsl
    values = []
    for key in ("menuType", "pricingType"):
        if row.get(key) is not None:
            values.append(row[key])
    for url in (row.get("page_url"), row.get("source_url"), menu_url):
        if isinstance(url, str) and url:
            try:
                query = parse_qsl(urlsplit(url).query, keep_blank_values=True)
            except ValueError:
                return None
            for key, value in query:
                if key in ("menuType", "pricingType"):
                    values.append(value)
    mapping = {"rec": "adult", "recreational": "adult", "adult": "adult",
               "adult_use": "adult", "adult-use": "adult", "med": "med", "medical": "med"}
    found = set()
    for value in values:
        if not isinstance(value, str):
            return None
        mapped = mapping.get(value.strip().lower())
        if mapped is None:
            return None
        found.add(mapped)
    return found.pop() if len(found) == 1 else None


def strain_type(label):
    if not label:
        return None
    l = str(label).strip().lower()
    if l in ("indica", "indica dominant", "indica-dominant"):
        return "indica"
    if l in ("sativa", "sativa dominant", "sativa-dominant"):
        return "sativa"
    if "hybrid" in l:
        return "hybrid"
    return None  # e.g. cbd, none


def hours_obj(**kw):
    return {d: kw.get(d) for d in DAYS}


# ---------------------------------------------------------------- gLeaf (Sweed)
GLEAF_ID = "md-frederick-gleaf-frederick"
GLEAF_API = "https://web-ui-production.sweedpos.com/_api/Products/GetProductList"
GLEAF_PAGE = "https://www.gleaf.com/stores/maryland/frederick/shop"
GLEAF_STORE = "375"

GLEAF_CAT = {
    "Flower": "flower",
    "Pre-Rolls": "pre-roll",
    "Infused Flower & Pre-Rolls": "pre-roll",  # refined per product below
    "Cartridges": "vape",
    "All In One Cartridges": "vape",
    "Edibles": "edible",
    "Beverages": "edible",
    "Concentrates": "concentrate",
}


def gleaf_fetch(offline):
    out = {}
    for sale in ("Recreational", "Medical"):
        name = f"gleaf_{sale[:3].lower()}.json"
        if offline:
            out[sale] = json.loads(load_raw(name))
            continue
        body = {"filters": {}, "page": 1, "pageSize": 1000, "sortingMethodId": None,
                "searchTerm": None, "saleType": sale, "platformOs": "web"}
        txt = http(GLEAF_API, body, {"Accept": "application/json", "storeid": GLEAF_STORE,
                                     "SaleType": sale, "Origin": "https://www.gleaf.com",
                                     "Referer": GLEAF_PAGE})
        d = json.loads(txt)
        if not isinstance(d.get("list"), list) or not d["list"]:
            raise RuntimeError(f"gLeaf {sale} list empty")
        if d.get("total") and len(d["list"]) < d["total"]:
            raise RuntimeError(f"gLeaf {sale} partial: {len(d['list'])}/{d['total']}")
        save_raw(name, txt)
        out[sale] = d
    page = None
    try:
        page = load_raw("gleaf_shop.html") if offline else http(GLEAF_PAGE)
        if not offline:
            save_raw("gleaf_shop.html", page)
    except Exception:
        page = None
    return out, page


def gleaf_pct(lab):
    """Return % value only when the unit is % and it is a single value (ranges -> null)."""
    if not lab or lab.get("unitAbbr") != "%":
        return None
    vals = lab.get("value") or []
    if len(vals) != 1:
        return None
    return num(vals[0])


def gleaf_terpenes(strain):
    """Terpene names from strain tags. Percents are unknown, so each pct is null."""
    tags = (strain or {}).get("terpenes") or []
    names = []
    seen = set()
    for tag in tags:
        if isinstance(tag, dict):
            name = (tag.get("name") or "").strip()
        else:
            name = str(tag or "").strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        names.append({"name": name, "pct": None})
    if not names:
        return None
    names.sort(key=lambda item: item["name"].lower())
    return names


def gleaf_original_price(variant):
    """List price only when promoPrice is the published price and list price is higher."""
    promo = variant.get("promoPrice")
    price = variant.get("price")
    if promo is None or price is None:
        return None
    published = num(promo)
    original = num(price)
    if published is None or original is None or original <= published:
        return None
    return original


def gleaf_products(data, fetched_at):
    merged = {}
    for sale in ("Medical", "Recreational"):  # recreational last so it wins price ties
        for p in data[sale]["list"]:
            for v in p["variants"]:
                merged[v["id"]] = (p, v, "adult" if sale == "Recreational" else "med")
    prods = []
    for vid, (p, v, menu) in merged.items():
        cat_name = (p.get("category") or {}).get("name") or ""
        sub = ((p.get("subcategory") or {}).get("name") or "").lower()
        cat = GLEAF_CAT.get(cat_name, "other")
        if cat_name == "Infused Flower & Pre-Rolls" and "ground" in sub:
            cat = "flower"
        brand = ((p.get("brand") or {}).get("name") or None)
        strain = p.get("strain") or {}
        size = (v.get("name") or "").strip() or None
        price = v.get("promoPrice")
        if price is None:
            price = v.get("price")
        qty = v.get("availableQty")
        lab = v.get("labTests") or {}
        prods.append({
            "_src": f"sweed:{vid}",
            "menu": menu,
            "name": (p.get("name") or "").strip() or None,
            "brand": brand,
            "category": cat,
            "strain": (strain.get("name") or None),
            "strain_type": strain_type((strain.get("prevalence") or {}).get("name")),
            "thc_pct": gleaf_pct(lab.get("thc")),
            "cbd_pct": gleaf_pct(lab.get("cbd")),
            "terpenes": gleaf_terpenes(strain),
            "total_terpenes_pct": gleaf_pct(lab.get("terpenes")),
            "size": size,
            "price_usd": num(price),
            "original_price_usd": gleaf_original_price(v),
            "in_stock": (qty > 0) if isinstance(qty, (int, float)) else None,
            "source_url": GLEAF_API,
            "fetched_at": fetched_at,
        })
    return prods


def gleaf_hours(page):
    if not page:
        return None
    m = re.search(r'"openingHoursSpecification":(\[.*?\])', page)
    if not m:
        return None
    try:
        spec = json.loads(m.group(1))
    except Exception:
        return None
    out = {d: None for d in DAYS}
    for s in spec:
        day = (s.get("dayOfWeek") or "").rsplit("/", 1)[-1].lower()[:3]
        if day in out and s.get("opens") and s.get("closes"):
            out[day] = f"{s['opens']}-{s['closes']}"
    return out if any(out.values()) else None


def build_gleaf(offline, fetched_at):
    data, page = gleaf_fetch(offline)
    disp = {
        "id": GLEAF_ID,
        "name": "gLeaf - Frederick",
        "address": {"street": "4606 Wedgewood Boulevard", "city": "Frederick", "state": "MD", "zip": "21703"},
        "phone": "(301) 662-2222",
        "website": GLEAF_PAGE,
        "hours": gleaf_hours(page),
        "pickup": True,    # store data: availableFulfillmentTypes ["Pickup"]
        "delivery": False,
        "license_type": "both",  # site offers Adult Use and Medical menus
        "menu_source": {"platform": "other", "url": GLEAF_PAGE},  # Sweed storefront
        "fetched_at": fetched_at,
    }
    return disp, gleaf_products(data, fetched_at)


# ------------------------------------------------------- Green Goods (Jane/Bloom)
GG_ID = "md-frederick-green-goods-frederick"
GG_PAGE = "https://visitgreengoods.com/locations/frederick-md/"
GG_STORES = {"au": "5470", "med": "2612"}
GG_CAT = {"flower": "flower", "vape": "vape", "pre-roll": "pre-roll", "edible": "edible", "extract": "concentrate"}
WEIGHT_SIZE = {"half gram": "0.5g", "gram": "1g", "two gram": "2g", "eighth ounce": "3.5g",
               "quarter ounce": "7g", "half ounce": "14g", "ounce": "28g"}


def jane_pull(page_html):
    d = loader_data(page_html)
    if not d:
        raise RuntimeError("Jane page had no embedded data")
    route = None
    for v in d["loaderData"].values():
        if isinstance(v, dict) and "recommendedSortResults" in v:
            route = v
    if route is None:
        raise RuntimeError("Jane shop-all route data missing")
    rs = json.loads(route["recommendedSortResults"])
    prods = {}
    for p in rs.get("products", []):
        a = p.get("attributes") or p
        prods[str(a.get("objectID"))] = a
    ids = [c["objectId"] for c in rs["cachedProducts"] if str(c["objectId"]) not in prods]
    size = (rs.get("nextPageProps") or {}).get("pageSize", 60)
    for i in range(0, len(ids), size):
        body = {"app_mode": rs["config"].get("appMode", "bloom"),
                "jane_device_id": rs["config"]["identifier"]["jdid"],
                "object_ids": ids[i:i + size], "search_attributes": ["*"]}
        j = json.loads(http(rs["nextPageUrl"], body, {"Origin": "https://visitgreengoods.com",
                                                     "Referer": "https://visitgreengoods.com/"}))
        for p in j.get("products", []):
            prods[str(p["object_id"])] = p["search_attributes"]
    total = rs.get("totalProducts")
    if total and len(prods) < total:
        raise RuntimeError(f"Jane partial: {len(prods)}/{total}")
    return d["loaderData"]["root"].get("pinnedStore") or {}, list(prods.values())


def gg_hours(page):
    if not page:
        return None
    txt = htmlmod.unescape(re.sub(r"<[^>]+>", " ", page))
    txt = re.sub(r"\s+", " ", txt)

    def conv(t):
        m = re.match(r"(\d{1,2}):(\d\d)\s*([ap])m", t.strip().lower())
        if not m:
            return None
        h = int(m.group(1)) % 12 + (12 if m.group(3) == "p" else 0)
        return f"{h:02d}:{m.group(2)}"

    out = {d: None for d in DAYS}
    m = re.search(r"Monday\s*-\s*Saturday:\s*(\d{1,2}:\d\d\s*[ap]m)\s*-\s*(\d{1,2}:\d\d\s*[ap]m)", txt)
    if m:
        for d in ["mon", "tue", "wed", "thu", "fri", "sat"]:
            out[d] = f"{conv(m.group(1))}-{conv(m.group(2))}"
    m = re.search(r"Sunday:\s*(\d{1,2}:\d\d\s*[ap]m)\s*-\s*(\d{1,2}:\d\d\s*[ap]m)", txt)
    if m:
        out["sun"] = f"{conv(m.group(1))}-{conv(m.group(2))}"
    return out if any(out.values()) else None


def jane_variants(p):
    ws = p.get("available_weights") or []
    if not ws:
        yield "each", (p.get("amount") or None)
    else:
        for w in ws:
            yield w.replace(" ", "_"), WEIGHT_SIZE.get(w, w)


def jane_price(p, key):
    d = p.get("discounted_price_" + key)
    if d is not None:
        return num(d)
    return num(p.get("price_" + key))


def jane_original_price(p, key):
    """Regular Jane price only when a discounted price is published and the list price is higher."""
    discounted = p.get("discounted_price_" + key)
    regular = num(p.get("price_" + key))
    published = num(discounted) if discounted is not None else None
    if published is None or regular is None or regular <= published:
        return None
    return regular


JANE_NOT_TERPENE = {
    "CBC", "CBCA", "CBD", "CBDa", "CBDV", "CBDVA", "CBG", "CBGA", "CBN",
    "THC", "THC8", "THC9", "THCA", "THCV", "THCVA",
    "TotalCannabinoids", "TotalTerpenes",
}


def jane_reported(value):
    """Jane uses 0 for not reported."""
    parsed = num(value)
    if parsed is None or parsed == 0:
        return None
    return parsed


def jane_lab_rows(product, key):
    for block in product.get("lab_results") or []:
        if isinstance(block, dict) and block.get("price_id") == key:
            rows = block.get("lab_results")
            return rows if isinstance(rows, list) else []
    return None


def jane_compounds(rows):
    out = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if row.get("unit") not in (None, "%"):
            continue
        name = row.get("unit_id") or row.get("compound_name")
        if not name:
            continue
        out[str(name)] = jane_reported(row.get("value"))
    return out


def jane_terpene_list(compounds):
    items = []
    for name, pct in compounds.items():
        if name in JANE_NOT_TERPENE or pct is None:
            continue
        items.append({"name": name, "pct": pct})
    if not items:
        return None
    items.sort(key=lambda item: (-item["pct"], item["name"]))
    return items


def jane_product_terpenes(product):
    raw = product.get("terpenes")
    if not raw:
        return None
    items = []
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict):
                name = (entry.get("name") or entry.get("compound_name") or "").strip()
                pct = jane_reported(entry.get("pct") if "pct" in entry else entry.get("value"))
            else:
                name = str(entry or "").strip()
                pct = None
            if name:
                items.append({"name": name, "pct": pct})
    if not items:
        return None
    items.sort(key=lambda item: (-(item["pct"] or -1), item["name"]))
    return items


def jane_labs(product, key):
    """THC, CBD, terpenes and stated total for this weight's own lab batch."""
    rows = jane_lab_rows(product, key)
    if rows:
        compounds = jane_compounds(rows)
        thc = compounds.get("THC")
        if thc is None:
            thc = compounds.get("THC9")
        return thc, compounds.get("CBD"), jane_terpene_list(compounds), compounds.get("TotalTerpenes")
    return (
        jane_reported(product.get("percent_thc")),
        jane_reported(product.get("percent_cbd")),
        jane_product_terpenes(product),
        jane_reported(product.get("total_terpenes_pct") or product.get("total_terpenes")),
    )


def gg_products(menus, fetched_at):
    # The adult-use and medical Jane stores sometimes list the same item under
    # different product_ids. Match on product_id first, then on brand+name+kind+size.
    def content_key(p):
        return ((p.get("brand") or "").strip().lower(), (p.get("name") or "").strip().lower(), p.get("kind"),
                tuple(p.get("available_weights") or []), p.get("amount"))
    merged = {}
    au_ids = {p["product_id"] for p in menus["au"]}
    au_keys = {content_key(p) for p in menus["au"]}
    for p in menus["med"]:
        if p["product_id"] in au_ids or content_key(p) in au_keys:
            continue  # adult-use copy is used below
        merged[("med", p["product_id"])] = ("med", p)
    for p in menus["au"]:  # adult-use current price is the public menu price
        merged[("au", p["product_id"])] = ("au", p)
    out = []
    for pid, (sale, p) in merged.items():
        kind = p.get("kind")
        slug = p.get("url_slug")
        src = f"https://visitgreengoods.com/shop-maryland/products/{p['product_id']}/{slug}" if slug else \
            f"https://visitgreengoods.com/shop-maryland/store/{GG_STORES[sale]}/shop-all"
        for key, size in jane_variants(p):
            thc, cbd, terpenes, total_terpenes = jane_labs(p, key)
            out.append({
                "_src": f"jane:{pid}:{key}",
                "menu": "adult" if sale == "au" else "med",
                "name": (p.get("name") or "").strip() or None,
                "brand": p.get("brand") or None,
                "category": GG_CAT.get(kind, "other"),
                "strain": None,  # Jane menu data has no separate strain field
                "strain_type": strain_type(p.get("category")),
                "thc_pct": thc,
                "cbd_pct": cbd,
                "terpenes": terpenes,
                "total_terpenes_pct": total_terpenes,
                "size": size,
                "price_usd": jane_price(p, key),
                "original_price_usd": jane_original_price(p, key),
                "in_stock": True,  # Jane shop-all lists only items available to buy
                "source_url": src,
                "fetched_at": fetched_at,
            })
    return out


def build_gg(offline, fetched_at):
    menus, stores = {}, {}
    for sale, sid in GG_STORES.items():
        name = f"gg_{sale}_shopall.html"
        page = load_raw(name) if offline else http(f"https://visitgreengoods.com/shop-maryland/store/{sid}/shop-all")
        if not offline:
            save_raw(name, page)
        stores[sale], menus[sale] = jane_pull(page)
    try:
        loc = http(GG_PAGE)
    except Exception:
        loc = None
    st = stores.get("au") or {}
    disp = {
        "id": GG_ID,
        "name": "Green Goods - Frederick",
        "address": {"street": "1080 W. Patrick Street, Suite 13", "city": "Frederick", "state": "MD", "zip": "21703"},
        "phone": "(240) 772-9520",
        "website": GG_PAGE,
        "hours": gg_hours(loc),
        "pickup": st.get("pickup") if isinstance(st.get("pickup"), bool) else None,
        "delivery": st.get("delivery") if isinstance(st.get("delivery"), bool) else None,
        "license_type": "both",  # location page: "medical and adult-use"
        "menu_source": {"platform": "jane", "url": "https://visitgreengoods.com/shop-maryland/store/5470/shop-all"},
        "fetched_at": fetched_at,
    }
    return disp, gg_products(menus, fetched_at)


def assign_ids(disp_id, prods):
    groups = {}
    for p in prods:
        base = slugify("-".join(x for x in [p.get("brand"), p.get("name"), p.get("size")] if x)) or "item"
        groups.setdefault(base, []).append(p)
    for base, items in groups.items():
        items.sort(key=lambda x: x["_src"])
        for i, p in enumerate(items):
            suffix = "" if i == 0 else f"-{i + 1}"
            p["id"] = f"{disp_id}:{base}{suffix}"
    for p in prods:
        p.pop("_src", None)
    prods.sort(key=lambda x: x["id"])
    return prods



# ------------------------------------------------------------ validation
ANNOTATIONS = {"$id", "$schema", "definitions", "description", "title"}
CHECKS = {"$ref", "type", "additionalProperties", "properties", "required",
          "enum", "items", "oneOf", "pattern", "const"}


def equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    return a == b


def is_type(v, t):
    if t == "null":
        return v is None
    if t == "object":
        return isinstance(v, dict)
    if t == "array":
        return isinstance(v, list)
    if t == "string":
        return isinstance(v, str)
    if t == "boolean":
        return isinstance(v, bool)
    if t == "number":
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        return not isinstance(v, float) or (not math.isnan(v) and not math.isinf(v))
    raise ValueError("unsupported schema type: " + str(t))


def check_schema_supported(s):
    if not isinstance(s, dict):
        raise ValueError("unsupported schema")
    unknown = set(s) - ANNOTATIONS - CHECKS
    if unknown:
        raise ValueError("unsupported schema keywords: " + ", ".join(sorted(unknown)))
    if "additionalProperties" in s and not isinstance(s["additionalProperties"], bool):
        raise ValueError("unsupported additionalProperties")
    if "$ref" in s and not s["$ref"].startswith("#/definitions/"):
        raise ValueError("unsupported schema reference")
    for key in ("definitions", "properties"):
        for child in s.get(key, {}).values():
            check_schema_supported(child)
    for child in s.get("oneOf", []):
        check_schema_supported(child)
    if "items" in s:
        check_schema_supported(s["items"])


def schema_errors(v, s, root, path="$"):
    errs = []

    def sub(value, rule, where):
        errs.extend(schema_errors(value, rule, root, where))

    if "$ref" in s:
        sub(v, root["definitions"][s["$ref"].split("/")[-1]], path)
    if "type" in s:
        types = s["type"] if isinstance(s["type"], list) else [s["type"]]
        if not any(is_type(v, t) for t in types):
            errs.append(path + ": expected " + "/".join(types))
            return errs
    if "const" in s and not equal(v, s["const"]):
        errs.append(path + ": unexpected value")
    if "enum" in s and not any(equal(v, x) for x in s["enum"]):
        errs.append(path + ": value not in allowed list")
    if "pattern" in s and isinstance(v, str):
        pattern = s["pattern"]
        if pattern.startswith("^") and pattern.endswith("$"):
            matched = re.fullmatch(pattern[1:-1], v)
        else:
            matched = re.search(pattern, v)
        if not matched:
            errs.append(path + ": invalid format")
    if isinstance(v, dict):
        props = s.get("properties", {})
        for k in s.get("required", []):
            if k not in v:
                errs.append(path + ": missing " + k)
        for k, value in v.items():
            if k in props:
                sub(value, props[k], path + "." + k)
            elif s.get("additionalProperties") is False:
                errs.append(path + ": unexpected field " + k)
    if isinstance(v, list) and "items" in s:
        for i, value in enumerate(v):
            sub(value, s["items"], path + "[" + str(i) + "]")
    if "oneOf" in s:
        results = [schema_errors(v, rule, root, path) for rule in s["oneOf"]]
        if sum(1 for r in results if not r) != 1:
            errs.append(path + ": does not match exactly one allowed form")
    return errs


def parse_time(value):
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    main = value[:-1] if value.endswith("Z") else ""
    base = main.split(".")[0]
    parsed = dt.datetime.strptime(base, "%Y-%m-%dT%H:%M:%S")
    return parsed.replace(tzinfo=dt.timezone.utc)


def iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def validate(feed, schema):
    errs = schema_errors(feed, schema, schema)
    if errs:
        return errs
    try:
        parse_time(feed["generated_at"])
    except ValueError:
        errs.append("invalid generated_at")
    ids = set()
    for d in feed["dispensaries"]:
        if d["id"] in ids:
            errs.append("duplicate dispensary " + d["id"])
        ids.add(d["id"])
        pids = set()
        records = [d] + d["products"]
        for r in records:
            if r["fetched_at"] is not None:
                try:
                    parse_time(r["fetched_at"])
                except ValueError:
                    errs.append(str(r.get("id")) + ": invalid fetched_at")
        for p in d["products"]:
            if p["id"] in pids:
                errs.append("duplicate product " + p["id"])
            pids.add(p["id"])
            if not p["name"].strip():
                errs.append("empty product name " + p["id"])
    return errs


def wrap_dispensary(d, timestamp):
    return {"schema_version": "1.3", "generated_at": timestamp,
            "coverage": {"zips": ["21703"], "label": "Frederick, MD"},
            "dispensaries": [d]}


def shop_times(d):
    if not d:
        return []
    return sorted(p["fetched_at"] for p in d.get("products", []) if p.get("fetched_at"))


def newest(d):
    times = shop_times(d)
    if not times and d and d.get("fetched_at"):
        times = [d["fetched_at"]]
    return max(times, key=parse_time) if times else None


def error_text(e):
    text = str(e) or type(e).__name__
    if not isinstance(e, RuntimeError):
        text = type(e).__name__ + ": " + text
    return text[:500]


# ------------------------------------------------------------ Sweet Buds
def read_sweetbuds(path, schema, timestamp, previous):
    d = load_json(path)
    errs = validate(wrap_dispensary(d, timestamp), schema)
    if errs:
        raise RuntimeError("invalid Sweet Buds file: " + "; ".join(errs[:5]))
    if d["id"] != SB_ID:
        raise RuntimeError("Sweet Buds file has the wrong dispensary id")
    if not d["products"]:
        raise RuntimeError("Sweet Buds file has no products")
    now = parse_time(timestamp)
    values = [d["fetched_at"]] + [p["fetched_at"] for p in d["products"]]
    for value in values:
        if value is None:
            raise RuntimeError("Sweet Buds file contains a missing fetched_at")
        if parse_time(value) > now + dt.timedelta(minutes=10):
            raise RuntimeError("Sweet Buds file contains a future fetched_at")
    old = newest(previous)
    new = newest(d)
    if old and parse_time(new) < parse_time(old):
        raise RuntimeError("Sweet Buds file is older than the published Sweet Buds data")
    d["products"].sort(key=lambda p: p["id"])
    return d


# ------------------------------------------------------------ scheduling
def eastern_time(utc):
    def nth_sunday(month, n):
        first = dt.datetime(utc.year, month, 1, tzinfo=dt.timezone.utc)
        return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))
    start = nth_sunday(3, 2) + dt.timedelta(hours=7)   # 2 AM EST
    end = nth_sunday(11, 1) + dt.timedelta(hours=6)    # 2 AM EDT
    offset = -4 if start <= utc < end else -5
    return utc + dt.timedelta(hours=offset)


def in_eastern_window(utc):
    local = eastern_time(utc)
    return 8 <= local.hour < 22


# ------------------------------------------------------------ configuration
def resolve(path, base):
    if not isinstance(path, str) or not path.strip():
        raise ValueError("configured path must be a non-empty string")
    path = os.path.expanduser(os.path.expandvars(path))
    if not os.path.isabs(path):
        path = os.path.join(base, path)
    return os.path.abspath(path)


def inside(child, parent):
    child, parent = os.path.realpath(child), os.path.realpath(parent)
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:
        return False


def load_config(path, output_override=None):
    global CFG
    user = load_json(path)
    if not isinstance(user, dict):
        raise ValueError("config must be a JSON object")
    unknown = set(user) - set(DEFAULTS)
    if unknown:
        raise ValueError("unknown config keys: " + ", ".join(sorted(unknown)))
    CFG = dict(DEFAULTS)
    CFG.update(user)
    if output_override:
        CFG["output_dir"] = os.path.abspath(os.path.expanduser(output_override))
    base = os.path.dirname(os.path.abspath(path))
    for key in ("output_dir", "sweetbuds_file", "lock_file"):
        CFG[key] = resolve(CFG[key], base)
    if CFG["seed_feed"] is not None:
        CFG["seed_feed"] = resolve(CFG["seed_feed"], base)
    for key in ("timeout_seconds", "max_runtime_seconds", "sweetbuds_stale_hours"):
        v = CFG[key]
        if not is_type(v, "number") or v <= 0:
            raise ValueError(key + " must be a positive number")
    if not isinstance(CFG["only_eastern_hours"], bool):
        raise ValueError("only_eastern_hours must be true or false")
    out = CFG["output_dir"]
    private = [os.path.abspath(path), CFG["sweetbuds_file"], CFG["lock_file"],
               os.path.abspath(__file__), os.path.join(SCRIPT_BASE, "rrdecode.py")]
    if CFG["seed_feed"]:
        private.append(CFG["seed_feed"])
    for p in private:
        if inside(p, out):
            raise ValueError("output_dir contains a private kit file; use a separate public folder: " + p)
    if len(set(private)) != len(private):
        raise ValueError("configured private paths must be different from each other")
    return CFG


def acquire_lock(path):
    import fcntl
    f = open(path, "a+")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (IOError, OSError) as e:
        f.close()
        if e.errno in (errno.EACCES, errno.EAGAIN):
            return None
        raise
    return f


# ------------------------------------------------------------ refresh
def run(simulate=None):
    global DEADLINE
    simulate = set(simulate or [])
    started = now_utc()
    DEADLINE = time.time() + CFG["max_runtime_seconds"]
    out = CFG["output_dir"]
    feed_path = os.path.join(out, "feed.json")
    status_path = os.path.join(out, "status.json")
    status = {
        "last_run": started,
        "finished_at": None,
        "status": "error",
        "feed_written": False,
        "feed_generated_at": None,
        "total_products": 0,
        "shops": {},
        "sweetbuds": {},
        "errors": [],
        "warnings": [],
    }
    previous_feed = None
    prev = {}
    published = None

    if not os.path.isdir(out):
        os.makedirs(out, exist_ok=True)
        os.chmod(out, 0o755)

    try:
        schema = load_json(os.path.join(SCRIPT_BASE, "schema.json"))
        check_schema_supported(schema)
        source = None
        if os.path.exists(feed_path):
            source = feed_path
        elif CFG["seed_feed"] and os.path.exists(CFG["seed_feed"]):
            source = CFG["seed_feed"]
        if source:
            previous_feed = load_json(source)
            # Accept a valid 1.0 or 1.1 fallback in memory. The file on disk changes only
            # when this run successfully publishes a new feed.
            if isinstance(previous_feed, dict) and previous_feed.get("schema_version") in ("1.0", "1.1", "1.2"):
                legacy_schema = copy.deepcopy(schema)
                legacy_schema["properties"]["schema_version"]["const"] = previous_feed["schema_version"]
                if not validate(previous_feed, legacy_schema):
                    previous_feed = copy.deepcopy(previous_feed)
                    previous_feed["schema_version"] = "1.3"
                    add_sizes(previous_feed["dispensaries"])
                    add_menus(previous_feed["dispensaries"])
                    add_v13(previous_feed["dispensaries"])
            errs = validate(previous_feed, schema)
            if errs:
                previous_feed = None
                raise RuntimeError("previous/seed feed is invalid; leaving it untouched: " + "; ".join(errs[:5]))
            prev = {d["id"]: d for d in previous_feed["dispensaries"]}
        published = previous_feed

        dispensaries = []
        live_success = 0

        def retain(did, ex):
            old = prev.get(did)
            entry = {
                "status": "error",
                "error": error_text(ex),
                "products": len(old["products"]) if old else 0,
                "kept_previous": bool(old),
                "fetched_at": old.get("fetched_at") if old else None,
                "dropped_nameless": 0,
            }
            status["shops"][did] = entry
            if old:
                dispensaries.append(copy.deepcopy(old))

        def accept(did, disp, dropped=0):
            old = prev.get(did)
            count = len(disp["products"])
            if old and old["products"] and count < len(old["products"]) * 0.5:
                status["warnings"].append("{} dropped from {} to {} products".format(
                    did, len(old["products"]), count))
            dispensaries.append(disp)
            status["shops"][did] = {
                "status": "ok", "error": None, "products": count,
                "kept_previous": False, "fetched_at": disp.get("fetched_at"),
                "dropped_nameless": dropped,
            }

        for did, builder, short in [(GLEAF_ID, build_gleaf, "gleaf"),
                                    (GG_ID, build_gg, "green-goods")]:
            try:
                if short in simulate:
                    raise RuntimeError("simulated failure for " + short)
                disp, prods = builder(False, now_utc())
                # Assign IDs before dropping nameless rows, as the original pipeline does.
                prods = assign_ids(did, prods)
                before = len(prods)
                prods = [p for p in prods if isinstance(p.get("name"), str) and p["name"].strip()]
                if not prods:
                    raise RuntimeError("menu returned no named products")
                disp["products"] = prods
            except Exception as ex:
                retain(did, ex)
                continue
            old = prev.get(did)
            if disp.get("hours") is None and old and old.get("hours") is not None:
                disp["hours"] = copy.deepcopy(old["hours"])
                status["warnings"].append(did + ": hours unavailable; kept previous hours")
            accept(did, disp, before - len(prods))
            live_success += 1

        try:
            sb = read_sweetbuds(CFG["sweetbuds_file"], schema, started, prev.get(SB_ID))
            accept(SB_ID, sb)
        except Exception as ex:
            retain(SB_ID, ex)

        known = {GLEAF_ID, GG_ID, SB_ID}
        if set(prev) - known:
            raise RuntimeError("previous feed contains dispensaries this script does not manage; leaving it untouched")

        dispensaries.sort(key=lambda d: d["id"])
        add_sizes(dispensaries)
        add_menus(dispensaries)
        add_v13(dispensaries)
        feed = wrap_dispensary({}, started)
        feed["dispensaries"] = dispensaries
        errs = validate(feed, schema)
        if errs:
            raise RuntimeError("validation failed; previous feed kept: " + "; ".join(errs[:10]))

        sb_changed = False
        candidate_sb = [d for d in dispensaries if d["id"] == SB_ID]
        if candidate_sb and not equal(candidate_sb[0], prev.get(SB_ID)):
            sb_changed = True

        if live_success == 0 and not sb_changed:
            status["errors"].append("no scripted shop refreshed; previous feed kept unchanged")
        else:
            # JSON serialization must succeed before replacing anything.
            atomic_write(feed_path, feed)
            published = feed
            status["feed_written"] = True

    except Exception as ex:
        status["errors"].append(error_text(ex))

    pubshops = {d["id"]: d for d in published["dispensaries"]} if published else {}
    if published:
        status["feed_generated_at"] = published["generated_at"]
        status["total_products"] = sum(len(d["products"]) for d in published["dispensaries"])

    if not status["feed_written"]:
        for did, entry in status["shops"].items():
            d = pubshops.get(did)
            entry["attempted_products"] = entry["products"]
            entry["products"] = len(d["products"]) if d else 0
            entry["fetched_at"] = d.get("fetched_at") if d else None
            entry["kept_previous"] = bool(d)

    finished = now_utc()
    sb = pubshops.get(SB_ID)
    times = shop_times(sb)
    info = {
        "oldest_fetched_at": None,
        "newest_fetched_at": None,
        "age_seconds": None,
        "age_hours": None,
        "stale": True,
        "stale_after_hours": CFG["sweetbuds_stale_hours"],
    }
    if times:
        oldest = min(times, key=parse_time)
        latest = max(times, key=parse_time)
        age = max(0, int((parse_time(finished) - parse_time(oldest)).total_seconds()))
        info.update({
            "oldest_fetched_at": oldest,
            "newest_fetched_at": latest,
            "age_seconds": age,
            "age_hours": round(age / 3600.0, 2),
            "stale": age > CFG["sweetbuds_stale_hours"] * 3600,
        })
    if info["stale"]:
        status["warnings"].append("Sweet Buds data is stale or missing")
    status["sweetbuds"] = info
    status["finished_at"] = finished

    failed = [d for d, s in status["shops"].items() if s["status"] != "ok"]
    if status["errors"]:
        status["status"] = "error"
    elif failed or status["warnings"]:
        status["status"] = "degraded"
    else:
        status["status"] = "ok"

    atomic_write(status_path, status)
    summary = {
        "last_run": started,
        "status": status["status"],
        "feed_written": status["feed_written"],
        "shops": {d: {"status": s["status"], "products": s["products"], "error": s["error"]}
                  for d, s in status["shops"].items()},
        "errors": status["errors"],
        "warnings": status["warnings"],
    }
    print(_ts() + " " + json.dumps(summary, sort_keys=True, ensure_ascii=False))
    if status["status"] == "error":
        return 1
    return 2 if failed else 0


def export_sweetbuds(feed_path, destination):
    schema = load_json(os.path.join(SCRIPT_BASE, "schema.json"))
    check_schema_supported(schema)
    feed = load_json(feed_path)
    errs = validate(feed, schema)
    if errs:
        raise RuntimeError("cannot export from invalid feed: " + "; ".join(errs[:5]))
    shops = [d for d in feed["dispensaries"] if d["id"] == SB_ID]
    if len(shops) != 1 or not shops[0]["products"]:
        raise RuntimeError("feed has no Sweet Buds products")
    directory = os.path.dirname(os.path.abspath(destination))
    if not os.path.isdir(directory):
        raise RuntimeError("export directory does not exist: " + directory)
    exported = copy.deepcopy(shops[0])
    add_sizes([exported])
    add_menus([exported])
    atomic_write(destination, exported)
    print("wrote {} ({} products)".format(destination, len(shops[0]["products"])))
    return 0


def _ts():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Refresh the self-hosted Weedo.live feed.")
    parser.add_argument("--config", default=os.path.join(SCRIPT_BASE, "config.json"))
    parser.add_argument("--output-dir", help="override the configured output directory")
    parser.add_argument("--force", action="store_true", help="run even outside the optional Eastern time window")
    parser.add_argument("--simulate-fail", action="append", default=[], choices=["gleaf", "green-goods"],
                        help="testing only: simulate a shop failure")
    parser.add_argument("--export-sweetbuds", nargs=2, metavar=("FEED", "DESTINATION"),
                        help="extract Sweet Buds from a full v1 feed into an upload file")
    args = parser.parse_args(argv)

    if args.export_sweetbuds:
        return export_sweetbuds(args.export_sweetbuds[0], args.export_sweetbuds[1])

    cfg = load_config(args.config, args.output_dir)
    if cfg["only_eastern_hours"] and not args.force:
        if not in_eastern_window(dt.datetime.now(dt.timezone.utc)):
            return 0

    lock = acquire_lock(cfg["lock_file"])
    if lock is None:
        print(_ts() + " another refresh is running; skipped")
        return 0
    try:
        return run(args.simulate_fail)
    finally:
        lock.close()  # The OS releases flock even if the process is killed.


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(_ts() + " refresh failed: " + error_text(exc), file=sys.stderr)
        sys.exit(1)
