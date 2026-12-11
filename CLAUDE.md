# OOS status and Analysis: context for Claude Code

Out-of-stock (OOS) and PO tracker for Mumzworld: **KSA, UAE and QCOM (MumzNow)**. Users are commercial, procurement, planning and leadership. All money is USD.

## How it works today

```
Google Sheets (DailyInput, Daily OOS Report workbook) ─┐
NetSuite (SuiteQL via a Claude connector)               ├─> pipeline/build_v2.py ─> public/data/skus.json + history.json ─> public/index.html (static, nginx, Coolify)
pipeline/ksa_rop.json (ROP Master File, KSA)           ─┘
```

- **Daily refresh:** a Claude scheduled task runs at 12:30 Asia/Dubai. It follows `pipeline/REFRESH.md`, runs `pipeline/build_v2.py`, and commits `public/data/*.json` to `main` as "Daily refresh". Coolify redeploys on push.
  - **Always `git pull` before you push.** `public/data/` changes every day.
  - **Don't hand-edit `public/data/`.** It's generated.
- **Front end:** `public/index.html` holds the page markup and scripts. `public/dash.js` is a tiny runtime with `dash.calc`, `dash.draw`, `dash.data`, `dash.params`, `dash.setParams` and `dash.onData`; filters live in the URL hash. d3 v7 is vendored in `public/vendor/`.
- **Deploy:** `Dockerfile` (nginx:alpine), port 80, health check at `/healthz`. Setting the `BASIC_AUTH_USER` / `BASIC_AUTH_PASSWORD` env vars turns on a password prompt.
- **Run locally:** `cd public && python3 -m http.server 8080` → http://localhost:8080. Opening the file directly won't work, because the browser blocks `fetch` of the JSON from `file://`.

## Data contract: `public/data/skus.json` → `{ rows: [...] }`

There's one row per SKU × market for SKUs in the top 300 or top 80% of GMV (L7D or L60D). Smaller SKUs are grouped into rows with `grp: 1` and `n` = SKU count, keyed by market / segment / ROP / brand / category / stock status / not-procurable / PO status / vendor OOS. That keeps totals exact without a 20 MB file. Fields are left out when empty.

| Field | Meaning |
|---|---|
| `m` | Market: `UAE` / `KSA` / `QCOM` |
| `sku`, `p`, `b`, `cat` | SKU, product name, brand, top category |
| `seg` | Brand Segment: `Retail` / `PL` / `Distribution` (NetSuite custitem_sourcing_channel 3/2/1) |
| `rop` | `STOCK` = ROP, `B2B` = Non-ROP. NetSuite custitem_reorder_point for UAE/QCOM; the ROP Master File for KSA |
| `soh`, `vq` | Stock on hand, vendor quantity |
| `r7`, `r60` | 7-day and 60-day revenue (GMV, USD) |
| `k7`, `k60` | GMV rank within the market |
| `s7`, `s60` | 1 if in the top 80% of GMV |
| `cv7`, `cv60` | Cover days (SOH ÷ average daily units); 999 = no sales |
| `g7`, `g60` | 1 if going to OOS (in stock, cover < 7 days for UAE/QCOM, < 14 days for KSA) |
| `sq` | Suggested order qty (target cover by GMV tier: UAE 45/30/20 days, KSA 60/45/30) |
| `st` | `In stock` / `On VQ` (SOH 0, VQ > 0) / `True OOS` (SOH 0, VQ 0). Virtual bundles always count as in stock |
| `np` | Not-procurable reason. Only set when the SKU is out of stock |
| `npx` | 1 if the SKU is on the not-procurable list at all (Master tab, exact SKU match) |
| `ps` | PO status: `No PO` / `Delivery date missed` / `PO raised - no ETA` / `PO raised - ETA upcoming` / `TO only - in transit` / `TO only - not shipped` (the last two are KSA) |
| `pq`, `eta`, `etp`, `dte` | Open PO qty, earliest ETA, the PO that ETA comes from, days to ETA (negative = late) |
| `lp`, `pst` | Latest open PO, open PO statuses |
| `toq`, `toit`, `ton`, `tod` | KSA cross-border TO: qty remaining, qty in transit, latest TO number, latest TO date |
| `vo` | Vendor OOS (`Yes` / `No`), only for OOS SKUs with no open PO |
| `lpd`, `lpn`, `lpl`, `lpo`, `lpt` | Last PO: date, number, location (when not the main one), outcome, type. Top 300 / top 80% no-PO SKUs only |

