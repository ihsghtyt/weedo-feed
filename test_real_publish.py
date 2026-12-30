#!/usr/bin/env python3
"""Offline tests for the frozen real-mode status contract."""
import copy
import json
import os
import sys
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "kit"))
import real_publish
import refresh as r


def load_seed():
    return r.load_json(os.path.join(ROOT, "kit", "seed-feed.json"))


def freshen(shop, timestamp):
    shop = copy.deepcopy(shop)
    shop["fetched_at"] = timestamp
    for product in shop["products"]:
        product["fetched_at"] = timestamp
    return shop


class RealPublishTests(unittest.TestCase):
    def setUp(self):
        self.seed = load_seed()
        self.by_id = {d["id"]: d for d in self.seed["dispensaries"]}
        self.started = "2026-12-30T14:30:05Z"
        self.finished = "2026-12-30T14:30:41Z"

    def test_degraded_kept_previous_sweet_buds(self):
        previous = copy.deepcopy(self.seed)
        fresh = {
            r.GLEAF_ID: freshen(self.by_id[r.GLEAF_ID], "2026-12-30T14:30:12Z"),
            r.GG_ID: freshen(self.by_id[r.GG_ID], "2026-12-30T14:30:29Z"),
        }
        feed, status, written = real_publish.assemble(
            previous, fresh, self.started, self.finished, "EXAMPLE-0000000000", previous["generated_at"]
        )
        self.assertTrue(written)
        real_publish.assert_status_shape(status)
        real_publish.assert_counts_match_feed(status, feed)
        self.assertEqual(status["mode"], "real")
        self.assertTrue(status["ok"])
        self.assertTrue(status["feed_written"])
        self.assertEqual(status["status"], "degraded")
        self.assertEqual(status["shops"][r.GLEAF_ID]["status"], "ok")
        self.assertEqual(status["shops"][r.GG_ID]["status"], "ok")
        sb = status["shops"][r.SB_ID]
        self.assertEqual(sb["status"], "kept_previous")
        self.assertTrue(sb["kept_previous"])
        self.assertEqual(sb["error"], real_publish.SB_CARRY_ERROR)
        self.assertEqual(sb["fetched_at"], self.by_id[r.SB_ID]["fetched_at"])
        self.assertEqual(sb["products"], len(self.by_id[r.SB_ID]["products"]))
        published_sb = [d for d in feed["dispensaries"] if d["id"] == r.SB_ID][0]
        self.assertEqual(published_sb["fetched_at"], self.by_id[r.SB_ID]["fetched_at"])
        self.assertEqual(published_sb["products"], self.by_id[r.SB_ID]["products"])
        self.assertEqual(feed["generated_at"], self.started)
        self.assertEqual(status["feed_generated_at"], self.started)
        self.assertEqual(status["last_success_generated_at"], self.started)
        self.assertEqual(
            status["total_products"],
            sum(len(d["products"]) for d in feed["dispensaries"]),
        )
        self.assertIn(real_publish.SB_CARRY_ERROR, status["errors"][0])

        sample = {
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
        }
        self.assertEqual(set(status), sample)

    def test_all_shops_failed_does_not_publish(self):
        previous = copy.deepcopy(self.seed)
        before = json.dumps(previous, sort_keys=True)
        feed, status, written = real_publish.assemble(
            previous, {}, self.started, self.finished, "fail-all", previous["generated_at"]
        )
        self.assertFalse(written)
        real_publish.assert_status_shape(status)
        real_publish.assert_counts_match_feed(status, feed)
        self.assertFalse(status["ok"])
        self.assertFalse(status["feed_written"])
        self.assertEqual(status["status"], "error")
        self.assertEqual(json.dumps(feed, sort_keys=True), before)
        self.assertEqual(status["feed_generated_at"], previous["generated_at"])
        self.assertEqual(status["last_success_generated_at"], previous["generated_at"])
        for did in real_publish.SHOP_IDS:
            self.assertEqual(status["shops"][did]["status"], "kept_previous")
            self.assertTrue(status["shops"][did]["kept_previous"])

    def test_one_fresh_shop_publishes_when_others_kept(self):
        previous = copy.deepcopy(self.seed)
        fresh = {r.GLEAF_ID: freshen(self.by_id[r.GLEAF_ID], "2026-12-30T14:30:12Z")}
        feed, status, written = real_publish.assemble(
            previous, fresh, self.started, self.finished, "one-fresh", previous["generated_at"]
        )
        self.assertTrue(written)
        self.assertEqual(status["status"], "degraded")
        self.assertEqual(status["shops"][r.GLEAF_ID]["status"], "ok")
        self.assertEqual(status["shops"][r.GG_ID]["status"], "kept_previous")
        self.assertEqual(status["shops"][r.SB_ID]["status"], "kept_previous")
        real_publish.assert_counts_match_feed(status, feed)

    def test_published_pages_feed_stays_synthetic(self):
        feed = r.load_json(os.path.join(ROOT, "feed.json"))
        for shop in feed["dispensaries"]:
            self.assertTrue(shop["name"].startswith("TEST "))
            self.assertTrue(shop["id"].startswith("md-frederick-test-"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
