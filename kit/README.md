# Weedo.live self-hosted feed

This kit refreshes the Weedo.live dispensary feed for zip 21703 (Frederick, MD) as a cPanel cron job. It needs only Python 3.6 or newer and its standard library. No packages need to be installed.

Every run fetches gLeaf and Green Goods and merges Sweet Buds from a separate file. The output uses feed schema 1.2, existing IDs, sorted keys and sorted products. Each product has size_g, its total net weight in grams, or null when that weight is unknown or ambiguous; the original size string is unchanged. Upload refresh.py and schema.json together when upgrading. An existing valid 1.0 or 1.1 feed is accepted as a fallback and upgraded on the next successful run.

Each product also has `menu`, which says where its published `price_usd` came from: `"adult"`, `"med"`, or `null`. For gLeaf, the recreational list wins when a variant is on both lists, and medical-only variants are `"med"`. For Green Goods, the adult-use store (5470) wins over the medical store (2612), and medical-only products are `"med"`. Sweet Buds is tagged only if its captured data or menu URL explicitly gives a `menuType` or `pricingType`; the current capture does not, so those products are `null`. A shop whose refresh fails keeps the menu values of its previous products. Older products that never recorded a menu become `null` until that shop is refreshed.

## Install

Before installing, find your cPanel username and server host. In the commands below, replace USERNAME with that username. cPanel homes are usually /home/USERNAME; check if yours differs.

1. **Create two folders** in cPanel File Manager:
   - /home/USERNAME/weedo-feed/ — private folder for the script and its input files. Keep this outside public_html.
   - /home/USERNAME/public_html/feed/ — public folder for the feed. If this folder already exists, check its contents before replacing anything.

2. **Upload the private files** to /home/USERNAME/weedo-feed/:
   - refresh.py
   - rrdecode.py
   - config.json
   - schema.json
   - sweetbuds.json
   - seed-feed.json

   seed-feed.json is the initial fallback if the very first run has a shop failure. Later runs use the existing public feed as their fallback. README.md and test_refresh.py do not need to be installed.

3. **Upload the public files** to /home/USERNAME/public_html/feed/:
   - .htaccess — enable Settings > Show Hidden Files (dotfiles) in File Manager to see it.
   - schema.json — optional public copy of the same schema.

   Set folder permissions to 755 and public file permissions to 644.

4. **Set config.json.** The default output_dir is ~/public_html/feed. If weedo.live uses a different document root, change it. Other relative paths are relative to the folder containing config.json.
   - output_dir: public folder where feed.json and status.json are written.
   - sweetbuds_file: private Sweet Buds input file.
   - seed_feed: initial fallback; set to null to disable it.
   - lock_file: private lock that prevents overlapping runs.
   - timeout_seconds: timeout for each network request (one retry is made for temporary errors).
   - max_runtime_seconds: stops starting new requests after this many seconds.
   - sweetbuds_stale_hours: marks Sweet Buds stale in status.json after this age; default 24.
   - only_eastern_hours: when true, skips runs outside 8:00–21:59 America/New_York.

5. **Check Python.** In cPanel Terminal, if available, run:
   
   ```sh
   date
   which python3
   python3 --version
   ```

   Python 3.6 or later is required. If Terminal is unavailable, the host can tell you the Python path and server timezone. Live runs and offline tests passed on Python 3.8 and 3.13. Python 3.6 syntax was checked, but the kit was not run on 3.6 itself.

6. **Run once manually:**

   ```sh
   /usr/bin/python3 -B /home/USERNAME/weedo-feed/refresh.py --force --config /home/USERNAME/weedo-feed/config.json
   ```

   Use the actual Python path from the previous step. Without a terminal, create the cron job below and check the log after its next run.

7. **Add the cron job** in cPanel > Cron Jobs, with Minute */30, Hour 8-21, and the other fields *:

   ```sh
   0,30 8-21 * * * /usr/bin/python3 -B /home/USERNAME/weedo-feed/refresh.py --config /home/USERNAME/weedo-feed/config.json >> /home/USERNAME/weedo-feed/refresh.log 2>&1
   ```

   You can use */30 instead of 0,30 for the minute. This runs every 30 minutes from 8:00 through 21:30 (9:30 PM), daily.

   **Cron uses the server's timezone, which may not be Eastern Time.** The line above is correct only if the server is on America/New_York. For any other server timezone, set "only_eastern_hours": true in config.json and schedule the job every 30 minutes around the clock:

   ```sh
   0,30 * * * * /usr/bin/python3 -B /home/USERNAME/weedo-feed/refresh.py --config /home/USERNAME/weedo-feed/config.json >> /home/USERNAME/weedo-feed/refresh.log 2>&1
   ```

   The script then skips runs outside 8:00 AM–9:59 PM Eastern, including daylight saving changes. It needs no special timezone support from cron.

