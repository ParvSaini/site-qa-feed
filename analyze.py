#!/usr/bin/env python3
"""
Milan network weekly analysis.

Reads weekly.json (from weekly_feed.py) and the tracked-keywords table
(claude/weekly/tracked-keywords.md), applies the Action Queue rules R1 to R7
(claude/network-action-queue-spec.md, section 4) and writes:

  <out>/analysis.json   every computed table
  <out>/sites.md        the per-site sections of the weekly report

Usage: python3 analyze.py --feed weekly.json --tracked tracked.md --out outdir
Standard library only.
"""
import argparse
import collections
import json
import pathlib
import re
from urllib.parse import urlparse

BRAND = re.compile(r"milan|chatterjee|milann", re.I)

# Rule thresholds (keep in step with the spec, section 4)
R1_MIN_IMPR, R1_POS = 50, (3.5, 20.5)
R2_MIN_IMPR, R2_MAX_POS = 200, 10.5
R3_MIN_IMPR, R3_SHARE = 30, 0.20
R4_MIN_IMPR_WEEK, R4_DROP = 10, 5.0
R5_MIN_CLICKS_PREV, R5_DROP_SHARE = 5, 0.5
R6_MIN_IMPR, R6_POS = 100, 30.0
R7_MIN_ENQ = 2
LIST_CAP = 15

EXPECTED_CTR = [(1.5, 0.28), (2.5, 0.15), (3.5, 0.10), (4.5, 0.07), (5.5, 0.05), (10.5, 0.03)]


def expected_ctr(pos):
    for limit, ctr in EXPECTED_CTR:
        if pos <= limit:
            return ctr
    return 0.01


def path_of(url):
    if not url:
        return ""
    if url.startswith("/"):
        p = url
    else:
        p = urlparse(url).path or "/"
    if not p.endswith("/"):
        p += "/"
    return p


def parse_tracked(md_text):
    rows = []
    for line in md_text.splitlines():
        line = line.strip()
        if not line.startswith("|") or line.startswith("|---") or "Keyword" in line and "Owner" in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 7 or not cells[0] or set(cells[0]) <= set("-: "):
            continue
        site, kw, owner, ref_pos, ref_src, target, target_date = cells[:7]
        try:
            ref = float(ref_pos) if ref_pos else None
        except ValueError:
            ref = None
        rows.append({
            "site": site, "keyword": kw.lower(), "owner": owner,
            "ref_position": ref, "ref_source": ref_src,
            "target": target, "target_date": target_date,
        })
    return rows


def totals(rows):
    clicks = sum(r["clicks"] for r in rows)
    impr = sum(r["impressions"] for r in rows)
    pos = (sum(r["position"] * r["impressions"] for r in rows) / impr) if impr else None
    return {
        "clicks": clicks,
        "impressions": impr,
        "ctr": round(clicks / impr, 4) if impr else None,
        "position": round(pos, 1) if pos is not None else None,
    }


def in_span(date, span):
    return span[0] <= date <= span[1]


def pct(a, b):
    if b in (None, 0) or a is None:
        return None
    return round((a - b) / b * 100, 1)


def fmt_pos(p):
    return "–" if p is None else f"{p:.1f}"


def fmt_pct(p):
    return "–" if p is None else f"{p:+.0f}%"


