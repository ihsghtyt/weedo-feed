# Weedo.live public feed

This repository publishes the Weedo.live dispensary feed as static JSON on GitHub Pages.

**The published data is SYNTHETIC for now.** Shop names, product names, and brands start with `TEST `, and prices are fake. Real Frederick, MD menu prices and products are not published to Pages until publication is approved.

## Endpoints

GitHub Pages serves the repository root:

- Feed: https://ihsghtyt.github.io/weedo-feed/feed.json
- Status: https://ihsghtyt.github.io/weedo-feed/status.json
- Schema: https://ihsghtyt.github.io/weedo-feed/schema.json
- Index: https://ihsghtyt.github.io/weedo-feed/

`feed.json` follows **schema version 1.2**. The public `schema.json` is that schema.

## How refresh works

A GitHub Actions workflow runs every 30 minutes (`cron: 7,37 * * * *`) on the default branch, and can also be started by hand. The minutes are offset from :00 and :30 because GitHub often delays or drops schedules at the top of the hour.

1. The existing generator in `kit/` is imported, not rewritten. Its validation, atomic write, and lock helpers are reused.
2. Publication does **not** fetch live shop menus. `publish.py` builds a synthetic feed, stamps fresh `generated_at` and `fetched_at` values, and validates the result against schema 1.2.
3. `status.json` records the run. It includes `"mode": "synthetic"`, the last run time, ok or fail, the last successful `generated_at`, per-shop product counts, and errors.
4. Every run appends one JSON line to `logs/refresh-log.jsonl` with timestamp, run id, mode, ok, product counts, and error message. The log keeps the last 500 lines.
5. The same run makes one lightweight read-only GET to each real menu source the generator uses (gLeaf Sweed API, Green Goods Jane, Sweet Buds Dutchie) and records the HTTP status or error under `status.json` `probes`. Probe response bodies are discarded and are not published.
6. If the new feed validates, the workflow commits `feed.json`, `status.json`, and the log to `main`.
7. If the run fails, `feed.json` is left unchanged, `status.json` and the log are still updated, and the job ends red.

`kit/refresh.py` is the original stdlib generator: file lock, atomic write, last valid feed kept on failure. `kit/test_refresh.py` is the original offline test suite. The kit fixtures in this repository are synthetic stand-ins so tests can run without publishing real shop menus.

## Real collection, not published

Successful synthetic runs also execute the real generator (`kit/refresh.py`) in a private temporary directory. That output is uploaded as a workflow artifact named `real-collection-<run id>`. It is not committed and is not copied onto Pages.

`status.json` gets a `real_collection` summary: per-shop product counts, errors, and HTTP results. The summary does not include product names or prices.

Sweet Buds is not fetched live. The generator reads `ops/sweetbuds.json` when that file is present. Push that file separately when a new Dutchie capture is ready. If it is missing, Sweet Buds is recorded as an error and the published synthetic feed is left alone.

A failed real collection cannot overwrite `feed.json`. The collector writes only to the artifact directory and checks that the published feed bytes did not change.

Real-mode `status.json` follows a frozen contract: `mode` is `"real"`, top-level `status` is `ok`, `degraded`, or `error`, and each shop `status` is `ok`, `kept_previous`, or `error`. A carried-over shop such as Sweet Buds uses `kept_previous: true`, keeps its older `fetched_at`, and keeps its previous product count. `total_products` and the per-shop counts must match `feed.json`. Real mode publishes when at least one shop is fresh and every other shop is `kept_previous`. It never publishes if every shop failed. That code path is covered by `test_real_publish.py`. Pages still serves the synthetic feed.

## Trigger a run manually

1. Open [Actions → Refresh synthetic feed](https://github.com/ihsghtyt/weedo-feed/actions/workflows/refresh.yml).
2. Click **Run workflow**.
3. Leave **Simulate a refresh failure** unchecked for a normal run, or check it to confirm that a failure keeps the previous `feed.json`.
4. Watch the run. A failed simulation should be red, with `status.json` showing the error and `feed.json` unchanged.

The workflow uses concurrency group `weedo-feed-refresh` with `cancel-in-progress: false`, so runs never overlap.

## Simulate a failure without workflow_dispatch

A push to `main` that adds or updates `ops/simulate-fail` starts the workflow and forces a failed refresh. The job should go red, `feed.json` should stay byte-identical, and `status.json` plus `logs/refresh-log.jsonl` should record the error.

Delete `ops/simulate-fail` and push again to recover. The next run should be green and write a new `generated_at`.

## Local commands

```sh
python3 -B kit/test_refresh.py
python3 -B test_publish.py
python3 -B test_collect_real.py
python3 -B publish.py
python3 -B collect_real.py --artifact-dir /tmp/weedo-real-artifact
```