8. **Check the public feed** without logging in:

   ```sh
   curl -i https://weedo.live/feed/feed.json
   curl -i https://weedo.live/feed/status.json
   ```

   Both should return JSON. Check for Content-Type: application/json, Access-Control-Allow-Origin: *, and Cache-Control: public, max-age=60. Opening https://weedo.live/feed/ should not show a file listing.

9. Once this works, switch the consuming apps to https://weedo.live/feed/feed.json. The existing bot refresh is separate; keep or change it so the bot still sends Sweet Buds updates here.

## Updating Sweet Buds

Sweet Buds uses Dutchie, which blocks scripted requests, so the server does not fetch its menu. The bot, or a person, periodically uploads a new sweetbuds.json.

sweetbuds.json contains **one dispensary object**, exactly as Sweet Buds appears in the v1 feed's dispensaries list (id md-frederick-sweet-buds-dispensary), including its products. On the bot's computer, after capturing a new read-only browser copy and merging it into the local feed with merge_sweetbuds.py, export it with:

```sh
python3 -B /workspace/weedo-selfhost/refresh.py --export-sweetbuds /workspace/weedo-feed/feed.json /tmp/sweetbuds.json
```

The local /workspace/weedo-feed/merge_sweetbuds.py takes Sweet Buds timestamps from the modification times of raw/sweetbuds_*.json. Only rerun that merge after a new capture; otherwise export from the existing feed.

Upload the exported file to the **private** folder /home/USERNAME/weedo-feed/, using cPanel File Manager, SFTP, or the cPanel file upload API later. Prefer uploading under a temporary name, such as sweetbuds.upload.json, then replacing sweetbuds.json by renaming the temporary file. If the hosting file manager cannot rename over an existing file, a direct replacement is still safe in the sense that an incomplete or invalid file is rejected and the previous published products are kept.

The next cron run merges the file. Every Sweet Buds product keeps the fetched_at recorded when it was captured. Uploading the same file again does not make it newer. If the file is missing, invalid, empty, or older than the published Sweet Buds data, the server keeps the previous Sweet Buds products and records an error.

## How to tell if it's broken

Open **https://weedo.live/feed/status.json**.

- status is ok, degraded, or error.
- last_run and finished_at are UTC timestamps. During active hours, last_run should normally be less than about an hour old. Overnight it will be older; that is expected.
- shops lists each shop's status, error, products, kept_previous and fetched_at.
- sweetbuds shows age_hours based on the oldest Sweet Buds product. stale becomes true after sweetbuds_stale_hours (24 by default). This age is calculated when the cron job runs, so also compare oldest_fetched_at with the current time.
- feed_written says whether that run replaced feed.json. feed_generated_at is the timestamp of the feed currently published (or of the seed if the first run published nothing).

Read /home/USERNAME/weedo-feed/refresh.log for earlier runs. Exit code 0 means success or a skipped overlapping/out-of-hours run, 2 means at least one shop failed but the run finished, and 1 means an error prevented publication.

What happens on failure:
- If one live shop fails, its previous products and timestamps are kept while the other shop updates.
- If both gLeaf and Green Goods fail and there is no new Sweet Buds data, feed.json is left unchanged.
- If the assembled feed fails validation, feed.json is left unchanged and status.json records the error.
- A valid feed is written to a temporary file in the same folder and renamed over feed.json, so readers never see a half-written file.
- If two runs overlap, the second exits without changing anything. The operating system releases the lock if a process stops. Do not delete refresh.lock while a run may be active.

The server must allow outbound HTTPS to web-ui-production.sweedpos.com, www.gleaf.com, visitgreengoods.com and dmerch.iheartjane.com. If a request fails with a certificate error, the host needs to fix its CA certificates; the script does not disable certificate checks.

## Local tests

```sh
python3 -B test_refresh.py
```

These tests are offline and use temporary folders. To manually simulate one live-run failure, add --simulate-fail gleaf or --simulate-fail green-goods. Use --output-dir with a temporary folder for tests.

schema.json is an exact copy of the published Weedo feed v1 schema.
