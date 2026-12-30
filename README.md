# Weedo.live public feed

This repository publishes the Weedo.live dispensary feed as static JSON on GitHub Pages.

**The data is SYNTHETIC for now.** Phase 1 uses clearly fake shops and products. Every shop name, product name, and brand starts with `TEST `, and prices are fake. Real Frederick, MD menu prices and products are not published yet.

## Endpoints

GitHub Pages serves the repository root:

- Feed: https://ihsghtyt.github.io/weedo-feed/feed.json
- Status: https://ihsghtyt.github.io/weedo-feed/status.json
- Schema: https://ihsghtyt.github.io/weedo-feed/schema.json
- Index: https://ihsghtyt.github.io/weedo-feed/

`feed.json` follows **schema version 1.2**. The public `schema.json` is that schema.

## How refresh works

A GitHub Actions workflow runs every 30 minutes and can also be started by hand.

1. The existing generator in `kit/` is imported, not rewritten. Its validation, atomic write, and lock helpers are reused.
2. Phase 1 does **not** fetch live shop menus for publication. `publish.py` builds a synthetic feed, stamps fresh `generated_at` and `fetched_at` values, and validates the result against schema 1.2.
3. `status.json` records the run. It includes `"mode": "synthetic"`, the last run time, ok or fail, the last successful `generated_at`, per-shop product counts, and errors.
4. Every run appends one JSON line to `logs/refresh-log.jsonl` with timestamp, run id, mode, ok, product counts, and error message. The log keeps the last 500 lines.
5. The same run makes one lightweight read-only GET to each real menu source the generator uses (gLeaf Sweed API, Green Goods Jane, Sweet Buds Dutchie) and records the HTTP status or error under `status.json` `probes`. Probe response bodies are discarded and are not published.
6. If the new feed validates, the workflow commits `feed.json`, `status.json`, and the log to `main`.
7. If the run fails, `feed.json` is left unchanged, `status.json` and the log are still updated, and the job ends red.

`kit/refresh.py` is the original stdlib generator: file lock, atomic write, last valid feed kept on failure. `kit/test_refresh.py` is the original offline test suite. The kit fixtures in this repository are synthetic stand-ins so tests can run without publishing real shop menus.

## Trigger a run manually

1. Open [Actions → Refresh synthetic feed](https://github.com/ihsghtyt/weedo-feed/actions/workflows/refresh.yml).
2. Click **Run workflow**.
3. Leave **Simulate a refresh failure** unchecked for a normal run, or check it to confirm that a failure keeps the previous `feed.json`.
4. Watch the run. A failed simulation should be red, with `status.json` showing the error and `feed.json` unchanged.

The workflow uses concurrency group `weedo-feed-refresh` with `cancel-in-progress: false`, so runs never overlap.

## Local commands

```sh
python3 -B kit/test_refresh.py
python3 -B test_publish.py
python3 -B publish.py
```
