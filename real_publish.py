#!/usr/bin/env python3
"""Real-mode feed assembly and status contract.

This module wraps kit/refresh.py validation and atomic writes. It does not
publish to the Pages feed while publication is still synthetic. Tests and the
private collector use it to prove the frozen real-mode status shape.
"""
import copy
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(ROOT, "kit")
sys.path.insert(0, KIT)
import refresh as r  # noqa: E402

MODE = "real"
SHOP_IDS = (r.GLEAF_ID, r.GG_ID, r.SB_ID)
STATUS_KEYS = (
    "errors",
    "feed_generated_at",
    "feed_written",
    "finished_at",
    "last_run",
    "last_success_generated_at",
    "mode",
    "ok",
    "run_id",
    "shops",
    "status",
    "total_products",
)
SHOP_KEYS = ("error", "fetched_at", "kept_previous", "products", "status")
SB_CARRY_ERROR = "not collected this run (browser-only source); previous menu kept"
CARRY_ERROR = "not collected this run; previous menu kept"


def shop_map(feed):
    if not isinstance(feed, dict):
        return {}
    return {d["id"]: d for d in feed.get("dispensaries") or [] if isinstance(d, dict) and d.get("id")}


def product_count(shop):
    if not shop:
        return 0
    return len(shop.get("products") or [])


def counts_from_feed(feed):
    shops = shop_map(feed)
    per_shop = {did: product_count(shops.get(did)) for did in SHOP_IDS}
    return per_shop, sum(per_shop.values())


def carry_error(did):
    if did == r.SB_ID:
        return SB_CARRY_ERROR
    return CARRY_ERROR


def assemble(previous_feed, fresh_shops, started, finished, run_id, last_success):
    previous = shop_map(previous_feed)
    fresh_shops = fresh_shops or {}
    shops_status = {}
    dispensaries = []
    errors = []
    fresh_count = 0

    for did in SHOP_IDS:
        fresh = fresh_shops.get(did)
        old = previous.get(did)
        if isinstance(fresh, dict) and fresh.get("products"):
            shop = copy.deepcopy(fresh)
            shop["products"] = sorted(shop.get("products") or [], key=lambda p: p["id"])
            dispensaries.append(shop)
            shops_status[did] = {
                "error": None,
                "fetched_at": shop.get("fetched_at"),
                "kept_previous": False,
                "products": product_count(shop),
                "status": "ok",
            }
            fresh_count += 1
            continue
        if old and old.get("products"):
            kept = copy.deepcopy(old)
            dispensaries.append(kept)
            message = carry_error(did)
            shops_status[did] = {
                "error": message,
                "fetched_at": kept.get("fetched_at"),
                "kept_previous": True,
                "products": product_count(kept),
                "status": "kept_previous",
            }
            errors.append("{}: {}".format(did, message))
            continue
        shops_status[did] = {
            "error": "shop failed and no previous menu was available",
            "fetched_at": None,
            "kept_previous": False,
            "products": 0,
            "status": "error",
        }
        errors.append("{}: shop failed and no previous menu was available".format(did))

    rest_kept_or_ok = all(entry["status"] in ("ok", "kept_previous") for entry in shops_status.values())
    can_publish = fresh_count >= 1 and rest_kept_or_ok and len(dispensaries) == len(SHOP_IDS)

    published = previous_feed if isinstance(previous_feed, dict) else None
    feed_written = False
    if can_publish:
        dispensaries.sort(key=lambda d: d["id"])
        r.add_sizes(dispensaries)
        r.add_menus(dispensaries)
        candidate = {
            "schema_version": "1.2",
            "generated_at": started,
            "coverage": {"zips": ["21703"], "label": "Frederick, MD"},
            "dispensaries": dispensaries,
        }
        schema = r.load_json(os.path.join(KIT, "schema.json"))
        errs = r.validate(candidate, schema)
        if errs:
            can_publish = False
            errors.append("validation failed; previous feed kept: " + "; ".join(errs[:10]))
        else:
            published = candidate
            feed_written = True
            last_success = started

    per_shop, total = counts_from_feed(published)
    for did in SHOP_IDS:
        shops_status[did]["products"] = per_shop.get(did, 0)
        if published and did in shop_map(published):
            shops_status[did]["fetched_at"] = shop_map(published)[did].get("fetched_at")

    if feed_written:
        top = "ok" if all(entry["status"] == "ok" for entry in shops_status.values()) else "degraded"
        ok = True
    else:
        top = "error"
        ok = False
        if not errors:
            errors.append("no shop refreshed; previous feed kept unchanged")

    status = {
        "errors": errors if not feed_written or top != "ok" else [],
        "feed_generated_at": published.get("generated_at") if isinstance(published, dict) else None,
        "feed_written": feed_written,
        "finished_at": finished,
        "last_run": started,
        "last_success_generated_at": last_success,
        "mode": MODE,
        "ok": ok,
        "run_id": str(run_id),
        "shops": shops_status,
        "status": top,
        "total_products": total,
    }
    # Degraded publishes still report the carried-over shop in errors, matching the frozen sample.
    if feed_written and top == "degraded":
        status["errors"] = errors
    return published, status, feed_written


def assert_status_shape(status):
    if tuple(sorted(status)) != tuple(sorted(STATUS_KEYS)):
        raise AssertionError("real status keys {} != {}".format(sorted(status), sorted(STATUS_KEYS)))
    if status.get("mode") != MODE:
        raise AssertionError("mode must be real")
    if status.get("status") not in ("ok", "degraded", "error"):
        raise AssertionError("unexpected top-level status")
    shops = status.get("shops") or {}
    if tuple(sorted(shops)) != tuple(sorted(SHOP_IDS)):
        raise AssertionError("unexpected shop ids")
    for did, entry in shops.items():
        if tuple(sorted(entry)) != tuple(sorted(SHOP_KEYS)):
            raise AssertionError("shop {} keys {} != {}".format(did, sorted(entry), sorted(SHOP_KEYS)))
        if entry.get("status") not in ("ok", "kept_previous", "error"):
            raise AssertionError("unexpected shop status for " + did)


def assert_counts_match_feed(status, feed):
    per_shop, total = counts_from_feed(feed)
    if status.get("total_products") != total:
        raise AssertionError("total_products {} != feed {}".format(status.get("total_products"), total))
    for did in SHOP_IDS:
        got = (status.get("shops") or {}).get(did, {}).get("products")
        if got != per_shop.get(did, 0):
            raise AssertionError("{} products {} != feed {}".format(did, got, per_shop.get(did, 0)))
