# RoboDad Delivery: a live Jira dashboard for a real product

**Live dashboard: https://saikatsunilganguly-cpu.github.io/RoboDad-Delivery-Dashboard/**

Most portfolio dashboards run on made-up data. This one runs on a real product.

[RoboDad](https://robodad.app) is a free app for teens: *a dad to talk to, learn with and play against.* It went from a coursework chatbot to [Google Play](https://play.google.com/store/apps/details?id=app.robodad) in about a month and is run as a one-person Scrum team: a Jira board, two-week sprints, story points, a changelog in Dad's voice, and every change shipped through pull requests in [robodadapp/robodad](https://github.com/robodadapp/robodad).

This repo turns that board and that code history into a public dashboard that **updates itself every hour**. Nobody edits the page by hand.

The companion project, [Jira Delivery Intelligence](https://github.com/saikatsunilganguly-cpu/Jira-Delivery-Intelligence), shows the same thinking at enterprise scale (four teams in a fictional bank). This one proves it works on live data.

## What it shows, and the decision each part informs

| Widget | Source | Decision it informs |
| --- | --- | --- |
| Sprint in progress (day, points done, goal) | Jira active sprint | Is the sprint on track, or do we swap scope now? |
| Scoreboard: stories and points shipped, releases, velocity | Jira + changelog | How much to commit to next sprint |
| Release timeline: one pixel per release, over sprint bands and milestones | Changelog + commit history | Are we shipping in small, steady steps or batching risk? |
| Velocity by sprint, with sprint goals | Jira sprints | Planning capacity; spotting over-commitment |
| Current sprint burnup and item list | Jira | What to drop or swap if we're behind the line |
| Weekly commits, PRs merged and releases (small multiples) | GitHub | Is work flowing to users or piling up unreleased? |
| PR cycle time (median and 85th percentile) | GitHub pull requests | Are reviews or big PRs slowing delivery? |
| Epic progress (points done vs open) | Jira epics | Is effort going where the roadmap says it matters? |
| Monte Carlo forecast for the open backlog | Jira throughput history | When can we promise the backlog will be done, and how sure are we? |
| Signals with rules and actions (spillover, estimates, WIP, cycle time, release freshness) | Jira + GitHub | The coaching move: commit less, refine, stop starting, ship smaller |

Every signal has a threshold and a "then" action. If a widget can't change a decision, it isn't on the page.

## How it stays live

```
Jira Cloud (SCRUM board)  ─┐
                           ├─►  GitHub Action, hourly  ─►  scripts/build_data.py  ─►  data.json  ─►  GitHub Pages
GitHub (robodadapp/robodad)┘
```

- `scripts/build_data.py` uses only the Python standard library. It reads sprints from the Jira Agile API, issues from the Jira search API, and commits, pull requests and the in-app changelog from GitHub. It then works out velocity, spillover, burnup, flow, the forecast and the signals.
- `.github/workflows/refresh.yml` runs it every hour (and on demand), then deploys `index.html` and the fresh `data.json` to GitHub Pages. If Jira can't be reached, the page keeps the last good data instead of breaking.
- `index.html` is a single file with no framework. It renders everything from `data.json`, in RoboDad's Arcade Night brand.
- `dashboard.config.json` holds the Jira project, board and field IDs, the milestones, and the links.

### Run it yourself

```bash
# live
JIRA_EMAIL=you@example.com JIRA_API_TOKEN=... GITHUB_TOKEN=... python scripts/build_data.py
# offline, from saved snapshots
python scripts/build_data.py --raw-jira raw/jira.json --raw-github raw/github.json
python -m http.server  # then open http://localhost:8000
```

## Honest notes

- Sprints 1 to 3 (26 Oct to 6 Dec 2026) were rebuilt on 8 Dec 2026 from 349 commits, 72 pull requests and the in-app changelog, so their burndowns aren't meaningful. From Sprint 4, the board is updated as the work happens.
- It's a one-person team that builds with AI pair programming, which is why pull requests merge in minutes rather than days.
- Throughput drives the forecast. Story points stay a planning aid.

## About me

**Saikat Sunil Ganguly** · Agile Delivery Manager and Scrum Master, Toronto
PMP · PMI-ACP · CSP-SM · A-CSM · SAFe RTE · 15+ years delivering in banking, retirement and wealth, ecommerce and hosting.

[LinkedIn](https://www.linkedin.com/in/saikatsunilganguly/)

*RoboDad is an AI, not a real parent.*
