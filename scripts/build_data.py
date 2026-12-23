#!/usr/bin/env python3
"""Build data.json for the RoboDad live delivery dashboard.

Live mode (used by the scheduled GitHub Action):
    JIRA_SITE=https://saikatganguly.atlassian.net JIRA_EMAIL=... JIRA_API_TOKEN=... \
    GITHUB_TOKEN=... python scripts/build_data.py --out data.json

Offline mode (seed or test from saved snapshots):
    python scripts/build_data.py --raw-jira raw/jira.json --raw-github raw/github.json --out data.json

Only the standard library is used, so the Action needs no installs.
"""
import argparse
import base64
import html
import json
import os
import random
import re
import statistics
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


# --------------------------------------------------------------------------- helpers

def parse_dt(s):
    """Parse Jira / GitHub / git timestamps into aware UTC datetimes."""
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    m = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(:\d{2})?(\.\d+)?([+-]\d{2}:?\d{2})?$", s)
    if not m:
        return datetime.fromisoformat(s[:10]).replace(tzinfo=timezone.utc)
    day, hm, sec, _frac, tz = m.groups()
    tz = tz or "+00:00"
    if ":" not in tz:
        tz = tz[:3] + ":" + tz[3:]
    return datetime.fromisoformat(f"{day}T{hm}{sec or ':00'}{tz}").astimezone(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def week_start(d):
    d = d.date() if isinstance(d, datetime) else d
    return d - timedelta(days=d.weekday())


def http_json(url, headers=None, data=None):
    req = urllib.request.Request(url, headers=headers or {}, data=data)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def http_text(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8")


# --------------------------------------------------------------------------- Jira

def fetch_jira(site, email, token, project, board, points_field, sprint_field):
    """Return {"sprints": [...], "issues": [...]} in the normalised shape."""
    site = site.rstrip("/")
    auth = base64.b64encode(f"{email}:{token}".encode()).decode()
    hdr = {"Authorization": f"Basic {auth}", "Accept": "application/json"}

    sprints, start = [], 0
    while True:
        page = http_json(f"{site}/rest/agile/1.0/board/{board}/sprint?startAt={start}&maxResults=50", hdr)
        sprints += page.get("values", [])
        if page.get("isLast", True) or not page.get("values"):
            break
        start += len(page["values"])

    fields = ["summary", "status", "issuetype", "parent", "labels", "created", "resolutiondate", points_field, sprint_field]
    issues, token_ = [], None
    while True:
        q = {"jql": f"project = {project} ORDER BY key ASC", "fields": ",".join(fields), "maxResults": "100"}
        if token_:
            q["nextPageToken"] = token_
        page = http_json(f"{site}/rest/api/3/search/jql?" + urllib.parse.urlencode(q), hdr)
        issues += page.get("issues", [])
        token_ = page.get("nextPageToken")
        if page.get("isLast", True) or not token_:
            break

    return normalise_jira(sprints, issues, points_field, sprint_field, site, project, board)


def normalise_jira(sprints, issues, points_field, sprint_field, site, project, board):
    out_s = [{
        "id": s["id"], "name": s.get("name", ""), "state": s.get("state", ""), "goal": s.get("goal", ""),
        "start": s.get("startDate"), "end": s.get("endDate"), "complete": s.get("completeDate"),
    } for s in sprints]
    known = {s["id"] for s in out_s}
    out_i = []
    for it in issues:
        f = it.get("fields", {})
        cf = f.get("customFields", {})  # MCP export shape
        pts = f.get(points_field)
        spr = f.get(sprint_field)
        if pts is None and cf:
            pts = (cf.get("Story point estimate") or cf.get("Story Points") or {}).get("value")
        if spr is None and cf:
            spr = (cf.get("Sprint") or {}).get("value")
        spr = spr or []
        for s in spr:  # sprints that only appear on issues (other boards) are still useful
            if s.get("id") not in known:
                known.add(s.get("id"))
                out_s.append({"id": s["id"], "name": s.get("name", ""), "state": s.get("state", ""),
                              "goal": s.get("goal", ""), "start": s.get("startDate"), "end": s.get("endDate"),
                              "complete": s.get("completeDate")})
        it_type = f.get("issuetype", {})
        parent = f.get("parent") or {}
        out_i.append({
            "key": it["key"],
            "summary": f.get("summary", ""),
            "type": it_type.get("name", ""),
            "subtask": it_type.get("subtask", it_type.get("hierarchyLevel") == -1),
            "epic": it_type.get("name") == "Epic" or it_type.get("hierarchyLevel") == 1,
            "parent": parent.get("key"),
            "labels": f.get("labels", []),
            "status": (f.get("status") or {}).get("name", ""),
            "cat": ((f.get("status") or {}).get("statusCategory") or {}).get("key", ""),
            "points": pts,
            "sprints": [s.get("id") for s in spr],
            "created": f.get("created"),
            "resolved": f.get("resolutiondate"),
        })
    return {"site": site, "project": project, "board": board, "sprints": out_s, "issues": out_i}


# --------------------------------------------------------------------------- GitHub

def fetch_github(owner, repo, branch, token):
    hdr = {"Accept": "application/vnd.github+json", "User-Agent": "robodad-dashboard"}
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    api = f"https://api.github.com/repos/{owner}/{repo}"
    commits, page = [], 1
    while page <= 30:
        batch = http_json(f"{api}/commits?sha={branch}&per_page=100&page={page}", hdr)
        if not batch:
            break
        commits += [{"date": c["commit"]["author"]["date"], "msg": c["commit"]["message"]} for c in batch]
        page += 1
    prs, page = [], 1
    while page <= 30:
        batch = http_json(f"{api}/pulls?state=closed&base={branch}&per_page=100&page={page}", hdr)
        if not batch:
            break
        prs += [{"number": p["number"], "title": p["title"], "created": p["created_at"], "merged": p["merged_at"]}
                for p in batch if p.get("merged_at")]
        page += 1
    changelog = http_text(f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/static/changelog.html", hdr)
    return {"repo": f"{owner}/{repo}", "commits": commits, "prs": prs, "changelog_html": changelog}


VER_RE = re.compile(r"(?:\bv|[Vv]ersion |[Cc]hangelog )(\d+\.\d+)\b")


def vkey(v):
    return tuple(int(p) for p in v.split("."))


def parse_changelog(text):
    """Return [{version, month, title, items}] newest first, de-duplicated."""
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", text, flags=re.S)
    t = re.sub(r"<(h[1-4])[^>]*>", "\n## ", t)
    t = re.sub(r"<li[^>]*>", "\n- ", t)
    t = re.sub(r"<br\s*/?>|</p>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    out, cur, seen = [], None, set()
    for i, l in enumerate(lines):
        m = re.match(r"Version ([\d.]+)\s*·\s*([A-Za-z]+ \d{4})", l)
        if m:
            v = m.group(1)
            title = lines[i + 1][3:].strip() if i + 1 < len(lines) and lines[i + 1].startswith("## ") else ""
            cur = None if v in seen else {"version": v, "month": m.group(2), "title": title, "items": []}
            if cur:
                seen.add(v)
                out.append(cur)
        elif cur and l.startswith("- ") and len(l) > 2:
            cur["items"].append(l[2:])
    return out


def release_dates(versions, commits):
    """Date each version from the first commit that names it; keep dates in version order."""
    first = {}
    for c in sorted(commits, key=lambda c: c["date"]):
        for v in VER_RE.findall(c["msg"]):
            first.setdefault(v, parse_dt(c["date"]))
    vs = sorted({v["version"] for v in versions}, key=vkey)
    dated, later_min = {}, None
    for v in reversed(vs):
        d = first.get(v)
        if d and (later_min is None or d <= later_min):
            dated[v] = d
            later_min = d
        elif later_min is not None:
            dated[v] = later_min
    if vs and commits:
        dated[vs[0]] = min(parse_dt(c["date"]) for c in commits)
    return dated


# --------------------------------------------------------------------------- metrics

def pct(n, d):
    return round(100 * n / d) if d else 0


def status_of(value, ok, watch, higher_is_better=True):
    if value is None:
        return "na"
    if higher_is_better:
        return "ok" if value >= ok else "watch" if value >= watch else "act"
    return "ok" if value <= ok else "watch" if value <= watch else "act"


def short_name(name):
    m = re.search(r"Sprint\s+(\d+)", name)
    return f"S{m.group(1)}" if m else name[:8]


def compute(jira, gh, cfg, now):
    sprints = sorted(jira["sprints"], key=lambda s: (parse_dt(s["start"]) or now))
    by_id = {s["id"]: s for s in sprints}
    skip = set(cfg.get("exclude_labels", []))
    issues = [i for i in jira["issues"] if not (set(i["labels"]) & skip)]
    epics = {i["key"]: i for i in issues if i["epic"]}
    work = [i for i in issues if not i["epic"] and not i["subtask"]]
    pts = lambda i: float(i["points"] or 0)

    def completed_in(i):
        """Sprint id an issue was finished in: the earliest of its sprints still open when it was resolved."""
        if i["cat"] != "done":
            return None
        res = parse_dt(i["resolved"]) or now
        cands = [by_id[s] for s in i["sprints"] if s in by_id]
        cands.sort(key=lambda s: parse_dt(s["start"]) or now)
        for s in cands:
            end = parse_dt(s["complete"]) if s["state"] == "closed" else now + timedelta(days=3650)
            if end and res <= end + timedelta(minutes=1):
                return s["id"]
        return cands[-1]["id"] if cands else None

    done_in = {i["key"]: completed_in(i) for i in work}

    # ---- sprints
    sprint_rows = []
    for s in sprints:
        if s["state"] == "future" and not any(s["id"] in i["sprints"] for i in work):
            continue
        members = [i for i in work if s["id"] in i["sprints"]]
        comp = [i for i in members if done_in[i["key"]] == s["id"]]
        spill = [i for i in members if done_in[i["key"]] != s["id"]] if s["state"] == "closed" else []
        sprint_rows.append({
            "id": s["id"], "name": s["name"], "short": short_name(s["name"]), "state": s["state"], "goal": s["goal"],
            "start": iso(parse_dt(s["start"])), "end": iso(parse_dt(s["end"])),
            "completed_points": sum(map(pts, comp)), "completed_items": len(comp),
            "scope_points": sum(map(pts, members)), "scope_items": len(members),
            "spill_items": len(spill), "spill_points": sum(map(pts, spill)),
        })
    closed = [r for r in sprint_rows if r["state"] == "closed"]
    active = next((r for r in sprint_rows if r["state"] == "active"), None)

    # ---- active sprint
    act = None
    if active:
        s_start, s_end = parse_dt(active["start"]), parse_dt(active["end"])
        members = [i for i in work if active["id"] in i["sprints"]]
        days = max(1, -(-int((s_end - s_start).total_seconds()) // 86400))
        day = min(days, max(0, (now - s_start).days + 1))
        burn, d = [], s_start.date()
        while d <= min(now.date(), s_end.date()):
            burn.append({"date": d.isoformat(), "done": sum(pts(i) for i in members if done_in[i["key"]] == active["id"]
                                                             and (parse_dt(i["resolved"]) or now).date() <= d)})
            d += timedelta(days=1)
        act = {**active, "day": day, "days": days,
               "points_done": active["completed_points"], "points_total": active["scope_points"],
               "items_done": active["completed_items"], "items_total": active["scope_items"],
               "items_in_progress": sum(1 for i in members if i["cat"] == "indeterminate"),
               "burnup": burn}

    # ---- open work and forecast
    open_items = [i for i in work if i["cat"] != "done"]
    samples = [r["completed_items"] for r in closed if r["completed_items"] > 0]
    forecast = {"open_items": len(open_items), "open_points": sum(map(pts, open_items)),
                "estimated_pct": pct(sum(1 for i in open_items if i["points"]), len(open_items)),
                "samples": samples}
    if len(samples) >= 2 and open_items:
        rng = random.Random(42)
        runs = []
        for _ in range(10000):
            need, n = len(open_items), 0
            while need > 0 and n < 60:
                need -= rng.choice(samples)
                n += 1
            runs.append(n)
        runs.sort()
        # Count from the end of the sprint in progress. Between sprints, or when a sprint has run
        # past its end date, the next sprint starts now, so the forecast is never in the past.
        running = active and parse_dt(active["end"]) >= now
        anchor, ahead = (parse_dt(active["end"]), 1) if running else (now, 0)
        p50, p85 = runs[len(runs) // 2], runs[int(len(runs) * 0.85)]
        length = timedelta(days=cfg.get("sprint_length_days", 14))
        forecast.update({"p50_sprints": p50, "p85_sprints": p85,
                         "p50_date": iso(anchor + (p50 - ahead) * length), "p85_date": iso(anchor + (p85 - ahead) * length)})

    # ---- epics
    epic_rows = []
    for k, e in epics.items():
        kids = [i for i in work if i["parent"] == k]
        if not kids:
            continue
        dp = sum(pts(i) for i in kids if i["cat"] == "done")
        op = sum(pts(i) for i in kids if i["cat"] != "done")
        epic_rows.append({"key": k, "name": e["summary"], "done_points": dp, "open_points": op,
                          "done_items": sum(1 for i in kids if i["cat"] == "done"),
                          "open_items": sum(1 for i in kids if i["cat"] != "done")})
    epic_rows.sort(key=lambda e: -(e["done_points"] + e["open_points"]))
    epic_name = {k: e["summary"] for k, e in epics.items()}

    def item_row(i):
        return {"key": i["key"], "summary": i["summary"], "status": i["status"], "cat": i["cat"],
                "points": i["points"], "epic": epic_name.get(i["parent"], ""), "resolved": iso(parse_dt(i["resolved"]))}

    active_items = [item_row(i) for i in work if active and active["id"] in i["sprints"]]
    order = {"indeterminate": 0, "new": 1, "done": 2}
    active_items.sort(key=lambda r: (order.get(r["cat"], 3), r["key"]))

    # ---- GitHub: weekly cadence, releases, flow
    commits = [{"date": parse_dt(c["date"]), "msg": c["msg"]} for c in gh["commits"]]
    commits.sort(key=lambda c: c["date"])
    prs = [{**p, "created": parse_dt(p["created"]), "merged": parse_dt(p["merged"])} for p in gh["prs"]]
    versions = parse_changelog(gh["changelog_html"])
    vdates = release_dates(versions, [{"date": iso(c["date"]), "msg": c["msg"]} for c in commits])
    rels = sorted([{**v, "date": iso(vdates.get(v["version"]))} for v in versions if vdates.get(v["version"])],
                  key=lambda r: vkey(r["version"]), reverse=True)

    first_day = commits[0]["date"] if commits else now
    weeks, w = [], week_start(first_day)
    while w <= week_start(now):
        weeks.append(w)
        w += timedelta(days=7)
    wk = {w: {"week": w.isoformat(), "commits": 0, "prs": 0, "releases": 0} for w in weeks}
    for c in commits:
        if week_start(c["date"]) in wk:
            wk[week_start(c["date"])]["commits"] += 1
    for p in prs:
        if p["merged"] and week_start(p["merged"]) in wk:
            wk[week_start(p["merged"])]["prs"] += 1
    for r in rels:
        d = parse_dt(r["date"])
        if week_start(d) in wk:
            wk[week_start(d)]["releases"] += 1

    cyc = [(p["merged"] - p["created"]).total_seconds() / 3600 for p in prs if p["merged"] and p["created"]
           and p["merged"] >= p["created"]]
    recent = now - timedelta(days=14)
    cyc_recent = [(p["merged"] - p["created"]).total_seconds() / 3600 for p in prs
                  if p["merged"] and p["created"] and p["merged"] >= recent]
    q = lambda xs, f: round(sorted(xs)[min(len(xs) - 1, int(len(xs) * f))], 1) if xs else None
    flow = {
        "pr_cycle_median_h": q(cyc, 0.5), "pr_cycle_p85_h": q(cyc, 0.85), "pr_cycle_recent_median_h": q(cyc_recent, 0.5),
        "prs_last14": sum(1 for p in prs if p["merged"] and p["merged"] >= recent),
        "releases_last14": sum(1 for r in rels if parse_dt(r["date"]) >= recent),
        "commits_last14": sum(1 for c in commits if c["date"] >= recent),
        "pr_count": len(prs),
    }
    last_rel = parse_dt(rels[0]["date"]) if rels else None

    # ---- signals: every one names the decision it informs
    last_closed = closed[-1] if closed else None
    spill_pct = pct(last_closed["spill_items"], last_closed["scope_items"]) if last_closed else None
    wip = act["items_in_progress"] if act else None
    days_since_rel = (now - last_rel).days if last_rel else None
    signals = [
        {"name": "Spillover, last sprint", "value": spill_pct, "unit": "%", "status": status_of(spill_pct, 10, 25, False),
         "rule": "Green under 10%, amber under 25%", "decision": "Commit to less next sprint, or split stories smaller."},
        {"name": "Backlog estimated", "value": forecast["estimated_pct"], "unit": "%",
         "status": status_of(forecast["estimated_pct"], 80, 50), "rule": "Green at 80%+",
         "decision": "Hold a refinement session before planning if this drops."},
        {"name": "Work in progress", "value": wip, "unit": " items", "status": status_of(wip, 3, 5, False),
         "rule": "Green at 3 or fewer for a one-person team", "decision": "Stop starting, start finishing."},
        {"name": "PR cycle time (median)", "value": flow["pr_cycle_median_h"], "unit": " h",
         "status": status_of(flow["pr_cycle_median_h"], 24, 72, False), "rule": "Green under a day",
         "decision": "If it climbs, ship smaller PRs and review the same day."},
        {"name": "Days since last release", "value": days_since_rel, "unit": " d",
         "status": status_of(days_since_rel, 7, 14, False), "rule": "Green within a week",
         "decision": "Teens notice a stale app. Cut a small release or post the roadmap."},
    ]

    totals = {
        "stories_done": sum(1 for i in work if i["cat"] == "done"),
        "points_done": sum(pts(i) for i in work if i["cat"] == "done"),
        "sprints_closed": len(closed),
        "releases": len(rels), "latest_version": rels[0]["version"] if rels else None,
        "latest_release_date": rels[0]["date"] if rels else None,
        "prs_merged": len(prs), "commits": len(commits),
        "first_commit": iso(first_day), "days_live": (now - first_day).days,
        "velocity_avg3": round(statistics.mean([r["completed_points"] for r in closed[-3:]]), 1) if closed else None,
        "items_avg3": round(statistics.mean([r["completed_items"] for r in closed[-3:]]), 1) if closed else None,
    }

    recent_done = sorted([i for i in work if i["cat"] == "done"],
                         key=lambda i: (parse_dt(i["resolved"]) or now, i["key"]), reverse=True)[:8]

    board_url = f"{jira['site']}/jira/software/projects/{jira['project']}/boards/{jira['board']}"
    return {
        "generated_at": iso(now),
        "config": {k: cfg.get(k) for k in ("title", "tagline", "owner", "owner_role", "owner_url", "app_url",
                                            "play_url", "repo_public", "show_board_link")},
        "sources": {"jira_board": board_url if cfg.get("show_board_link") else None,
                    "repo": f"https://github.com/{gh['repo']}"},
        "totals": totals, "active": act, "sprints": sprint_rows, "forecast": forecast,
        "epics": epic_rows, "active_items": active_items, "recent_done": [item_row(i) for i in recent_done],
        "weekly": [wk[w] for w in weeks], "flow": flow,
        "releases": [{"version": r["version"], "date": r["date"], "title": r["title"], "items": r["items"][:3]}
                     for r in rels[:8]],
        "all_releases": [{"version": r["version"], "date": r["date"], "title": r["title"]} for r in rels],
        "milestones": cfg.get("milestones", []),
        "signals": signals,
    }


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-jira")
    ap.add_argument("--raw-github")
    ap.add_argument("--save-raw", help="folder to save the fetched raw data in")
    ap.add_argument("--config", default=os.path.join(ROOT, "dashboard.config.json"))
    ap.add_argument("--out", default=os.path.join(ROOT, "data.json"))
    ap.add_argument("--now", help="override the clock (ISO date) for testing")
    a = ap.parse_args()

    cfg = json.load(open(a.config, encoding="utf-8"))
    now = parse_dt(a.now) if a.now else datetime.now(timezone.utc)
    j = cfg["jira"]

    if a.raw_jira:
        jira = json.load(open(a.raw_jira, encoding="utf-8"))
    else:
        missing = [k for k in ("JIRA_EMAIL", "JIRA_API_TOKEN") if not os.environ.get(k)]
        if missing:
            sys.exit(f"Missing secrets: {', '.join(missing)}")
        jira = fetch_jira(os.environ.get("JIRA_SITE", j["site"]), os.environ["JIRA_EMAIL"], os.environ["JIRA_API_TOKEN"],
                          j["project"], j["board"], j["points_field"], j["sprint_field"])
    if a.raw_github:
        gh = json.load(open(a.raw_github, encoding="utf-8"))
    else:
        g = cfg["github"]
        gh = fetch_github(g["owner"], g["repo"], g.get("branch", "main"), os.environ.get("GITHUB_TOKEN"))

    if a.save_raw:
        os.makedirs(a.save_raw, exist_ok=True)
        json.dump(jira, open(os.path.join(a.save_raw, "jira.json"), "w"), indent=1)
        json.dump(gh, open(os.path.join(a.save_raw, "github.json"), "w"), indent=1)

    data = compute(jira, gh, cfg, now)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    t = data["totals"]
    print(f"OK {data['generated_at']}: {t['stories_done']} stories / {t['points_done']:.0f} pts done, "
          f"{len(data['sprints'])} sprints, {t['releases']} releases (latest v{t['latest_version']}), "
          f"{t['prs_merged']} PRs, {t['commits']} commits")


if __name__ == "__main__":
    main()
