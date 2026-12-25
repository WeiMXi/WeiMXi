#!/usr/bin/env python3
"""Generate a Tektronix MSO-style GitHub Profile SVG from live GitHub telemetry.

Uses only the Python standard library so GitHub Actions needs zero extra packages.
Run locally with `--demo` to test rendering without a GitHub token.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            contributionCount
          }
        }
      }
    }
    repositories(
      first: 100
      ownerAffiliations: OWNER
      isFork: false
      privacy: PUBLIC
      orderBy: {field: PUSHED_AT, direction: DESC}
    ) {
      totalCount
      nodes {
        name
        stargazerCount
        pushedAt
        primaryLanguage {
          name
        }
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
            }
          }
        }
      }
    }
  }
}
"""

DEMO_TELEMETRY = {
    "user": "WeiMXi",
    "total_contribs": 262,
    "total_repos": 34,
    "total_stars": 34,
    "latest_repo": "overleaf-monitor",
    "latest_date": "Dec 22",
    "weekly": [
        2, 1, 4, 3, 0, 5, 7, 2, 1, 3, 6, 4, 2, 8, 11, 5, 3, 2, 0, 4,
        6, 9, 13, 7, 4, 2, 3, 5, 8, 6, 4, 1, 3, 7, 10, 6, 5, 3, 9, 12,
        8, 6, 4, 7, 11, 14, 9, 6, 8, 12, 15, 13,
    ],
    "top_langs": [
        ("C++", 38),
        ("C", 19),
        ("Julia", 19),
        ("Python", 13),
        ("C#", 6),
    ],
}

# Classic 1-2-5 oscilloscope vertical scale sequence
SCOPE_SCALE_STEPS = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)

# Repositories permanently excluded from telemetry (lowercased)
EXCLUDED_REPOS = {"weimxi.github.io"}


def format_short_date(iso_str: str) -> str:
    """Format an ISO-8601 timestamp or YYYY-MM-DD date as e.g. 'Dec 22'."""
    date_part = (iso_str or "")[:10]
    if not date_part:
        return "live"
    try:
        dt = datetime.strptime(date_part, "%Y-%m-%d")
        return f"{dt.strftime('%b')} {dt.day}"
    except ValueError:
        return date_part


def choose_per_div(max_val: int, max_divs: float = 3.5) -> int:
    """Pick the smallest 1-2-5 scale step so max_val fits within max_divs divisions."""
    for step in SCOPE_SCALE_STEPS:
        if max_val <= step * max_divs:
            return step
    return math.ceil(max_val / max_divs)


