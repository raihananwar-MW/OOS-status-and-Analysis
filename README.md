# OOS status and Analysis

Out-of-stock and PO tracker for **KSA, UAE and QCOM**. It shows the True OOS share of GMV, what causes it (vendor OOS, no PO raised, PO late, PO on the way, KSA transfer orders), PO and ETA status, action lists and a daily trend.

It's a static dashboard: one HTML page with two JSON data files, served by nginx. It runs anywhere a Docker container runs, and is set up for **Coolify**.

## What's in the repo

| Path | What it is |
|---|---|
| `public/index.html` | The dashboard page (filters, cards, charts, tables) |
| `public/dash.js` | Small runtime: loads the data, keeps the filters in the URL, recalculates and redraws |
| `public/vendor/d3.min.js` | d3 v7 (charts), bundled so the page needs no outside CDN |
| `public/data/skus.json` | One row per SKU with sales (smaller SKUs grouped), rebuilt daily |
| `public/data/history.json` | One row per day, for the trend charts |
| `pipeline/build_v2.py` | Builds the two data files from DailyInput, the Daily OOS Report workbook and NetSuite |
| `pipeline/ksa_rop.json` | KSA ROP list (ROP Master File 2026, Country = KSA) |
| `Dockerfile`, `nginx.conf`, `docker-entrypoint.d/` | Container for Coolify |

## Deploy on Coolify

1. In Coolify: **+ New Resource → Public/Private Repository (GitHub App)** and pick this repo, branch `main`.
2. **Build pack: Dockerfile** (the repo root has the Dockerfile). Port: **80**.
3. Set the domain, e.g. `https://oos.yourdomain.com`.
4. Protect it (the data is internal). Either:
   - set environment variables `BASIC_AUTH_USER` and `BASIC_AUTH_PASSWORD` (the container turns on a password prompt), or
   - put it behind your SSO (Cloudflare Access, or Coolify/Traefik forward-auth).
5. Turn on **Automatic deployment** on push, so each daily data commit goes live by itself.
6. Health check path: `/healthz`.

To run it locally: `docker build -t oos-tracker . && docker run -p 8080:80 oos-tracker`, then open http://localhost:8080. Or, with no Docker: `cd public && python3 -m http.server`.

## How the data is refreshed

Every day at 12:30 Dubai time a Claude scheduled task:

1. reads DailyInput (columns found by header name) and the Qcom and Master tabs of the Daily OOS Report workbook (Google Sheets, read-only),
2. runs read-only SuiteQL queries in NetSuite: item Stock/B2B and Brand Segment, open PO lines, KSA cross-border TOs, vendor Item O/S flags, and the last PO for no-PO SKUs,
3. runs `pipeline/build_v2.py` to build `skus.json` and `history.json`,
4. commits the two files to `public/data/` on `main`, which makes Coolify redeploy.

The exact queries and steps are in [`pipeline/REFRESH.md`](pipeline/REFRESH.md). `build_v2.py` only reads its input files; it never writes to the Google Sheets or NetSuite.

## Rules (same as the Daily Stock Cover report)

- **Markets:** KSA = DailyInput country KSA. QCOM = UAE SKUs marked "Yes" on the Qcom tab. UAE = every other UAE SKU.
- **Dropped:** the School, Party and Unknown categories. Virtual bundles (BNDL, CBNDL, CNBDL, CONFIG, FLASH, FOC) count as in stock.
- **OOS share of GMV:** True OOS (SOH 0 and VQ 0) GMV ÷ total GMV. With "Exclude Not procurable" ticked (the default), not-procurable SKUs (Master tab, exact SKU match) are left out of both.
- **PO raised:** open PO lines with quantity still to receive. Statuses: Pending Receipt, Partially Received, Pending Billing/Partially Received, Pending Supervisor Approval.
  - UAE locations: FC – UAE, HQ, Consignment – UAE, Andador – FC.
  - QCOM: the UAE locations plus QCom DS / JVC.
  - KSA: FC – KSA and Cross Border Transfer.
- **ETA:** the earliest delivery date on the open lines (the PO's Date of Delivery, or else the Expected Receipt Date). "Delivery date missed" means the ETA is before today.
- **ROP / Non-ROP:** UAE and QCOM use the NetSuite Reorder Point. KSA uses the ROP Master File.
- **Causes of True OOS:**

| Cause | Rule |
|---|---|
| Vendor OOS | No open PO, and the latest PO line is marked Item O/S |
| No PO raised | No open PO, and not flagged by the vendor |
| PO late | Open PO, delivery date passed |
| PO on the way | Open PO, ETA ahead or not set |
| TO on the way | KSA only: no PO, but an open cross-border TO |