def site_analysis(site, sdata, windows, tracked, captivar):
    g = sdata.get("gsc", {})
    daily = g.get("daily", [])
    wk = totals([r for r in daily if in_span(r["date"], windows["week"])])
    pv = totals([r for r in daily if in_span(r["date"], windows["prev"])])
    d28 = totals([r for r in daily if in_span(r["date"], windows["d28"])])

    q_week = {r["query"]: r for r in g.get("query_week", [])}
    q_prev = {r["query"]: r for r in g.get("query_prev", [])}
    q_28 = {r["query"]: r for r in g.get("query_28", [])}
    p_week = {path_of(r["page"]): r for r in g.get("page_week", [])}
    p_prev = {path_of(r["page"]): r for r in g.get("page_prev", [])}
    p_28 = {path_of(r["page"]): r for r in g.get("page_28", [])}

    qp28 = collections.defaultdict(list)
    for r in g.get("query_page_28", []):
        qp28[r["query"]].append((path_of(r["page"]), r["impressions"], r["position"], r["clicks"]))
    for q in qp28:
        qp28[q].sort(key=lambda x: -x[1])

    def nonbrand(rows):
        return totals([r for r in rows if not BRAND.search(r["query"])])

    kpis = {
        "week": wk, "prev": pv, "d28": d28,
        "clicks_change_pct": pct(wk["clicks"], pv["clicks"]),
        "impr_change_pct": pct(wk["impressions"], pv["impressions"]),
        "nonbrand_week": nonbrand(g.get("query_week", [])),
        "nonbrand_prev": nonbrand(g.get("query_prev", [])),
    }

    # Captivar enquiries
    enq = {"week": None, "prev": None, "d28": None, "by_page_d28": {}}
    if isinstance(captivar, dict) and "error" not in captivar:
        for span in ("week", "prev", "d28"):
            rows = [r for r in captivar.get(span, []) if site in (r.get("site") or "")]
            enq[span] = sum(r["enquiries"] for r in rows)
            if span == "d28":
                agg = collections.Counter()
                for r in rows:
                    agg[path_of(r.get("landing_page") or "/")] += r["enquiries"]
                enq["by_page_d28"] = dict(agg.most_common())
    kpis["enquiries"] = enq

    # Tracked keywords
    tracked_out = []
    for t in [t for t in tracked if t["site"] == site]:
        kw = t["keyword"]
        w, p, m = q_week.get(kw), q_prev.get(kw), q_28.get(kw)
        top_pages = qp28.get(kw, [])
        top_page = top_pages[0][0] if top_pages else None
        owner = path_of(t["owner"]) if t["owner"].startswith("/") else None
        owner_share = None
        if owner and top_pages:
            total = sum(x[1] for x in top_pages) or 1
            owner_share = round(sum(x[1] for x in top_pages if x[0] == owner) / total, 2)
        wrong_page = bool(owner and top_page and top_page != owner)
        ref = t["ref_position"]
        cur = m["position"] if m else None
        tracked_out.append({
            **t,
            "pos_week": w["position"] if w else None, "impr_week": w["impressions"] if w else 0,
            "clicks_week": w["clicks"] if w else 0,
            "pos_prev": p["position"] if p else None,
            "pos_28": cur, "impr_28": m["impressions"] if m else 0, "clicks_28": m["clicks"] if m else 0,
            "top_page_28": top_page, "owner_share_28": owner_share, "wrong_page": wrong_page,
            "change_vs_ref": round(ref - cur, 1) if (ref is not None and cur is not None) else None,
        })

    # Movers (week vs prev)
    movers = []
    for q, w in q_week.items():
        p = q_prev.get(q)
        m = q_28.get(q)
        if not p or not m or m["impressions"] < 20 or w["impressions"] < 5 or p["impressions"] < 5:
            continue
        movers.append({"query": q, "pos_week": w["position"], "pos_prev": p["position"],
                       "delta": round(p["position"] - w["position"], 1), "impr_week": w["impressions"]})
    gains = sorted([x for x in movers if x["delta"] >= 3], key=lambda x: -x["delta"])[:10]
    losses = sorted([x for x in movers if x["delta"] <= -3], key=lambda x: x["delta"])[:10]

    cands = collections.defaultdict(list)

    # R1 near page 1
    for q, m in q_28.items():
        if BRAND.search(q):
            continue
        if R1_POS[0] <= m["position"] <= R1_POS[1] and m["impressions"] >= R1_MIN_IMPR:
            page = qp28[q][0][0] if qp28.get(q) else None
            cands["R1"].append({"query": q, "position": m["position"], "impressions": m["impressions"],
                                "clicks": m["clicks"], "page": page})
    cands["R1"].sort(key=lambda x: -x["impressions"])

    # R2 CTR gap
    for pg, m in p_28.items():
        if m["position"] <= R2_MAX_POS and m["impressions"] >= R2_MIN_IMPR:
            exp = expected_ctr(m["position"])
            if m["ctr"] < exp * 0.5:
                cands["R2"].append({"page": pg, "position": m["position"], "impressions": m["impressions"],
                                    "ctr": m["ctr"], "expected_ctr": exp})
    cands["R2"].sort(key=lambda x: -x["impressions"])

    # R3 split or wrong page
    for q, pages in qp28.items():
        total = sum(x[1] for x in pages)
        if total < R3_MIN_IMPR or BRAND.search(q):
            continue
        big = [x for x in pages if x[1] / total >= R3_SHARE]
        if len(big) >= 2:
            cands["R3"].append({"query": q, "impressions": total,
                                "pages": [{"page": x[0], "share": round(x[1] / total, 2), "position": x[2]} for x in big]})
    for t in tracked_out:
        if t["wrong_page"] and t["impr_28"] >= 10:
            cands["R3"].append({"query": t["keyword"], "impressions": t["impr_28"], "tracked": True,
                                "owner": t["owner"], "top_page": t["top_page_28"], "owner_share": t["owner_share_28"]})
    cands["R3"].sort(key=lambda x: (not x.get("tracked", False), -x["impressions"]))

    # R4 query drop: this week vs 28d
    for q, w in q_week.items():
        m = q_28.get(q)
        if not m or w["impressions"] < R4_MIN_IMPR_WEEK:
            continue
        if w["position"] - m["position"] >= R4_DROP:
            page = qp28[q][0][0] if qp28.get(q) else None
            cands["R4"].append({"query": q, "pos_week": w["position"], "pos_28": m["position"],
                                "impr_week": w["impressions"], "page": page})
    cands["R4"].sort(key=lambda x: -x["impr_week"])

    # R5 page losing clicks
    for pg, p in p_prev.items():
        if p["clicks"] >= R5_MIN_CLICKS_PREV:
            w = p_week.get(pg, {"clicks": 0, "position": None})
            if w["clicks"] <= p["clicks"] * (1 - R5_DROP_SHARE):
                cands["R5"].append({"page": pg, "clicks_prev": p["clicks"], "clicks_week": w["clicks"],
                                    "pos_prev": p["position"], "pos_week": w.get("position")})
    cands["R5"].sort(key=lambda x: -x["clicks_prev"])

    # R6 authority gap, grouped by page
    by_page = collections.defaultdict(lambda: {"impressions": 0, "queries": []})
    for q, m in q_28.items():
        if BRAND.search(q):
            continue
        if m["position"] > R6_POS and m["impressions"] >= R6_MIN_IMPR:
            page = qp28[q][0][0] if qp28.get(q) else "(unknown)"
            by_page[page]["impressions"] += m["impressions"]
            by_page[page]["queries"].append(f"{q} ({m['position']:.0f})")
    cands["R6"] = sorted(
        [{"page": k, "impressions": v["impressions"], "queries": v["queries"][:5]} for k, v in by_page.items()],
        key=lambda x: -x["impressions"])

    # R7 enquiry pages
    for pg, n in (enq.get("by_page_d28") or {}).items():
        if n >= R7_MIN_ENQ:
            m = p_28.get(pg)
            cands["R7"].append({"page": pg, "enquiries_28": n,
                                "clicks_28": m["clicks"] if m else None,
                                "position_28": m["position"] if m else None})

    for k in list(cands):
        cands[k] = cands[k][:LIST_CAP]

    return {
        "site": site, "errors": sdata.get("errors", []), "kpis": kpis,
        "tracked": tracked_out, "gains": gains, "losses": losses, "candidates": dict(cands),
    }