`history.json` → `{ rows: [{ date, cells }] }`. Each `cells` key is `market|period|universe|segment|rop`, where:
- `period` is `7` or `60`
- `universe` is `t100` / `t300` / `t80` / `all`
- `rop` is `rop` or `non`

Each value is a list in this order: `[gmv, oos_gmv, oos_np_gmv, oos_skus, oos_np_skus, oos_with_po, oos_np_with_po, true_oos_gmv, true_oos_np_gmv, np_gmv, cause_vendor_oos, cause_no_po_raised, cause_po_late, cause_po_on_the_way, cause_to_on_the_way, cause_not_checked]`. The six cause values are procurable True OOS GMV.

## Business rules (agreed with the user; keep them)

- **Same rules as the Daily Stock Cover report (Apps Script "Fluffy"):**
  - drop the School / Party / Unknown categories;
  - virtual bundles (sku contains BNDL, CBNDL, CNBDL, CONFIG, FLASH, FOC) count as in stock;
  - not-procurable comes from the Master tab;
  - MumzNow (QCOM) = UAE SKUs with "Yes" on the Qcom tab.
- **Markets:** UAE **excludes** QCOM; the two are always separate (the user doesn't want a "UAE incl. QCOM" view).
- **Headline "OOS share of GMV"** = True OOS GMV ÷ total GMV. With "Exclude Not procurable" on (the default), not-procurable SKUs are left out of **both** numerator and denominator. This matches the Brand_Cat_OOS script.
- **OOS causes** (True OOS only), shown as **percentage points** of GMV that add up to the headline (not % of 100):
  - **Vendor OOS:** no open PO, and the latest PO line has Item O/S (`custcolas_soitemos = 'T'`).
  - **No PO raised:** no open PO, not flagged by the vendor.
  - **PO late:** open PO, ETA in the past.
  - **PO on the way:** open PO, ETA ahead or no ETA.
  - **TO on the way:** KSA, no PO but an open cross-border TO.
- **PO raised:** open PO lines with qty still to receive.
  - Statuses: Pending Receipt, Partially Received, Pending Billing/Partially Received, **Pending Supervisor Approval**.
  - UAE locations: FC – UAE, HQ, Consignment – UAE, Andador – FC.
  - QCOM: the UAE locations plus QCom DS / JVC / Consignment JVC.
  - KSA: FC – KSA and Cross Border Transfer. POCB_ / POHQ_KSA POs are KSA and must never count for UAE.
- **ETA:** the PO's Date of Delivery (`custbody_date_collection`), else the line's Expected Receipt Date. Show the PO number the ETA comes from.
- **KSA TOs:** cross-border TOs from Andador into FC – KSA (`TOCB_AND%`, the same as NetSuite saved search 10022232). In transit = shipped − received.
- **Top-of-page cards (keep to 6):** OOS share of GMV, SKUs out of stock, Vendor OOS (SKU count), No PO raised (SKU count), Delivery date missed, Going to OOS.

## Gotchas learned the hard way

- **Paging needs a unique sort.** SuiteQL paging must `ORDER BY` a unique key, e.g. `t.id, tl.id`. `tl.id` alone repeats across transactions: it skipped and duplicated about 1,500 open PO lines once.
- **SuiteQL limits:** `pageSize` is capped at 1000, `LISTAGG` isn't supported, and a correlated MAX() subquery over ~1,000 SKUs times out (batches of about 340 are fine).
- **DailyInput columns:** read them by header name, never by position. Columns were added on 11 Dec.
- **Intercompany TOs:** these have `recordtype = 'intercompanytransferorder'`, with ITEM / SHIPPING / RECEIVING lines. Received qty is on the RECEIVING line and shipped qty is on the SHIPPING line.
- **Never write to the source Google Sheets.** NetSuite access is read-only.

## Where this is going (roadmap discussed with the user)

1. **Replace the NetSuite connector queries with dumps of named saved searches** (open PO lines, item attributes, KSA CB TOs, vendor Item O/S, PO history). Each daily dump is stored dated and unchanged (for example `data/raw/YYYY-MM-DD/<search_id>.csv`), so every number traces back to a saved search ID and a date.
2. **Per-SKU history:** a daily OOS snapshot per SKU (status, SOH, VQ, PO status, cause) to show OOS days and a timeline per SKU, plus PO history per SKU (the user will provide it).
3. **A portal for commercial, procurement, planning and leadership:** an overview, market and cause views, SKU detail pages (OOS timeline, PO history, open POs, ETA), brand/vendor pages (vendor OOS rate, fill, lateness), procurement and planning worklists, and SSO. This likely needs a small backend (e.g. Postgres + API on Coolify) once history makes the data too big for static JSON.
