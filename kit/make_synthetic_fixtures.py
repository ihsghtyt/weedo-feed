#!/usr/bin/env python3
"""Build schema 1.2 test fixtures with fake shops and TEST products.

The original kit tests load seed-feed.json and sweetbuds.json. Phase 1 keeps
those files synthetic so the public repository never holds real menu prices.
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import refresh as r

TS = "2026-12-29T12:00:00Z"


def product(disp_id, brand, name, size, price, category, menu, size_g):
    slug = r.slugify("-".join(x for x in [brand, name, size] if x))
    return {
        "brand": brand,
        "category": category,
        "cbd_pct": 0.1,
        "fetched_at": TS,
        "id": "{}:{}".format(disp_id, slug),
        "in_stock": True,
        "menu": menu,
        "name": name,
        "price_usd": price,
        "size": size,
        "size_g": size_g,
        "source_url": "https://example.test/menu",
        "strain": "TEST Strain",
        "strain_type": "hybrid",
        "thc_pct": 1.23,
    }


def shop(disp_id, name, street, platform, url, products):
    products = sorted(products, key=lambda p: p["id"])
    return {
        "address": {"street": street, "city": "Frederick", "state": "MD", "zip": "21703"},
        "delivery": False,
        "fetched_at": TS,
        "hours": {
            "fri": "10:00-18:00",
            "mon": "10:00-18:00",
            "sat": "10:00-18:00",
            "sun": "10:00-16:00",
            "thu": "10:00-18:00",
            "tue": "10:00-18:00",
            "wed": "10:00-18:00",
        },
        "id": disp_id,
        "license_type": "both",
        "menu_source": {"platform": platform, "url": url},
        "name": name,
        "phone": "(301) 555-0100",
        "pickup": True,
        "products": products,
        "website": "https://example.test/" + disp_id,
    }


def build():
    gleaf = shop(
        r.GLEAF_ID,
        "TEST gLeaf Fixture",
        "1 TEST Street",
        "other",
        "https://example.test/gleaf",
        [
            product(r.GLEAF_ID, "TEST Brand", "TEST Alpha Flower", "3.5g", 1.11, "flower", "adult", 3.5),
            product(r.GLEAF_ID, "TEST Brand", "TEST Beta Vape", "1g", 2.22, "vape", "med", 1),
            product(r.GLEAF_ID, "TEST Brand", "TEST Gamma Pre-Roll", "1g", 3.33, "pre-roll", "adult", 1),
        ],
    )
    gg = shop(
        r.GG_ID,
        "TEST Green Goods Fixture",
        "2 TEST Street",
        "jane",
        "https://example.test/green-goods",
        [
            product(r.GG_ID, "TEST Brand", "TEST Delta Flower", "7g", 4.44, "flower", "adult", 7),
            product(r.GG_ID, "TEST Brand", "TEST Epsilon Edible", "Each", 5.55, "edible", "med", None),
            product(r.GG_ID, "TEST Brand", "TEST Zeta Concentrate", "1g", 6.66, "concentrate", "adult", 1),
        ],
    )
    sb = shop(
        r.SB_ID,
        "TEST Sweet Buds Fixture",
        "3 TEST Street",
        "dutchie",
        "https://example.test/sweet-buds",
        [
            product(r.SB_ID, "TEST Brand", "TEST Eta Flower", "3.5g", 7.77, "flower", None, 3.5),
            product(r.SB_ID, "TEST Brand", "TEST Theta Vape", "0.5g", 8.88, "vape", None, 0.5),
            product(r.SB_ID, "TEST Brand", "TEST Iota Other", "Each", 9.99, "other", None, None),
        ],
    )
    feed = {
        "schema_version": "1.2",
        "generated_at": TS,
        "coverage": {"zips": ["21703"], "label": "Frederick, MD"},
        "dispensaries": [gleaf, gg, sb],
    }
    schema = r.load_json(os.path.join(BASE, "schema.json"))
    errs = r.validate(feed, schema)
    if errs:
        raise SystemExit("synthetic seed invalid: " + "; ".join(errs[:10]))
    r.atomic_write(os.path.join(BASE, "seed-feed.json"), feed)
    r.atomic_write(os.path.join(BASE, "sweetbuds.json"), sb)
    print("wrote synthetic seed-feed.json and sweetbuds.json")


if __name__ == "__main__":
    build()