def render_site(a, windows):
    k = a["kpis"]
    L = [f"## {a['site']}", ""]
    if a["errors"]:
        L += ["**Data problems:** " + "; ".join(a["errors"]), ""]
    wk, pv = k["week"], k["prev"]
    nbw, nbp = k["nonbrand_week"], k["nonbrand_prev"]
    e = k["enquiries"]
    L += [
        f"Week {windows['week'][0]} to {windows['week'][1]} against {windows['prev'][0]} to {windows['prev'][1]}.",
        "",
        "| Measure | This week | Last week | Change |",
        "|---|---|---|---|",
        f"| Clicks | {wk['clicks']} | {pv['clicks']} | {fmt_pct(k['clicks_change_pct'])} |",
        f"| Impressions | {wk['impressions']} | {pv['impressions']} | {fmt_pct(k['impr_change_pct'])} |",
        f"| Average position | {fmt_pos(wk['position'])} | {fmt_pos(pv['position'])} | |",
        f"| Non-brand clicks (visible queries) | {nbw['clicks']} | {nbp['clicks']} | |",
        f"| Enquiries (Captivar) | {'–' if e['week'] is None else e['week']} | {'–' if e['prev'] is None else e['prev']} | |",
        "",
    ]
    if a["tracked"]:
        L += ["### Tracked keywords", "",
              "| Keyword | Reference | 28d position | This week | Last week | Impr. 28d | Top page 28d | Owner share | Target |",
              "|---|---|---|---|---|---|---|---|---|"]
        for t in a["tracked"]:
            flag = " ⚠ wrong page" if t["wrong_page"] else ""
            share = "–" if t["owner_share_28"] is None else f"{t['owner_share_28']:.0%}"
            L.append(
                f"| {t['keyword']} | {fmt_pos(t['ref_position'])} | {fmt_pos(t['pos_28'])} | {fmt_pos(t['pos_week'])} | "
                f"{fmt_pos(t['pos_prev'])} | {t['impr_28']} | {t['top_page_28'] or '–'}{flag} | {share} | {t['target']} |")
        L.append("")
    if a["gains"] or a["losses"]:
        L += ["### Movers (this week against last week, 3 places or more)", ""]
        if a["gains"]:
            L.append("Up: " + "; ".join(f"{x['query']} {x['pos_prev']:.1f}→{x['pos_week']:.1f}" for x in a["gains"]))
        if a["losses"]:
            L.append("Down: " + "; ".join(f"{x['query']} {x['pos_prev']:.1f}→{x['pos_week']:.1f}" for x in a["losses"]))
        L.append("")
    c = a["candidates"]
    L += ["### Candidate actions (triage into the Action Queue)", ""]
    if c.get("R4") or c.get("R5"):
        L += ["**R4 and R5: investigate first**", ""]
        for x in c.get("R4", []):
            L.append(f"- R4 \"{x['query']}\": {x['pos_28']:.1f} over 28d, {x['pos_week']:.1f} this week ({x['impr_week']} impr.), page {x['page'] or '–'}")
        for x in c.get("R5", []):
            L.append(f"- R5 {x['page']}: clicks {x['clicks_prev']} → {x['clicks_week']}")
        L.append("")
    if c.get("R1"):
        L += ["**R1 near page 1**", "", "| Query | Position 28d | Impr. | Clicks | Page |", "|---|---|---|---|---|"]
        L += [f"| {x['query']} | {x['position']:.1f} | {x['impressions']} | {x['clicks']} | {x['page'] or '–'} |" for x in c["R1"]]
        L.append("")
    if c.get("R2"):
        L += ["**R2 CTR gap (title and description only)**", "", "| Page | Position | Impr. | CTR | Expected |", "|---|---|---|---|---|"]
        L += [f"| {x['page']} | {x['position']:.1f} | {x['impressions']} | {x['ctr']:.1%} | {x['expected_ctr']:.0%} |" for x in c["R2"]]
        L.append("")
    if c.get("R3"):
        L += ["**R3 wrong page or split**", ""]
        for x in c["R3"]:
            if x.get("tracked"):
                share = "–" if x["owner_share"] is None else f"{x['owner_share']:.0%}"
                L.append(f"- Tracked \"{x['query']}\" ({x['impressions']} impr.): top page {x['top_page']}, owner {x['owner']} has {share}")
            else:
                L.append(f"- \"{x['query']}\" ({x['impressions']} impr.): " + ", ".join(
                    f"{p['page']} {p['share']:.0%} at {p['position']:.1f}" for p in x["pages"]))
        L.append("")
    if c.get("R6"):
        L += ["**R6 authority gap (links, not content)**", ""]
        L += [f"- {x['page']} ({x['impressions']} impr. beyond position 30): " + "; ".join(x["queries"]) for x in c["R6"]]
        L.append("")
    if c.get("R7"):
        L += ["**R7 enquiry pages (protect and link)**", ""]
        L += [f"- {x['page']}: {x['enquiries_28']} enquiries in 28d" for x in c["R7"]]
        L.append("")
    if not any(c.get(r) for r in ("R1", "R2", "R3", "R4", "R5", "R6", "R7")):
        L += ["No candidates this week.", ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--feed", required=True)
    ap.add_argument("--tracked", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    feed = json.loads(pathlib.Path(args.feed).read_text())
    tracked = parse_tracked(pathlib.Path(args.tracked).read_text())
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    windows = feed["windows"]
    captivar = feed.get("captivar", {})
    results = [site_analysis(s, d, windows, tracked, captivar) for s, d in feed["sites"].items()]

    analysis = {
        "generated_at": feed.get("generated_at"), "windows": windows,
        "captivar_error": captivar.get("error") if isinstance(captivar, dict) else "missing",
        "tracked_count": len(tracked), "sites": results,
    }
    (out / "analysis.json").write_text(json.dumps(analysis, indent=1))
    (out / "sites.md").write_text("\n\n".join(render_site(a, windows) for a in results) + "\n")
    print(f"sites: {len(results)}, tracked keywords: {len(tracked)}, "
          f"captivar: {'ok' if not analysis['captivar_error'] else analysis['captivar_error']}")


if __name__ == "__main__":
    main()