def fetch_github_telemetry(user: str, token: str) -> dict:
    """Fetch 52-week contribution calendar, repo stats, and language bytes via GraphQL."""
    if not token:
        raise RuntimeError("GH_TOKEN is required for GitHub GraphQL API (or pass --demo).")

    payload = json.dumps({"query": GRAPHQL_QUERY, "variables": {"login": user}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"{user}-scope-telemetry",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    if "errors" in body:
        raise RuntimeError(f"GitHub GraphQL error: {body['errors']}")

    udata = body["data"]["user"]
    cal = udata["contributionsCollection"]["contributionCalendar"]
    total_contribs = int(cal["totalContributions"])
    weekly = [
        sum(int(day["contributionCount"]) for day in week["contributionDays"])
        for week in cal["weeks"]
    ]
    # GitHub's calendar often returns 53 partial weeks; clamp to exact 52 weeks
    if len(weekly) > 52:
        weekly = weekly[-52:]

    all_repos = udata["repositories"]["nodes"] or []
    repos = [r for r in all_repos if (r.get("name") or "").lower() not in EXCLUDED_REPOS]
    excluded_count = len(all_repos) - len(repos)
    total_repos = max(0, int(udata["repositories"]["totalCount"]) - excluded_count)
    total_stars = sum(int(r.get("stargazerCount", 0)) for r in repos)

    # Exclude the profile repo itself so daily automated commits don't hijack latest_repo or language stats
    non_profile_repos = [r for r in repos if (r.get("name") or "").lower() != user.lower()]
    target_repos = non_profile_repos or repos

    latest_repo = target_repos[0]["name"] if target_repos else "main"
    latest_date = format_short_date(target_repos[0].get("pushedAt") or "") if target_repos else "live"

    # Prefer real code byte sizes across non-fork public repositories
    lang_bytes: Counter[str] = Counter()
    for r in target_repos:
        edges = (r.get("languages") or {}).get("edges") or []
        for edge in edges:
            lname = (edge.get("node") or {}).get("name")
            size = int(edge.get("size") or 0)
            if lname and size > 0:
                lang_bytes[lname] += size

    if not lang_bytes:
        for r in target_repos:
            pl = (r.get("primaryLanguage") or {}).get("name")
            if pl:
                lang_bytes[pl] += 1

    total_bytes = max(1, sum(lang_bytes.values()))
    top_langs = [
        (name, max(1, round(val * 100 / total_bytes)))
        for name, val in lang_bytes.most_common(5)
    ]

    return {
        "user": user,
        "total_contribs": total_contribs,
        "total_repos": total_repos,
        "total_stars": total_stars,
        "latest_repo": latest_repo,
        "latest_date": latest_date,
        "weekly": weekly or [0] * 52,
        "top_langs": top_langs or [("C++", 100)],
    }


def polyline_length(coords: list[tuple[float, float]]) -> int:
    """Return a safe upper-bound Euclidean length of a polyline for stroke-dasharray."""
    total = sum(
        math.hypot(x2 - x1, y2 - y1)
        for (x1, y1), (x2, y2) in zip(coords, coords[1:])
    )
    return max(100, math.ceil(total) + 20)


def build_svg(t: dict) -> str:
    """Render a self-contained, GitHub-safe animated Tektronix MSO SVG."""
    user = html.escape(str(t["user"]))
    total_contribs = int(t["total_contribs"])
    total_repos = int(t["total_repos"])
    total_stars = int(t["total_stars"])
    latest_repo = html.escape(str(t["latest_repo"])[:24])
    latest_date = html.escape(str(t["latest_date"]))
    weekly = list(t["weekly"])
    top_langs = list(t["top_langs"])

    # Plot region inside 10x8 graticule: x in [26, 616] (w=590), y in [68, 280] (h=212, 26.5px/div)
    x0, x1 = 26.0, 616.0
    w_plot = x1 - x0
    div_h = 26.5
    base_y = 174.0  # Center horizontal graticule axis (0-level for CH1 & CH2)
    n = max(2, len(weekly))
    max_w = max(1, max(weekly))
    per_div = choose_per_div(max_w, max_divs=3.5)
    wk_per_div = f"{len(weekly) / 10:.1f}"

    # CH1: 52-week contribution waveform on calibrated 1-2-5 vertical scale
    ch1_coords: list[tuple[float, float]] = []
    peak_x = x1 - 24.0
    peak_val = -1
    for i, v in enumerate(weekly):
        x = x0 + (i / (n - 1)) * w_plot
        y = base_y - (v / per_div) * div_h
        ch1_coords.append((x, y))
        if v >= peak_val:
            peak_val = v
            peak_x = x
    ch1_d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in ch1_coords)
    ch1_len = polyline_length(ch1_coords)
    peak_x_clamped = max(x0 + 6.0, min(x1 - 6.0, peak_x))

    # CH2: 5-week moving average envelope on the exact same vertical scale as CH1
    ch2_coords: list[tuple[float, float]] = []
    for i in range(len(weekly)):
        win = weekly[max(0, i - 2) : min(len(weekly), i + 3)]
        avg = sum(win) / len(win)
        x = x0 + (i / (n - 1)) * w_plot
        y = base_y - (avg / per_div) * div_h
        ch2_coords.append((x, y))
    ch2_d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in ch2_coords)
    ch2_len = polyline_length(ch2_coords)

    recent_slice = weekly[-5:] if len(weekly) >= 5 else weekly
    recent_avg = sum(recent_slice) / max(1, len(recent_slice))

    # MATH FFT: Gaussian spectral peaks for top 5 languages (bottom band y: 274 -> 206)
    peak_centers = [92.0, 194.0, 296.0, 398.0, 500.0]
    max_pct = max(1, top_langs[0][1]) if top_langs else 1
    fft_steps = list(range(0, int(w_plot), 3)) + [int(w_plot)]
    fft_pts = []
    for step in fft_steps:
        x = x0 + step
        amp = 1.2 * abs(math.sin(step * 0.14))
        for idx, (_lname, pct) in enumerate(top_langs[:5]):
            cx = peak_centers[idx]
            d = (x - cx) / 11.5
            amp += (pct / max_pct) * 66.0 * math.exp(-d * d)
        y = 274.0 - amp
        fft_pts.append(f"{x:.1f},{y:.1f}")
    fft_d = "M" + " L".join(fft_pts)

    fft_labels = []
    for idx, (lname, pct) in enumerate(top_langs[:5]):
        cx = peak_centers[idx]
        py = 274.0 - (pct / max_pct) * 66.0 - 8.5
        safe_lang = html.escape(str(lname)[:10])
        fft_labels.append(f'<text x="{cx:.1f}" y="{py:.1f}">{safe_lang} {pct}%</text>')

    top_lang_summary = (
        f"{html.escape(str(top_langs[0][0])[:10])} {top_langs[0][1]}%"
        if top_langs
        else "C++"
    )

    # Fine 5-subdivision center crosshair ticks
    h_ticks = "".join(
        f'<line x1="{x0 + k * (w_plot / 50):.1f}" y1="171" x2="{x0 + k * (w_plot / 50):.1f}" y2="177"/>'
        for k in range(1, 50)
    )
    v_ticks = "".join(
        f'<line x1="318" y1="{68 + k * (212 / 40):.1f}" x2="324" y2="{68 + k * (212 / 40):.1f}"/>'
        for k in range(1, 40)
    )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 330" width="100%" role="img" aria-label="{user} GitHub Oscilloscope Telemetry">
  <defs>
    <linearGradient id="bezelG" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#252a34"/>
      <stop offset="100%" stop-color="#161a21"/>
    </linearGradient>
    <filter id="gY" x="-5%" y="-20%" width="110%" height="140%">
      <feGaussianBlur stdDeviation="2" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
    <filter id="gM" x="-5%" y="-20%" width="110%" height="140%">
      <feGaussianBlur stdDeviation="1.8" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
    <style>
      .m {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
      .lbl {{ paint-order: stroke; stroke: #04070b; stroke-width: 3px; stroke-linejoin: round; }}
      .t1 {{ stroke-dasharray: {ch1_len}; stroke-dashoffset: 0; }}
      .t2 {{ stroke-dasharray: {ch2_len}; stroke-dashoffset: 0; }}
      @media (prefers-reduced-motion: no-preference) {{
        .t1 {{ animation: sw1 2.2s cubic-bezier(0.22, 1, 0.36, 1) 1 both; }}
        .t2 {{ animation: sw2 2.2s cubic-bezier(0.22, 1, 0.36, 1) 0.15s 1 both; }}
        .led {{ animation: blink 1.5s ease-in-out infinite; }}
      }}
      @keyframes sw1 {{
        0%   {{ stroke-dashoffset: {ch1_len}; opacity: 0.85; }}
        100% {{ stroke-dashoffset: 0; opacity: 1; }}
      }}
      @keyframes sw2 {{
        0%   {{ stroke-dashoffset: {ch2_len}; opacity: 0.85; }}
        100% {{ stroke-dashoffset: 0; opacity: 1; }}
      }}
      @keyframes blink {{
        0%, 100% {{ opacity: 1; }}
        50% {{ opacity: 0.3; }}
      }}
    </style>
  </defs>

  <!-- Chassis Bezel -->
  <rect x="2" y="2" width="876" height="326" rx="12" fill="url(#bezelG)" stroke="#394150" stroke-width="2"/>
  <text x="20" y="25" fill="#f8fafc" font-family="Arial Black, Segoe UI, sans-serif" font-size="14" font-weight="900">Tektronix<tspan fill="#38bdf8">-style</tspan></text>
  <text x="148" y="24" fill="#94a3b8" class="m" font-size="10.5">MSO-{user} · 52-WK CONTRIBUTION &amp; FFT TELEMETRY</text>
  <circle cx="776" cy="20" r="4" fill="#22c55e" class="led"/>
  <text x="786" y="24" fill="#cbd5e1" class="m" font-size="10">RUN</text>
  <circle cx="824" cy="20" r="4" fill="#f59e0b"/>
  <text x="834" y="24" fill="#cbd5e1" class="m" font-size="10">TRIG</text>

  <!-- Recessed Screen -->
  <rect x="16" y="36" width="714" height="278" rx="6" fill="#04070b" stroke="#0f131a" stroke-width="3"/>
  <rect x="18" y="38" width="710" height="24" fill="#10151d"/>
  <rect x="26" y="43" width="46" height="15" rx="3" fill="#14532d"/>
  <text x="49" y="54" text-anchor="middle" fill="#4ade80" class="m" font-size="9.5" font-weight="700">Trig'd</text>
  <text x="84" y="54" fill="#cbd5e1" class="m" font-size="10.5">M {wk_per_div}wk/div<tspan dx="10" fill="#475569">·</tspan><tspan dx="10">{total_contribs} contrib/yr</tspan><tspan dx="10" fill="#475569">·</tspan><tspan dx="10">{total_repos} repos</tspan><tspan dx="10" fill="#475569">·</tspan><tspan dx="10" fill="#fde047">★{total_stars}</tspan></text>
  <text x="720" y="54" text-anchor="end" fill="#fb923c" class="m" font-size="10">T → {latest_repo}</text>

  <!-- 10x8 Standard Graticule -->
  <g stroke="#1e293b" stroke-width="1">
    <line x1="26" y1="68" x2="616" y2="68"/><line x1="26" y1="94.5" x2="616" y2="94.5"/>
    <line x1="26" y1="121" x2="616" y2="121"/><line x1="26" y1="147.5" x2="616" y2="147.5"/>
    <line x1="26" y1="174" x2="616" y2="174" stroke="#334155"/>
    <line x1="26" y1="200.5" x2="616" y2="200.5"/><line x1="26" y1="227" x2="616" y2="227"/>
    <line x1="26" y1="253.5" x2="616" y2="253.5"/><line x1="26" y1="280" x2="616" y2="280"/>
    <line x1="26" y1="68" x2="26" y2="280"/><line x1="85" y1="68" x2="85" y2="280"/>
    <line x1="144" y1="68" x2="144" y2="280"/><line x1="203" y1="68" x2="203" y2="280"/>
    <line x1="262" y1="68" x2="262" y2="280"/><line x1="321" y1="68" x2="321" y2="280" stroke="#334155"/>
    <line x1="380" y1="68" x2="380" y2="280"/><line x1="439" y1="68" x2="439" y2="280"/>
    <line x1="498" y1="68" x2="498" y2="280"/><line x1="557" y1="68" x2="557" y2="280"/>
    <line x1="616" y1="68" x2="616" y2="280"/>
  </g>
  <g stroke="#334155" stroke-width="1">{h_ticks}{v_ticks}</g>

  <!-- Watermark -->
  <text x="34" y="84" fill="#e2e8f0" fill-opacity="0.22" class="m" font-size="11.5" font-weight="700">{user} // LIVE</text>

  <!-- CH1: 52-Week Contribution Waveform -->
  <path class="t1" fill="none" stroke="#facc15" stroke-width="2.1" stroke-linejoin="round" filter="url(#gY)" d="{ch1_d}"/>
  <!-- CH2: Moving Average Envelope -->
  <path class="t2" fill="none" stroke="#38bdf8" stroke-width="1.6" stroke-linejoin="round" stroke-opacity="0.9" d="{ch2_d}"/>
  <!-- Peak Trigger Cursor (downward Tektronix marker) -->
  <polygon points="{peak_x_clamped - 5:.1f},68 {peak_x_clamped + 5:.1f},68 {peak_x_clamped:.1f},75" fill="#fb923c"/>

  <!-- MATH FFT: Language Spectrum -->
  <path fill="none" stroke="#e879f9" stroke-width="1.9" stroke-linejoin="round" filter="url(#gM)" d="{fft_d}"/>
  <g class="m lbl" font-size="9.5" fill="#f5d0fe" text-anchor="middle">{"".join(fft_labels)}</g>

  <!-- Right-Edge Telemetry Softkeys -->
  <g class="m">
    <rect x="624" y="70" width="98" height="44" rx="3" fill="#0f172a" stroke="#334155"/>
    <rect x="624" y="70" width="3" height="44" fill="#facc15"/>
    <text x="633" y="85" fill="#94a3b8" font-size="8.5">CH1 · PEAK</text>
    <text x="633" y="102" fill="#f8fafc" font-size="10.5" font-weight="700">{max_w} / wk</text>

    <rect x="624" y="122" width="98" height="44" rx="3" fill="#0f172a" stroke="#334155"/>
    <rect x="624" y="122" width="3" height="44" fill="#38bdf8"/>
    <text x="633" y="137" fill="#94a3b8" font-size="8.5">CH2 · 5W AVG</text>
    <text x="633" y="154" fill="#f8fafc" font-size="10.5" font-weight="700">{recent_avg:.1f} / wk</text>

    <rect x="624" y="174" width="98" height="44" rx="3" fill="#0f172a" stroke="#334155"/>
    <rect x="624" y="174" width="3" height="44" fill="#e879f9"/>
    <text x="633" y="189" fill="#94a3b8" font-size="8.5">MATH · FFT</text>
    <text x="633" y="206" fill="#f8fafc" font-size="10.5" font-weight="700">{top_lang_summary}</text>

    <rect x="624" y="226" width="98" height="44" rx="3" fill="#0f172a" stroke="#334155"/>
    <rect x="624" y="226" width="3" height="44" fill="#4ade80"/>
    <text x="633" y="241" fill="#94a3b8" font-size="8.5">RATE · 1YR</text>
    <text x="633" y="258" fill="#f8fafc" font-size="10.5" font-weight="700">{total_contribs} Contribs</text>
  </g>

  <!-- Bottom OSD -->
  <rect x="18" y="286" width="710" height="26" fill="#10151d"/>
  <g class="m" font-size="10">
    <rect x="26" y="291" width="156" height="16" rx="3" fill="#0b0f17" stroke="#facc15"/>
    <text x="35" y="303" fill="#fef08a">1 Contrib {per_div}/div</text>
    <rect x="190" y="291" width="164" height="16" rx="3" fill="#0b0f17" stroke="#38bdf8"/>
    <text x="199" y="303" fill="#bae6fd">2 5-Wk Avg {per_div}/div</text>
    <rect x="362" y="291" width="180" height="16" rx="3" fill="#0b0f17" stroke="#e879f9"/>
    <text x="371" y="303" fill="#f5d0fe">M FFT: {top_lang_summary}</text>
    <rect x="550" y="291" width="172" height="16" rx="3" fill="#0b0f17" stroke="#fb923c"/>
    <text x="559" y="303" fill="#fed7aa">T Push ↑ {latest_date}</text>
  </g>

  <!-- Hardware Knobs & BNC Ports -->
  <rect x="742" y="36" width="122" height="278" rx="8" fill="#1d222b" stroke="#303744"/>
  <text x="803" y="56" text-anchor="middle" fill="#94a3b8" class="m" font-size="9">TIMEBASE</text>
  <circle cx="803" cy="90" r="22" fill="#0f172a" stroke="#64748b" stroke-width="3"/>
  <line x1="803" y1="90" x2="815" y2="76" stroke="#38bdf8" stroke-width="2.5" stroke-linecap="round"/>

  <text x="803" y="138" text-anchor="middle" fill="#94a3b8" class="m" font-size="9">CHANNELS</text>
  <circle cx="777" cy="166" r="14" fill="#0f172a" stroke="#facc15" stroke-width="2.5"/>
  <line x1="777" y1="166" x2="784" y2="157" stroke="#facc15" stroke-width="2" stroke-linecap="round"/>
  <circle cx="829" cy="166" r="14" fill="#0f172a" stroke="#38bdf8" stroke-width="2.5"/>
  <line x1="829" y1="166" x2="821" y2="158" stroke="#38bdf8" stroke-width="2" stroke-linecap="round"/>

  <text x="803" y="214" text-anchor="middle" fill="#94a3b8" class="m" font-size="9">INPUTS</text>
  <circle cx="777" cy="246" r="12" fill="#334155" stroke="#94a3b8" stroke-width="2"/>
  <circle cx="777" cy="246" r="3.5" fill="#f59e0b"/>
  <text x="777" y="274" text-anchor="middle" fill="#facc15" class="m" font-size="9" font-weight="700">CH 1</text>

  <circle cx="829" cy="246" r="12" fill="#334155" stroke="#94a3b8" stroke-width="2"/>
  <circle cx="829" cy="246" r="3.5" fill="#f59e0b"/>
  <text x="829" y="274" text-anchor="middle" fill="#38bdf8" class="m" font-size="9" font-weight="700">CH 2</text>
</svg>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Tektronix MSO GitHub Profile SVG.")
    parser.add_argument("--demo", action="store_true", help="Render using built-in snapshot data without API calls.")
    parser.add_argument("--output", default="assets/scope_profile.svg", help="Output SVG path.")
    args = parser.parse_args()

    if args.demo:
        telemetry = DEMO_TELEMETRY
    else:
        user = os.environ.get("GH_USER", "WeiMXi")
        token = os.environ.get("GH_TOKEN", "")
        telemetry = fetch_github_telemetry(user, token)

    svg = build_svg(telemetry)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")
    print(f"Wrote {out_path} ({len(svg)} bytes)")


if __name__ == "__main__":
    main()
