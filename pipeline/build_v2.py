"""OOS & PO tracker v2 builder: KSA / UAE / QCOM, L7D + L60D, all SKUs with sales.

Usage:
  python3 -I build_v2.py --di di_1.json [...] --qcom qcom.json --master master_1.json [...]
      --attrs item_attrs.json --open open_po.json [--lines last_po.json]
      [--history history.json] --today 2026-12-10 --out outdir

Inputs (all JSON):
  DailyInput values (get_values results, header row included); the columns in DI_COLS are found by
      header name, so extra columns (90 / 120-day revenue and qty) and column moves are fine
  Qcom tab values (SKU, qcom) and Master tab values (Country, SKU, Not procurable reason, OOS Bucket)
      from the "Daily OOS Report" workbook
  attrs: NetSuite answers {"data": [{s, r, c}]} for sold items that are STOCK, PL or Distribution
      (r = Reorder Point id 1 B2B / 2 STOCK, c = Brand Segment id 1 Distribution / 2 PL / 3 3rd Party);
      every other SKU counts as B2B / Retail. A file named item_attrs.json ({SKU: [rop, segment]}) also works.
  open_po: {"data": [{s, po, d, st, ty, loc, q, eta}]}  open PO lines (NetSuite)
  last_po: {"data": [{s, po, d, st, ty, loc, q, qr, os}]}  PO history for no-PO OOS SKUs (optional)
Writes skus.json (rows + meta), history.json, and nopo_ksa.txt / nopo_uae_1..3.txt (SQL lists of no-PO OOS SKUs to look up).

Rules copied from the Daily Stock Cover report: categories School / Party / Unknown dropped,
virtual bundles (BNDL, CBNDL, CNBDL, CONFIG, FLASH, FOC) count as in stock, Not procurable from the
Master tab, Going to OOS = SOH > 0 and cover < 7 days (UAE, QCOM) / 14 days (KSA).
"""
import argparse, json, os
from datetime import date

EXC_CATS = {"school", "party", "unknown"}
BUNDLE_KEYS = ["CBNDL", "BNDL", "CNBDL", "CONFIG", "FLASH", "FOC"]
SAFETY = {"UAE": 7, "QCOM": 7, "KSA": 14}
UAE_LOCS = {"Mumzworld FC - UAE", "Mumzworld - HQ", "Mumzworld - Consignment - UAE", "Andador - FC"}
QCOM_LOCS = UAE_LOCS | {"Mumzworld - QCom - DS", "Mumzworld - QCom - JVC", "Mumzworld - QCom - Consignment - JVC"}
KSA_LOCS = {"Mumzworld FC - KSA", "Mumzworld Cross Border Transfer"}
LOCS = {"UAE": UAE_LOCS, "QCOM": QCOM_LOCS, "KSA": KSA_LOCS}
UNIVERSES = ("t100", "t300", "t80", "all")
SEGS = ("Retail", "PL", "Distribution")
# DailyInput columns used, in this order (read by header name)
DI_COLS = ["sku", "product_name", "brand_name", "top_category_name", "country", "soh", "vq",
           "seven_day_revenue", "sixty_day_revenue", "seven_day_qty", "sixty_day_qty"]


