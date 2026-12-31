#!/usr/bin/env python3
"""Offline tests for the Phase 1 synthetic publisher."""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "kit"))
import publish
import refresh as r


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="weedo-publish-")
        self.saved = {
            "FEED_PATH": publish.FEED_PATH,
            "STATUS_PATH": publish.STATUS_PATH,
            "LOG_PATH": publish.LOG_PATH,
            "LOCK_PATH": publish.LOCK_PATH,
        }
        publish.FEED_PATH = os.path.join(self.tmp, "feed.json")
        publish.STATUS_PATH = os.path.join(self.tmp, "status.json")
        publish.LOG_PATH = os.path.join(self.tmp, "logs", "refresh-log.jsonl")
        publish.LOCK_PATH = os.path.join(self.tmp, "refresh.lock")
        self.schema = r.load_json(os.path.join(ROOT, "schema.json"))

    def tearDown(self):
        for key, value in self.saved.items():
            setattr(publish, key, value)
        shutil.rmtree(self.tmp)

    def read(self, path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def feed_bytes(self):
        with open(publish.FEED_PATH, "rb") as f:
            return f.read()

    def test_success_validates_and_is_synthetic(self):
        code = publish.run(skip_probes=True, run_id="t1")
        self.assertEqual(code, 0)
        feed = self.read(publish.FEED_PATH)
        self.assertEqual(r.validate(feed, self.schema), [])
        self.assertEqual(sorted(feed), ["coverage", "dispensaries", "generated_at", "schema_version"])
        self.assertEqual(feed["schema_version"], "1.2")
        for shop in feed["dispensaries"]:
            self.assertTrue(shop["name"].startswith("TEST "))
            self.assertTrue(shop["id"].startswith("md-frederick-test-"))
            for product in shop["products"]:
                self.assertTrue(product["name"].startswith("TEST "))
                self.assertTrue(product["brand"].startswith("TEST "))
                self.assertEqual(product["fetched_at"], feed["generated_at"])
        status = self.read(publish.STATUS_PATH)
        self.assertEqual(status["mode"], "synthetic")
        self.assertTrue(status["ok"])
        self.assertEqual(status["last_success_generated_at"], feed["generated_at"])
        self.assertEqual(status["probes"], {})
        self.assertNotIn("real_collection", status)

    def test_second_run_changes_timestamps(self):
        publish.run(skip_probes=True, run_id="t1")
        first = self.read(publish.FEED_PATH)
        # Force a later clock so the second run cannot collide on the same second.
        original = publish.utc_now
        later = r.parse_time(first["generated_at"]) + __import__("datetime").timedelta(seconds=1)
        publish.utc_now = lambda: r.iso(later)
        try:
            publish.run(skip_probes=True, run_id="t2")
        finally:
            publish.utc_now = original
        second = self.read(publish.FEED_PATH)
        self.assertNotEqual(first["generated_at"], second["generated_at"])
        self.assertNotEqual(first["dispensaries"][0]["fetched_at"], second["dispensaries"][0]["fetched_at"])

    def test_failure_keeps_previous_feed(self):
        publish.run(skip_probes=True, run_id="ok")
        before = self.feed_bytes()
        first = self.read(publish.FEED_PATH)
        code = publish.run(simulate_failure=True, skip_probes=True, run_id="fail")
        self.assertEqual(code, 1)
        self.assertEqual(before, self.feed_bytes())
        status = self.read(publish.STATUS_PATH)
        self.assertFalse(status["ok"])
        self.assertEqual(status["status"], "error")
        self.assertFalse(status["feed_written"])
        self.assertEqual(status["last_success_generated_at"], first["generated_at"])
        self.assertIn("simulated failure", status["errors"][0])
        with open(publish.LOG_PATH, "r", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0]["ok"])
        self.assertFalse(lines[1]["ok"])
        self.assertEqual(lines[1]["run_id"], "fail")

    def test_log_trims_to_500(self):
        os.makedirs(os.path.dirname(publish.LOG_PATH), exist_ok=True)
        with open(publish.LOG_PATH, "w", encoding="utf-8") as f:
            for i in range(500):
                f.write(json.dumps({"n": i}) + "\n")
        publish.append_log({"n": 500})
        with open(publish.LOG_PATH, "r", encoding="utf-8") as f:
            lines = [line for line in f.read().splitlines() if line.strip()]
        self.assertEqual(len(lines), 500)
        self.assertEqual(json.loads(lines[0])["n"], 1)
        self.assertEqual(json.loads(lines[-1])["n"], 500)

    def test_pages_schema_stays_1_2(self):
        root = r.load_json(os.path.join(ROOT, "schema.json"))
        kit = r.load_json(os.path.join(ROOT, "kit", "schema.json"))
        self.assertEqual(root["properties"]["schema_version"]["const"], "1.2")
        self.assertEqual(kit["properties"]["schema_version"]["const"], "1.3")


if __name__ == "__main__":
    unittest.main(verbosity=2)
