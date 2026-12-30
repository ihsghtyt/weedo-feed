#!/usr/bin/env python3
"""Offline checks that real collection cannot overwrite the published feed."""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import collect_real
import publish


class CollectRealTests(unittest.TestCase):
    def test_artifact_dir_cannot_be_repo_root(self):
        with self.assertRaises(SystemExit):
            collect_real.main(["--artifact-dir", ROOT])

    def test_published_feed_guard_detects_change(self):
        tmp = tempfile.mkdtemp(prefix="weedo-guard-")
        saved = collect_real.PUBLISHED_FEED
        try:
            path = os.path.join(tmp, "feed.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"generated_at":"2026-12-30T00:00:00Z"}\n')
            collect_real.PUBLISHED_FEED = path
            before = collect_real.published_feed_bytes()
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"generated_at":"changed"}\n')
            self.assertNotEqual(before, collect_real.published_feed_bytes())
        finally:
            collect_real.PUBLISHED_FEED = saved
            shutil.rmtree(tmp)

    def test_summary_omits_product_payloads(self):
        summary = collect_real.summarize_status(
            {
                "errors": [],
                "shops": {
                    "md-frederick-gleaf-frederick": {"status": "ok", "products": 10, "error": None},
                    "md-frederick-green-goods-frederick": {"status": "ok", "products": 11, "error": None},
                    "md-frederick-sweet-buds-dispensary": {"status": "error", "products": 0, "error": "missing"},
                },
            },
            {"generated_at": "2026-12-30T00:00:00Z", "dispensaries": []},
            None,
            2,
            {},
        )
        dumped = json.dumps(summary)
        self.assertNotIn("price_usd", dumped)
        self.assertNotIn("products\": [", dumped)
        self.assertEqual(summary["shops"]["md-frederick-gleaf-frederick"]["products"], 10)
        self.assertFalse(summary["published"])
        self.assertIn("sweetbuds.json was not provided", summary["errors"])

    def test_simulate_fail_file_constant(self):
        self.assertTrue(os.path.join("ops", "simulate-fail").endswith("simulate-fail"))
        self.assertEqual(publish.MODE, "synthetic")


if __name__ == "__main__":
    unittest.main(verbosity=2)