def num(x):
    try:
        return float(str(x).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def key(s):
    return str(s or "").strip().upper()


def values(paths):
    out = []
    for p in paths:
        with open(p) as f:
            j = json.load(f)
        out += j.get("values", []) if isinstance(j, dict) else j
    return out


def ns(path):
    if not path or not os.path.exists(path):
        return None
    with open(path) as f:
        j = json.load(f)
    if isinstance(j, list) and j and isinstance(j[0], dict) and "text" in j[0]:
        j = json.loads(j[0]["text"])
    return j.get("data", []) if isinstance(j, dict) else j


def target_days(market, frac):
    if market == "KSA":
        return 60 if frac <= 0.2 else (45 if frac <= 0.5 else 30)
    return 45 if frac <= 0.2 else (30 if frac <= 0.5 else 20)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--di", nargs="+", required=True)
    ap.add_argument("--qcom", required=True)
    ap.add_argument("--master", nargs="+", required=True)
    ap.add_argument("--attrs", nargs="+", required=True)
    ap.add_argument("--open", nargs="+", required=True)
    ap.add_argument("--lines")
    ap.add_argument("--to", nargs="*", default=[])
    ap.add_argument("--ksa-rop")
    ap.add_argument("--vos", nargs="*", default=[])
    ap.add_argument("--history")
    ap.add_argument("--today", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    today = date.fromisoformat(a.today)

    qcom = {key(r[0]) for r in values([a.qcom])[1:] if r and len(r) > 1 and str(r[1]).strip().lower() == "yes"}
    npl = {}
    mv = values(a.master)
    for r in mv[1:]:
        r = list(r) + [""] * (4 - len(r))
        sku = key(r[1])
        if not sku or str(r[3]).strip().lower() == "procurable":
            continue
        c = key(r[0]) or "ALL"
        npl[c + "||" + sku] = str(r[2]).strip() or "Other"
    # item_attrs: either {SKU: [stock_or_b2b, segment]} or one or more NetSuite answers ({"data": [{s, r, c}]})
    # listing only the exceptions (STOCK items, PL, Distribution); every other SKU counts as B2B / Retail
    attrs = {}
    for p in a.attrs:
        j = ns(p) if not p.endswith("item_attrs.json") else None
        if j is None:
            with open(p) as f:
                attrs.update(json.load(f))
            continue
        R, C = {1: "B2B", 2: "STOCK"}, {1: "Distribution", 2: "PL", 3: "Retail"}
        for r in j:
            attrs[key(r["s"])] = [R.get(r.get("r")), C.get(r.get("c"))]

    # KSA ROP list (ROP Master File, rows with Country = KSA: KSA ROP and CB ROP) overrides NetSuite for KSA
    ksa_rop = None
    if a.ksa_rop:
        with open(a.ksa_rop) as f:
            ksa_rop = {key(x) for x in json.load(f)}

    # --- DailyInput rows -> markets ---
    rows, dropped = [], 0
    # DailyInput columns are found by header name, so added or moved columns don't matter
    di = values(a.di)
    hdr = next((r for r in di if r and str(r[0]).strip().lower() == "sku"), None)
    if hdr is None:
        raise SystemExit("DailyInput header row (starting with 'sku') not found")
    hdr = [str(h).strip().lower() for h in hdr]
    missing = [c for c in DI_COLS if c not in hdr]
    if missing:
        raise SystemExit("DailyInput is missing columns: " + ", ".join(missing))
    pos = [hdr.index(c) for c in DI_COLS]
    for raw in di:
        if not raw or str(raw[0]).strip().lower() == "sku":
            continue
        raw = list(raw) + [""] * (max(pos) + 1 - len(raw))
        r = [raw[i] for i in pos]
        ctry = str(r[4]).strip().upper()
        if ctry not in ("UAE", "KSA"):
            continue
        cat = str(r[3]).strip()
        if (cat.lower() or "unknown") in EXC_CATS:
            dropped += 1
            continue
        r7, r60 = num(r[7]), num(r[8])
        if r7 <= 0 and r60 <= 0:
            continue
        sku = str(r[0]).strip()
        k = key(sku)
        market = "QCOM" if (ctry == "UAE" and k in qcom) else ctry
        soh, vq = num(r[5]), num(r[6])
        vb = any(x in k for x in BUNDLE_KEYS)
        st = "In stock" if (vb or soh > 0) else ("On VQ" if vq > 0 else "True OOS")
        npc = "UAE" if market in ("UAE", "QCOM") else "KSA"
        np_reason = npl.get(npc + "||" + k) or npl.get("ALL||" + k)  # exact SKU, as the daily report
        at = list(attrs.get(k) or [None, None])  # the SKU's own item record (QCOM items have their own)
        if market == "KSA" and ksa_rop is not None:
            at[0] = "STOCK" if k in ksa_rop else "B2B"
        rows.append({
            "m": market, "sku": sku, "p": str(r[1]).strip(), "b": str(r[2]).strip() or "(blank)",
            "cat": cat, "seg": at[1] or "Retail", "rop": at[0] or "B2B", "attr": bool(at[0]),
            "soh": soh, "vq": vq, "r7": round(r7, 2), "r60": round(r60, 2),
            "q7": num(r[9]), "q60": num(r[10]), "st": st, "vb": vb,
            "np": np_reason if st != "In stock" else None, "npx": 1 if np_reason else None,
        })

    # --- ranks / cumulative share / going-to-OOS per market and period ---
    for mk in ("UAE", "QCOM", "KSA"):
        mr = [r for r in rows if r["m"] == mk]
        for per, rk in ((7, "r7"), (60, "r60")):
            tot = sum(r[rk] for r in mr) or 1.0
            cum = 0.0
            for i, r in enumerate(sorted(mr, key=lambda x: -x[rk]), 1):
                cum += r[rk]
                frac = cum / tot
                r["k" + str(per)] = i if r[rk] > 0 else None
                r["s" + str(per)] = 1 if (r[rk] > 0 and frac <= 0.8 + 1e-9) else 0
                if per == 60:
                    r["frac60"] = frac
        for r in mr:
            for per in (7, 60):
                q = r["q" + str(per)]
                ros = q / per if q > 0 else 0
                cover = (r["soh"] / ros) if ros > 0 else (999 if r["soh"] > 0 else 0)
                r["cv" + str(per)] = round(min(cover, 999), 1)
                r["g" + str(per)] = 1 if (not r["vb"] and r["soh"] > 0 and cover < SAFETY[mk]) else 0
            used = max(r["q7"] / 7, r["q60"] / 60)
            td = target_days(mk, r.get("frac60", 1))
            r["sq"] = int(max(0, -(-(td * used - r["soh"]) // 1))) if used > 0 else 0

    # --- open POs ---
    po = {}
    for l in [x for p in a.open for x in (ns(p) or [])]:
        q = num(l.get("q"))
        if q <= 0:
            continue
        k = key(l["s"])
        po.setdefault(k, []).append(l)

    for r in rows:
        lines = [l for l in po.get(key(r["sku"]), []) if l.get("loc") in LOCS[r["m"]]]
        if not lines:
            r.update({"ps": "No PO", "pq": 0, "eta": None, "etp": None, "lp": None, "pst": None})
            continue
        eta, etp = None, None
        for l in lines:
            d = l.get("eta")
            if d and (eta is None or d < eta):
                eta, etp = d, l["po"]
        if eta is None:
            ps = "PO raised - no ETA"
        elif date.fromisoformat(eta) < today:
            ps = "Delivery date missed"
        else:
            ps = "PO raised - ETA upcoming"
        latest = max(lines, key=lambda l: (l.get("d") or "", l["po"]))
        sts = sorted({str(l.get("st") or "").replace("Purchase Order : ", "") for l in lines})
        r.update({"ps": ps, "pq": sum(num(l["q"]) for l in lines), "eta": eta, "etp": etp,
                  "lp": latest["po"], "pst": ", ".join(s for s in sts if s)})
        r["dte"] = (date.fromisoformat(eta) - today).days if eta else None

    # --- KSA: open cross-border transfer orders into FC - KSA (saved search 10022232) ---
    tos = {}
    for l in [x for p in a.to for x in (ns(p) or [])]:
        rem = num(l.get("q")) - num(l.get("qr"))
        if rem <= 0:
            continue
        e = tos.setdefault(key(l["s"]), {"q": 0.0, "it": 0.0, "n": set(), "last": ("", "")})
        e["q"] += rem
        e["it"] += max(0.0, num(l.get("qs")) - num(l.get("qr")))
        e["n"].add(l["tn"])
        e["last"] = max(e["last"], (l.get("d") or "", l["tn"]))
    for r in rows:
        t = tos.get(key(r["sku"])) if r["m"] == "KSA" else None
        if not t:
            continue
        r.update({"toq": t["q"], "toit": t["it"], "ton": t["last"][1], "tod": t["last"][0]})
        if r["ps"] == "No PO":
            r["ps"] = "TO only - in transit" if t["it"] > 0 else "TO only - not shipped"

    # --- last PO + vendor OOS for OOS SKUs with no open PO ---
    hist_lines = ns(a.lines)
    by = {}
    for l in hist_lines or []:
        by.setdefault(key(l["s"]), []).append(l)
    TYPES = {"stock": "Stock", "b2b": "B2B", "dropship": "Dropship", "specialorder": "Special order",
             "consignment": "Consignment"}
    for r in rows:
        r.update({"vo": None, "lpd": None, "lpn": None, "lpl": None, "lpo": None, "lpt": None})
        if hist_lines is None or not (r["st"] != "In stock" and r["ps"] == "No PO"):
            continue
        ls = [l for l in by.get(key(r["sku"]), []) if l.get("loc") in LOCS[r["m"]]]
        if not ls:
            r["lpo"] = "No PO in 2 yrs"
            continue
        last = max(ls, key=lambda l: (l.get("d") or "", l["po"]))
        q, rec, stx = num(last.get("q")), num(last.get("qr")), str(last.get("st") or "")
        if last.get("os") == "T":
            out = "Vendor OOS on PO"
        elif q > 0 and rec >= q:
            out = "Received"
        elif "Closed" in stx:
            out = "Closed unreceived"
        else:
            out = stx.replace("Purchase Order : ", "") or "Open"
        home = {"UAE": "Mumzworld FC - UAE", "QCOM": "Mumzworld - QCom - DS", "KSA": "Mumzworld FC - KSA"}[r["m"]]
        r.update({"vo": "Yes" if last.get("os") == "T" else "No", "lpd": last.get("d"), "lpn": last["po"],
                  "lpl": None if last.get("loc") == home else last.get("loc"), "lpo": out,
                  "lpt": TYPES.get(str(last.get("ty") or "").lower(), last.get("ty") or None)})

    # --- vendor OOS for the other no-PO OOS SKUs: latest PO line in the last 6 months marked Item O/S ---
    if a.vos:
        vos = {(key(l["s"]), l.get("lg")) for p in a.vos for l in (ns(p) or [])}
        LG = {"UAE": ("UAE",), "QCOM": ("QC", "UAE"), "KSA": ("KSA",)}
        for r in rows:
            if r["st"] != "In stock" and r["ps"] == "No PO" and r["vo"] is None:
                k = key(r["sku"])
                r["vo"] = "Yes" if any((k, g) in vos for g in LG[r["m"]]) else "No"

    def cause(r):
        ps = r["ps"]
        if ps == "No PO":
            return 10 if r.get("vo") == "Yes" else (11 if r.get("vo") == "No" else 15)
        if ps == "Delivery date missed":
            return 12
        if ps.startswith("TO only"):
            return 14
        return 13

    # --- trim fields for the page ---
    keep = ["m", "sku", "p", "b", "cat", "seg", "rop", "soh", "vq", "r7", "r60", "st", "np",
            "k7", "k60", "s7", "s60", "cv7", "cv60", "g7", "g60", "sq", "ps", "pq", "eta", "etp", "dte",
            "lp", "pst", "vo", "lpd", "lpn", "lpl", "lpo", "lpt", "npx", "toq", "toit", "ton", "tod"]
    out_rows, groups = [], {}
    for r in rows:
        indiv = (r.get("s60") or r.get("s7") or (r.get("k60") or 9e9) <= 300 or (r.get("k7") or 9e9) <= 300)
        if not indiv:
            # long tail: grouped so totals stay exact without shipping every SKU to the page
            oos = r["st"] != "In stock"
            gk = (r["m"], r["seg"], r["rop"], r["b"], r["cat"], r["st"] if oos else "In stock",
                  bool(r["npx"]), r["ps"] if oos else "", r.get("vo") or "")
            g = groups.setdefault(gk, {"r7": 0.0, "r60": 0.0, "n": 0})
            g["r7"] += r["r7"]; g["r60"] += r["r60"]; g["n"] += 1
            continue
        o = {}
        for k in keep:
            v = r.get(k)
            if v is None or v is False:
                continue
            if isinstance(v, float) and v.is_integer():
                v = int(v)
            o[k] = v
        out_rows.append(o)
    for (m, seg, rop, b, cat, st, np_, ps, vo), g in groups.items():
        o = {"m": m, "grp": 1, "n": g["n"], "seg": seg, "rop": rop, "b": b, "cat": cat, "st": st,
             "r7": round(g["r7"], 2), "r60": round(g["r60"], 2), "ps": ps or "No PO"}
        if st == "In stock":
            o.pop("ps")
        if np_:
            o["npx"] = 1
            if st != "In stock":
                o["np"] = "Not procurable"
        if vo:
            o["vo"] = vo
        out_rows.append(o)

    # --- history: per market x period x universe x segment x ROP ---
    def in_univ(r, per, u):
        k = r.get("k" + str(per))
        if u == "all":
            return (r["r" + str(per)] > 0)
        if u == "t80":
            return r.get("s" + str(per)) == 1
        return k is not None and k <= (100 if u == "t100" else 300)

    cells = {}
    for r in rows:
        for per in (7, 60):
            for u in UNIVERSES:
                if not in_univ(r, per, u):
                    continue
                ck = "|".join([r["m"], str(per), u, r["seg"], "rop" if r["rop"] == "STOCK" else "non"])
                c = cells.setdefault(ck, [0.0, 0.0, 0.0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
                g = r["r" + str(per)]
                c[0] += g
                if r["npx"]:
                    c[9] += g
                if r["st"] != "In stock":
                    c[1] += g
                    c[3] += 1
                    wp = r["ps"] != "No PO"
                    c[5] += 1 if wp else 0
                    if r["np"]:
                        c[2] += g
                        c[4] += 1
                        c[6] += 1 if wp else 0
                    if r["st"] == "True OOS":
                        c[7] += g
                        if r["np"]:
                            c[8] += g
                        else:
                            c[cause(r)] += g
    cells = {k: [round(v[0]), round(v[1]), round(v[2]), v[3], v[4], v[5], v[6], round(v[7]), round(v[8]), round(v[9])] + [round(x) for x in v[10:16]] for k, v in cells.items()}
    hrow = {"date": today.isoformat(), "cells": cells}
    hist = []
    if a.history and os.path.exists(a.history):
        with open(a.history) as f:
            h = json.load(f)
        hist = [x for x in (h["rows"] if isinstance(h, dict) else h) if x.get("cells")]
    hist = [x for x in hist if x["date"] != hrow["date"]] + [hrow]
    hist.sort(key=lambda x: x["date"])

    meta = [{"label": "Run date", "value": today.isoformat()},
            {"label": "Cell layout", "value": "market|period|universe|segment|rop -> [gmv, oos_gmv, oos_np_gmv, oos_skus, oos_np_skus, oos_with_po, oos_np_with_po, true_oos_gmv, true_oos_np_gmv, np_gmv, then procurable True OOS GMV by cause: vendor_oos, no_po_raised, po_late, po_on_the_way, to_on_the_way, not_checked]"}]
    with open(os.path.join(a.out, "skus.json"), "w") as f:
        json.dump({"rows": out_rows, "meta": meta}, f, separators=(",", ":"))
    with open(os.path.join(a.out, "history.json"), "w") as f:
        json.dump({"rows": hist, "meta": meta}, f, separators=(",", ":"))
    # no-PO OOS SKUs (top 300 / top 80% of either period, procurable) whose last PO is looked up:
    # nopo_ksa.txt for the KSA query, nopo_uae_1..3.txt (UAE + QCOM, at most 340 each) for the UAE/QCOM query
    want = lambda r: (r["st"] != "In stock" and r["ps"] == "No PO" and not r["np"] and
                      (r.get("s60") or r.get("s7") or (r.get("k60") or 9e9) <= 300 or (r.get("k7") or 9e9) <= 300))
    q = lambda l: ",".join("'" + s.replace("'", "''") + "'" for s in l)
    ksa = sorted({r["sku"] for r in rows if r["m"] == "KSA" and want(r)})
    uae = sorted({r["sku"] for r in rows if r["m"] != "KSA" and want(r)})
    nopo = ksa + uae
    with open(os.path.join(a.out, "nopo_ksa.txt"), "w") as f:
        f.write(q(ksa))
    for i in range(3):
        part = uae[i * 340:(i + 1) * 340] if i < 2 else uae[680:]
        with open(os.path.join(a.out, "nopo_uae_%d.txt" % (i + 1)), "w") as f:
            f.write(q(part))
    from collections import Counter
    print("rows", len(out_rows), "groups", len(groups), dict(Counter(r["m"] for r in rows)), "dropped_cat", dropped,
          "no_attr", sum(1 for r in rows if not r["attr"]), "nopo_lookup", len(nopo),
          "np_oos", sum(1 for r in rows if r["np"]))


if __name__ == "__main__":
    main()
