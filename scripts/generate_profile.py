#!/usr/bin/env python3
"""
Generate self-contained animated dark & light SVG cards for AadeeKanchan's GitHub profile README.

Fetches live profile data, contribution calendar, repository metadata, language bytes,
and commit history via the GitHub GraphQL/REST APIs, plus quantizes the GitHub avatar
into a red LED square halftone portrait.

If the GitHub API fails (e.g. network outage or rate limit in CI), existing SVGs in
assets/ are preserved untouched unless --strict is passed.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import html
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageEnhance, ImageOps

USERNAME = "AadeeKanchan"
AVATAR_URL = "https://avatars.githubusercontent.com/u/172427421?s=256"
ROOT_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT_DIR / "assets"
FONT_STACK = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0a0a0a",
        "card": "#0f0f0f",
        "card_alt": "#141010",
        "border": "#281617",
        "cell_off": "#181515",
        "red": "#ff2a2a",
        "red_mid": "#c9191f",
        "red_deep": "#8a0f14",
        "red_dim": "#3a0b0d",
        "red_hi": "#ff6e6e",
        "text": "#e6e6e6",
        "muted": "#8b8b8b",
        "pill_bg": "#1c0d0e",
        "pill_border": "#4a1719",
        "glyph_fg": "#e6e6e6",
    },
    "light": {
        "bg": "#f4efe6",
        "card": "#faf7f2",
        "card_alt": "#f2ece1",
        "border": "#dcd2c3",
        "cell_off": "#e6dfd2",
        "red": "#d4161c",
        "red_mid": "#b31217",
        "red_deep": "#820d11",
        "red_dim": "#f1c2c4",
        "red_hi": "#e84a4f",
        "text": "#1a1a1a",
        "muted": "#665f56",
        "pill_bg": "#fae8e8",
        "pill_border": "#e3b3b5",
        "glyph_fg": "#1a1a1a",
    },
}

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    name
    login
    avatarUrl
    contributionsCollection {
      totalCommitContributions
      totalIssueContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            weekday
          }
        }
      }
    }
    nonForkRepos: repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
      totalCount
      nodes {
        name
        description
        stargazerCount
        isPrivate
        url
        createdAt
        pushedAt
        primaryLanguage { name }
        repositoryTopics(first: 10) {
          nodes { topic { name } }
        }
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node { name }
          }
        }
        defaultBranchRef {
          name
          target {
            ... on Commit {
              abbreviatedOid
              committedDate
              messageHeadline
            }
          }
        }
      }
    }
    allRepos: repositories(first: 100, ownerAffiliations: OWNER) {
      totalCount
      nodes {
        name
        isFork
        stargazerCount
      }
    }
  }
}
"""

PIXEL_FONT_5X7: dict[str, list[str]] = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
}

# Verified project metadata grounded in actual repositories
FEATURED_PROJECTS = [
    {
        "repo": "Unmanned-Aerial-Vehicles-UAVs-Swarm-and-Simulation-System",
        "desc": "3D multi-drone swarm sandbox with NumPy formations & MAVLink",
        "chips": ["Ursina", "NumPy", "MAVLink", "pytest"],
        "lang": "Python",
    },
    {
        "repo": "RoadSense-AI",
        "desc": "Road defect detection, geospatial map & repair verification",
        "chips": ["YOLOv8", "Flask", "OpenCV", "React"],
        "lang": "Python",
    },
    {
        "repo": "EPAM-Project-26",
        "desc": "EPAM CoE training solutions in Java DSA & web case study",
        "chips": ["Java", "Greedy", "DP", "Trees"],
        "lang": "Java",
    },
    {
        "repo": "Class12-CS-IP-Python-Project-Hospital-Management-System-",
        "desc": "Class 12 CS Python & MySQL hospital management CLI app",
        "chips": ["Python", "MySQL", "CLI"],
        "lang": "Python",
    },
]


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def get_github_token() -> str | None:
    for var in ("GITHUB_TOKEN", "GH_TOKEN"):
        val = os.environ.get(var, "").strip()
        if val:
            return val
    try:
        out = subprocess.check_output(
            ["gh", "auth", "token"], text=True, stderr=subprocess.DEVNULL
        ).strip()
        if out:
            return out
    except Exception:
        pass
    return None


def fetch_github_data(token: str) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    resp = requests.post(
        "https://api.github.com/graphql",
        json={"query": GRAPHQL_QUERY, "variables": {"login": USERNAME}},
        headers=headers,
        timeout=25,
    )
    resp.raise_for_status()
    payload = resp.json()
    if "errors" in payload and not payload.get("data"):
        raise RuntimeError(f"GraphQL errors: {payload['errors']}")
    user = payload["data"]["user"]
    if not user:
        raise RuntimeError(f"User {USERNAME} not found")

    # Fetch earliest commit SHA of Class12 repo for accurate init node
    init_sha = "d54cb9e"
    try:
        c_resp = requests.get(
            f"https://api.github.com/repos/{USERNAME}/Class12-CS-IP-Python-Project-Hospital-Management-System-/commits?per_page=100",
            headers=headers,
            timeout=15,
        )
        if c_resp.ok:
            commits = c_resp.json()
            if commits:
                init_sha = commits[-1]["sha"][:7]
    except Exception:
        pass
    user["_init_sha"] = init_sha

    # Verify dependency files across non-fork repos for stack detection
    detected = set()
    for r in user["nonForkRepos"]["nodes"]:
        if r.get("primaryLanguage"):
            detected.add(r["primaryLanguage"]["name"])
        for edge in r["languages"]["edges"]:
            detected.add(edge["node"]["name"])
        for t in r["repositoryTopics"]["nodes"]:
            detected.add(t["topic"]["name"])

    dep_checks = [
        ("Unmanned-Aerial-Vehicles-UAVs-Swarm-and-Simulation-System", "requirements.txt"),
        ("RoadSense-AI", "backend/requirements.txt"),
        ("RoadSense-AI", "frontend/package.json"),
        ("usecopycat-app-", "backend/requirements.txt"),
        ("usecopycat-app-", "frontend/package.json"),
        ("Learn-FastAPI", "requirements.txt"),
        ("Class12-CS-IP-Python-Project-Hospital-Management-System-", "computer%20projet%2012.py"),
    ]
    dep_blobs: list[str] = []
    for repo_name, path in dep_checks:
        try:
            d_resp = requests.get(
                f"https://api.github.com/repos/{USERNAME}/{repo_name}/contents/{path}",
                headers=headers,
                timeout=12,
            )
            if d_resp.ok:
                j = d_resp.json()
                if "content" in j:
                    dep_blobs.append(
                        base64.b64decode(j["content"]).decode("utf-8", "replace").lower()
                    )
        except Exception:
            pass
    user["_dep_blob"] = "\n".join(dep_blobs)
    user["_detected_langs"] = sorted(detected)
    return user


def fetch_avatar_matrix(grid_size: int = 32) -> list[list[int]]:
    """Download GitHub avatar and quantise into 0..4 brightness levels on a grid."""
    resp = requests.get(AVATAR_URL, timeout=20)
    resp.raise_for_status()
    img = Image.open(io.BytesIO(resp.content)).convert("L")
    w, h = img.size
    # Tighter portrait crop around head, glasses, and shoulders
    img = img.crop((int(w * 0.14), 0, int(w * 0.86), int(h * 0.86)))
    img = ImageOps.autocontrast(img, cutoff=1)
    img = ImageEnhance.Contrast(img).enhance(1.3)
    small = img.resize((grid_size, grid_size), Image.Resampling.LANCZOS)

    matrix: list[list[int]] = []
    for y in range(grid_size):
        row: list[int] = []
        for x in range(grid_size):
            px = small.getpixel((x, y))
            # Elliptical head/shoulders portrait mask to suppress background string lights
            nx = (x - (grid_size - 1) * 0.50) / (grid_size * 0.42)
            ny = (y - (grid_size - 1) * 0.54) / (grid_size * 0.50)
            in_shoulders = y > grid_size * 0.72 and abs(x - grid_size * 0.5) < grid_size * 0.44
            dist = (nx * nx + ny * ny) ** 0.5
            if not in_shoulders and dist > 1.05:
                px = int(px * 0.18)
            elif not in_shoulders and dist > 0.88:
                px = int(px * 0.48)

            if px < 44:
                lvl = 0
            elif px < 92:
                lvl = 1
            elif px < 140:
                lvl = 2
            elif px < 188:
                lvl = 3
            else:
                lvl = 4
            row.append(lvl)
        matrix.append(row)
    return matrix


def compute_streaks(weeks: list[dict[str, Any]]) -> tuple[int, int, int]:
    days = [d for w in weeks for d in w["contributionDays"]]
    total = sum(d["contributionCount"] for d in days)
    longest = 0
    cur = 0
    for d in days:
        if d["contributionCount"] > 0:
            cur += 1
            if cur > longest:
                longest = cur
        else:
            cur = 0

    rev = list(reversed(days))
    current = 0
    start_idx = 1 if (rev and rev[0]["contributionCount"] == 0) else 0
    for d in rev[start_idx:]:
        if d["contributionCount"] > 0:
            current += 1
        else:
            break
    return total, current, longest


def format_rel_date(iso_str: str | None, now_utc: dt.datetime) -> str:
    if not iso_str:
        return "2026"
    parsed = dt.datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    delta_days = (now_utc.date() - parsed.date()).days
    if delta_days <= 1:
        return "today"
    if delta_days <= 7:
        return "this week"
    return parsed.strftime("%b %Y")


def svg_header_defs(t: dict[str, str], include_glow: bool = True) -> str:
    glow = ""
    if include_glow:
        glow = """
    <filter id="glow" x="-25%" y="-25%" width="150%" height="150%">
      <feGaussianBlur stdDeviation="2.1" result="blur"/>
      <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>"""
    return f"<defs>{glow}\n  </defs>"


def section_label_svg(x: int, y: int, title: str, cmd: str, t: dict[str, str]) -> str:
    tx = x + 16
    cx = tx + len(title) * 8 + 10
    return (
        f'<g font-family="{FONT_STACK}" font-size="12.5">'
        f'<rect x="{x}" y="{y - 9}" width="9" height="9" rx="2" fill="{t["red"]}"/>'
        f'<text x="{tx}" y="{y}" fill="{t["text"]}" font-weight="700">{esc(title)}</text>'
        f'<text x="{cx}" y="{y}" fill="{t["muted"]}">{esc(cmd)}</text>'
        f"</g>"
    )


def build_header_svg(theme_name: str, portrait: list[list[int]]) -> str:
    t = THEMES[theme_name]
    w, h = 830, 264
    n_buckets = 20

    # Build scatter keyframes
    kf_lines = [
        f".sq {{ transform-box: fill-box; transform-origin: center; animation-duration: 10s; animation-iteration-count: infinite; animation-timing-function: cubic-bezier(0.22, 1, 0.36, 1); }}"
    ]
    for b in range(n_buckets):
        h_bytes = hashlib.sha256(f"bucket-{b}".encode()).digest()
        dx = (h_bytes[0] % 73) - 36
        dy = (h_bytes[1] % 73) - 36
        dx2 = -int(dx * 0.65)
        dy2 = int(dy * 0.65)
        delay = (b % 10) * 0.06
        kf_lines.append(
            f"@keyframes sb{b} {{"
            f"0%,6% {{ transform: translate({dx}px,{dy}px) scale(0.45); opacity: 0.12; }}"
            f"25%,64% {{ transform: translate(0px,0px) scale(1); opacity: 1; }}"
            f"82%,92% {{ transform: translate({dx2}px,{dy2}px) scale(0.35); opacity: 0.08; }}"
            f"100% {{ transform: translate({dx}px,{dy}px) scale(0.45); opacity: 0.12; }}"
            f"}} .b{b} {{ animation-name: sb{b}; animation-delay: {delay:.2f}s; }}"
        )

    # Portrait grid (32x32, step 6.5, total ~208x208 -> centered in 256x264 card: x0=24, y0=28)
    grid_n = len(portrait)
    p_step = 208.0 / grid_n
    px0, py0 = 24.0, 28.0
    p_bg_rects: list[str] = []
    p_fg_rects: list[str] = []
    lvl_colors = {
        1: t["red_dim"],
        2: t["red_deep"],
        3: t["red_mid"],
        4: t["red"],
    }
    bg_sq = p_step - 1.4
    lvl_sizes = {1: bg_sq * 0.78, 2: bg_sq * 0.86, 3: bg_sq * 0.94, 4: bg_sq}

    for r in range(grid_n):
        for c in range(grid_n):
            cx = px0 + c * p_step
            cy = py0 + r * p_step
            p_bg_rects.append(
                f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{bg_sq:.1f}" height="{bg_sq:.1f}" rx="1.2" fill="{t["cell_off"]}"/>'
            )
            lvl = portrait[r][c]
            if lvl > 0:
                sz = lvl_sizes[lvl]
                off = (bg_sq - sz) / 2.0
                bucket = (r * 7 + c * 13 + lvl) % n_buckets
                p_fg_rects.append(
                    f'<rect class="sq b{bucket}" x="{cx + off:.1f}" y="{cy + off:.1f}" '
                    f'width="{sz:.1f}" height="{sz:.1f}" rx="1.2" fill="{lvl_colors[lvl]}"/>'
                )

    # Wordmark "AADEE" in 5x7 blocks (29 cols x 7 rows, step 16, size 14 -> 462 x 110)
    word = "AADEE"
    w_step = 16
    w_sz = 14
    wx0 = 272 + (558 - (29 * w_step - 2)) // 2  # 320
    wy0 = 56
    w_bg_rects: list[str] = []
    w_fg_rects: list[str] = []
    col_offset = 0
    for ch in word:
        glyph = PIXEL_FONT_5X7[ch]
        for r in range(7):
            for c in range(5):
                gx = wx0 + (col_offset + c) * w_step
                gy = wy0 + r * w_step
                w_bg_rects.append(
                    f'<rect x="{gx}" y="{gy}" width="{w_sz}" height="{w_sz}" rx="3" fill="{t["cell_off"]}"/>'
                )
                if glyph[r][c] == "1":
                    bucket = (r * 11 + (col_offset + c) * 5) % n_buckets
                    w_fg_rects.append(
                        f'<rect class="sq b{bucket}" x="{gx}" y="{gy}" width="{w_sz}" height="{w_sz}" rx="3" fill="{t["red"]}"/>'
                    )
        col_offset += 6

    glow_attr = ' filter="url(#glow)"' if theme_name == "dark" else ""

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="Aadee Kanchan profile header">
  {svg_header_defs(t)}
  <style>
    {"".join(kf_lines)}
  </style>
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  <!-- Left portrait card -->
  <rect x="0.5" y="0.5" width="255" height="{h - 1}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>
  <g>{"".join(p_bg_rects)}</g>
  <g{glow_attr}>{"".join(p_fg_rects)}</g>

  <!-- Right identity card -->
  <rect x="272.5" y="0.5" width="557" height="{h - 1}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>
  <g font-family="{FONT_STACK}">
    <rect x="298" y="24" width="8" height="8" rx="2" fill="{t["red"]}"/>
    <text x="312" y="32" font-size="11.5" fill="{t["muted"]}">whoami</text>
    <text x="804" y="32" font-size="11.5" fill="{t["muted"]}" text-anchor="end">aadee@bhopal</text>
  </g>
  <g>{"".join(w_bg_rects)}</g>
  <g{glow_attr}>{"".join(w_fg_rects)}</g>
  <g font-family="{FONT_STACK}">
    <text x="298" y="198" font-size="13.5" fill="{t["text"]}" font-weight="600">Software developer - AI/ML, computer vision and full-stack</text>
    <rect x="298" y="219" width="8" height="8" rx="2" fill="{t["red"]}"/>
    <text x="313" y="227" font-size="12.5" fill="{t["muted"]}">Bhopal, India</text>
    <text x="804" y="227" font-size="12" fill="{t["muted"]}" text-anchor="end">B.Tech CSE (AI &amp; ML) · LNCTE</text>
  </g>
</svg>
"""


def build_about_svg(theme_name: str, user: dict[str, Any], now_utc: dt.datetime) -> str:
    t = THEMES[theme_name]
    w, h = 830, 276

    repo_map = {
        r["name"]: r["defaultBranchRef"]["target"]
        for r in user["nonForkRepos"]["nodes"]
        if r.get("defaultBranchRef") and r["defaultBranchRef"].get("target")
    }

    def sha_date(repo_name: str, fallback_sha: str, fallback_date: str) -> tuple[str, str]:
        c = repo_map.get(repo_name)
        if not c:
            return fallback_sha, fallback_date
        return c["abbreviatedOid"], format_rel_date(c["committedDate"], now_utc)

    lc_sha, lc_date = sha_date("LeetCode_Problems-Solutions", "730d254", "today")
    rs_sha, rs_date = sha_date("RoadSense-AI", "bb869ae", "this week")
    uav_sha, uav_date = sha_date("Unmanned-Aerial-Vehicles-UAVs-Swarm-and-Simulation-System", "0eb8bd2", "Nov 2026")
    epam_sha, epam_date = sha_date("EPAM-Project-26", "8cf6848", "Aug 2026")
    c12_sha, c12_date = sha_date("Class12-CS-IP-Python-Project-Hospital-Management-System-", "bf1c487", "Jul 2024")
    init_sha = user.get("_init_sha", "d54cb9e")

    nodes = [
        (lc_sha, "(HEAD -> main)", "Java DSA (LeetCode); Vice-President of CODE.Ai", lc_date),
        (rs_sha, "", "built RoadSense AI road defect detection (YOLOv8, Flask, OpenCV)", rs_date),
        (uav_sha, "", "shipped UAV swarm simulator (Python, Ursina, NumPy, MAVLink, 28 tests)", uav_date),
        (epam_sha, "", "EPAM CoE 2026 training: Java DSA (Greedy, DP, Trees, Graphs)", epam_date),
        (c12_sha, "", "built Class 12 Hospital Management System (Python, MySQL)", c12_date),
        (init_sha, "", "init: B.Tech CSE (AI & ML), LNCTE Bhopal", "2024-2028"),
    ]

    # Build staggered row animations
    row_css = []
    for idx in range(len(nodes)):
        s_in = 4 + idx * 5
        e_in = s_in + 8
        row_css.append(
            f"@keyframes r{idx} {{"
            f"0%,{s_in}% {{ opacity: 0.08; transform: translateX(-6px); }}"
            f"{e_in}%,72% {{ opacity: 1; transform: translateX(0px); }}"
            f"86%,95% {{ opacity: 0.08; transform: translateX(0px); }}"
            f"100% {{ opacity: 0.08; transform: translateX(-6px); }}"
            f"}} .row{idx} {{ animation: r{idx} 11s ease-out infinite; }}"
        )

    # Vertical dashed track built from tiny squares
    spine_squares = []
    for sy in range(62, 240, 8):
        spine_squares.append(
            f'<rect x="33" y="{sy}" width="4" height="4" rx="1" fill="{t["red_dim"]}"/>'
        )

    rows_svg = []
    y0 = 64
    step_y = 35
    for idx, (sha, branch, msg, rdate) in enumerate(nodes):
        ry = y0 + idx * step_y
        is_head = idx == 0
        node_fill = t["red"] if is_head else t["red_mid"]
        glow = ' filter="url(#glow)"' if (is_head and theme_name == "dark") else ""
        msg_x = 122
        branch_svg = ""
        if branch:
            branch_svg = f'<text x="122" y="{ry}" font-size="12" fill="{t["red"]}" font-weight="700">{esc(branch)}</text>'
            msg_x = 228

        rows_svg.append(
            f'<g class="row{idx}" font-family="{FONT_STACK}">'
            f'<rect x="30" y="{ry - 9}" width="10" height="10" rx="2.5" fill="{node_fill}"{glow}/>'
            f'<text x="54" y="{ry}" font-size="12.5" fill="{t["red"] if is_head else t["red_mid"]}" font-weight="700">{esc(sha)}</text>'
            f"{branch_svg}"
            f'<text x="{msg_x}" y="{ry}" font-size="12.5" fill="{t["text"]}">{esc(msg)}</text>'
            f'<text x="808" y="{ry}" font-size="11.5" fill="{t["muted"]}" text-anchor="end">{esc(rdate)}</text>'
            f"</g>"
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="About Aadee Kanchan git log">
  {svg_header_defs(t)}
  <style>
    {"".join(row_css)}
  </style>
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  {section_label_svg(2, 16, "about", "git log --graph", t)}
  <rect x="0.5" y="28.5" width="{w - 1}" height="{h - 29}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>
  <g>{"".join(spine_squares)}</g>
  {"".join(rows_svg)}
</svg>
"""


def icon_glyph(name: str, red: str, fg: str) -> str:
    """Clean custom 24x24 vector glyphs in red & foreground color."""
    glyphs = {
        "Python": f'<path d="M12 3c-3 0-4 1.3-4 3v2h5v1H6c-2 0-3 1.4-3 4s1 4 3 4h2v-2.2c0-1.6 1.3-2.8 3-2.8h5c1.5 0 2.5-1 2.5-2.5V6c0-1.7-1.5-3-4.5-3z" fill="{red}"/><path d="M12 21c3 0 4-1.3 4-3v-2h-5v-1h7c2 0 3-1.4 3-4s-1-4-3-4h-2v2.2c0 1.6-1.3 2.8-3 2.8H8c-1.5 0-2.5 1-2.5 2.5V18c0 1.7 1.5 3 4.5 3z" fill="{fg}" opacity="0.88"/>',
        "Java": f'<path d="M8 14h8c1.5 0 2.5-1 2.5-2.2S17.5 9.5 16 9.5V14zM6 15h11a3 3 0 0 1-3 3H9a3 3 0 0 1-3-3z" fill="{fg}"/><path d="M5 20h13" stroke="{red}" stroke-width="2" stroke-linecap="round"/><path d="M10 7c0-1.5 2-2 2-3.5M14 7.5c0-1.2 1.5-1.7 1.5-3" stroke="{red}" stroke-width="1.8" stroke-linecap="round" fill="none"/>',
        "TypeScript": f'<rect x="3" y="3" width="18" height="18" rx="3" fill="{red}"/><path d="M7 10h6M10 10v8M17.5 11.5c-.6-.6-1.5-.8-2.3-.5-.9.3-1.2 1.3-.5 2l2 1.3c.9.6.7 2-.3 2.4-1 .4-2 .1-2.7-.6" stroke="{fg}" stroke-width="1.9" stroke-linecap="round" fill="none"/>',
        "JavaScript": f'<rect x="3" y="3" width="18" height="18" rx="3" fill="{fg}" opacity="0.9"/><path d="M10.5 10v5.8c0 1.3-.8 2-2 2-.8 0-1.4-.3-1.8-.9M17.5 11.5c-.6-.6-1.5-.8-2.3-.5-.9.3-1.2 1.3-.5 2l2 1.3c.9.6.7 2-.3 2.4-1 .4-2 .1-2.7-.6" stroke="{red}" stroke-width="1.9" stroke-linecap="round" fill="none"/>',
        "HTML": f'<path d="M5 4h14l-1.3 14.2L12 20l-5.7-1.8z" fill="none" stroke="{red}" stroke-width="2"/><path d="M8.5 9h7l-.3 3H9l.2 2.5 2.8.8 2.8-.8.2-1.5" fill="none" stroke="{fg}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
        "CSS": f'<path d="M5 4h14l-1.3 14.2L12 20l-5.7-1.8z" fill="none" stroke="{fg}" stroke-width="2"/><path d="M8.5 9h7l-.4 3.5H10l.2 2.2 1.8.6 1.8-.6.2-1.2" fill="none" stroke="{red}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
        "React": f'<circle cx="12" cy="12" r="2.2" fill="{red}"/><ellipse cx="12" cy="12" rx="9" ry="3.5" fill="none" stroke="{fg}" stroke-width="1.5"/><ellipse cx="12" cy="12" rx="9" ry="3.5" fill="none" stroke="{fg}" stroke-width="1.5" transform="rotate(60 12 12)"/><ellipse cx="12" cy="12" rx="9" ry="3.5" fill="none" stroke="{red}" stroke-width="1.5" transform="rotate(120 12 12)"/>',
        "FastAPI": f'<circle cx="12" cy="12" r="9" fill="{red}"/><path d="M13 6l-5 7h4l-1 5 5-7h-4z" fill="{fg}"/>',
        "Flask": f'<path d="M9 4h6M10 4v4.5L5.8 16.5A2 2 0 0 0 7.6 19.5h8.8a2 2 0 0 0 1.8-3L14 8.5V4" fill="none" stroke="{fg}" stroke-width="1.8" stroke-linejoin="round"/><path d="M7.5 15h9l1 1.7a1 1 0 0 1-.9 1.5H7.4a1 1 0 0 1-.9-1.5z" fill="{red}"/>',
        "YOLOv8": f'<rect x="4" y="4" width="16" height="16" rx="2" fill="none" stroke="{red}" stroke-width="1.8" stroke-dasharray="4 2"/><circle cx="12" cy="12" r="3.5" fill="none" stroke="{fg}" stroke-width="1.8"/><circle cx="12" cy="12" r="1.3" fill="{red}"/>',
        "OpenCV": f'<circle cx="12" cy="7.5" r="3.2" fill="none" stroke="{red}" stroke-width="2.2"/><circle cx="7.5" cy="15.5" r="3.2" fill="none" stroke="{fg}" stroke-width="2.2"/><circle cx="16.5" cy="15.5" r="3.2" fill="none" stroke="{red}" stroke-width="2.2"/>',
        "NumPy": f'<rect x="4" y="4" width="7" height="7" rx="1.5" fill="{red}"/><rect x="13" y="4" width="7" height="7" rx="1.5" fill="{fg}" opacity="0.85"/><rect x="4" y="13" width="7" height="7" rx="1.5" fill="{fg}" opacity="0.85"/><rect x="13" y="13" width="7" height="7" rx="1.5" fill="{red}"/>',
        "MySQL": f'<ellipse cx="12" cy="6.5" rx="7" ry="2.8" fill="none" stroke="{red}" stroke-width="1.8"/><path d="M5 6.5v11c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8v-11" fill="none" stroke="{fg}" stroke-width="1.8"/><path d="M5 12c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8" fill="none" stroke="{red}" stroke-width="1.6"/>',
        "PostgreSQL": f'<ellipse cx="12" cy="7" rx="6.5" ry="3" fill="{red}" opacity="0.9"/><path d="M5.5 7v9.5c0 1.7 2.9 3 6.5 3s6.5-1.3 6.5-3V7" fill="none" stroke="{fg}" stroke-width="1.8"/><circle cx="10" cy="12" r="1" fill="{fg}"/><circle cx="14" cy="12" r="1" fill="{fg}"/>',
        "Docker": f'<rect x="5" y="10" width="3" height="3" rx="0.6" fill="{red}"/><rect x="9" y="10" width="3" height="3" rx="0.6" fill="{red}"/><rect x="13" y="10" width="3" height="3" rx="0.6" fill="{red}"/><rect x="9" y="6" width="3" height="3" rx="0.6" fill="{fg}"/><path d="M3.5 14.5h15.5c-.5 3.5-3 5-7.5 5s-7.5-1.8-8-5z" fill="none" stroke="{fg}" stroke-width="1.8"/>',
        "Git": f'<circle cx="7" cy="6.5" r="2.2" fill="{red}"/><circle cx="7" cy="17.5" r="2.2" fill="{fg}"/><circle cx="17" cy="12" r="2.2" fill="{red}"/><path d="M7 8.7v6.6M9.2 7.2L15 11" stroke="{fg}" stroke-width="1.8" fill="none"/>',
    }
    return glyphs.get(name, f'<rect x="5" y="5" width="14" height="14" rx="3" fill="{red}"/>')


def build_stack_svg(theme_name: str, user: dict[str, Any]) -> str:
    t = THEMES[theme_name]
    w, h = 830, 256
    langs = set(user.get("_detected_langs", []))
    blob = user.get("_dep_blob", "")

    candidates = [
        ("Python", "Python" in langs),
        ("Java", "Java" in langs),
        ("TypeScript", "TypeScript" in langs),
        ("JavaScript", "JavaScript" in langs),
        ("HTML", "HTML" in langs),
        ("CSS", "CSS" in langs),
        ("React", '"react"' in blob),
        ("FastAPI", "fastapi" in blob),
        ("Flask", "flask" in blob),
        ("YOLOv8", "ultralytics" in blob),
        ("OpenCV", "opencv" in blob),
        ("NumPy", "numpy" in blob),
        ("MySQL", "mysql" in blob),
        ("PostgreSQL", "psycopg" in blob),
        ("Docker", "Dockerfile" in langs),
        ("Git", True),  # git-learn repository
    ]
    stack = [name for name, ok in candidates if ok][:16]
    count = len(stack)

    css_rules = []
    for i in range(count):
        s = 3 + i * 2.2
        e = s + 6
        css_rules.append(
            f"@keyframes t{i} {{"
            f"0%,{s:.1f}% {{ opacity: 0.08; transform: scale(0.92); }}"
            f"{e:.1f}%,74% {{ opacity: 1; transform: scale(1); }}"
            f"88%,96% {{ opacity: 0.08; transform: scale(0.92); }}"
            f"100% {{ opacity: 0.08; transform: scale(0.92); }}"
            f"}} .t{i} {{ transform-box: fill-box; transform-origin: center; animation: t{i} 10s ease-out infinite; }}"
        )

    tiles = []
    cols = 8
    tile_w, tile_h = 88, 84
    gap_x, gap_y = 12, 12
    x0 = 21
    y0 = 48

    for idx, name in enumerate(stack):
        r = idx // cols
        c = idx % cols
        tx = x0 + c * (tile_w + gap_x)
        ty = y0 + r * (tile_h + gap_y)
        gx = tx + (tile_w - 24) // 2
        gy = ty + 16
        tiles.append(
            f'<g class="t{idx}">'
            f'<rect x="{tx}" y="{ty}" width="{tile_w}" height="{tile_h}" rx="10" fill="{t["card_alt"]}" stroke="{t["border"]}"/>'
            f'<rect x="{tx + tile_w - 11}" y="{ty + 7}" width="4" height="4" rx="1" fill="{t["red"]}"/>'
            f'<g transform="translate({gx},{gy})">{icon_glyph(name, t["red"], t["glyph_fg"])}</g>'
            f'<text x="{tx + tile_w // 2}" y="{ty + 69}" font-family="{FONT_STACK}" font-size="11" fill="{t["text"]}" text-anchor="middle">{esc(name)}</text>'
            f"</g>"
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="Tech stack ({count} tools)">
  {svg_header_defs(t, include_glow=False)}
  <style>
    {"".join(css_rules)}
  </style>
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  {section_label_svg(2, 16, "stack", f"ls ~/stack | wc -l  # {count}", t)}
  <rect x="0.5" y="28.5" width="{w - 1}" height="{h - 29}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>
  {"".join(tiles)}
</svg>
"""


def hamilton_round(shares: list[tuple[str, float]], total_slots: int = 100) -> list[tuple[str, float, int]]:
    exact = [(name, pct, (pct / 100.0) * total_slots) for name, pct in shares]
    floors = [(name, pct, int(val), val - int(val)) for name, pct, val in exact]
    rem = total_slots - sum(f[2] for f in floors)
    order = sorted(range(len(floors)), key=lambda i: -floors[i][3])
    counts = [f[2] for f in floors]
    for i in order[:rem]:
        counts[i] += 1
    return [(floors[i][0], floors[i][1], counts[i]) for i in range(len(floors))]


def build_stats_svg(theme_name: str, user: dict[str, Any]) -> str:
    t = THEMES[theme_name]
    w, h = 830, 274
    cc = user["contributionsCollection"]
    commits = cc["totalCommitContributions"]
    prs = cc["totalPullRequestContributions"]
    issues = cc["totalIssueContributions"]
    all_repos = user["allRepos"]["nodes"]
    stars = sum(r["stargazerCount"] for r in all_repos)
    repos = user["allRepos"]["totalCount"]

    metrics = [
        ("commits", commits),
        ("PRs", prs),
        ("issues", issues),
        ("stars", stars),
        ("repos", repos),
    ]
    max_val = max([v for _, v in metrics] + [1])
    max_sq = 11

    bar_css = []
    for row in range(max_sq):
        s = 4 + row * 2.5
        e = s + 6
        bar_css.append(
            f"@keyframes bar{row} {{"
            f"0%,{s:.1f}% {{ opacity: 0.08; transform: scale(0.5); }}"
            f"{e:.1f}%,74% {{ opacity: 1; transform: scale(1); }}"
            f"88%,96% {{ opacity: 0.08; transform: scale(0.5); }}"
            f"100% {{ opacity: 0.08; transform: scale(0.5); }}"
            f"}} .br{row} {{ transform-box: fill-box; transform-origin: center; animation: bar{row} 10s ease-out infinite; }}"
        )

    bars_svg = []
    col_xs = [44, 114, 184, 254, 324]
    sq = 11
    step = 13
    bottom_y = 224

    for idx, (label, val) in enumerate(metrics):
        cx = col_xs[idx]
        if val == 0:
            filled = 0
        else:
            filled = max(1, round(((val / max_val) ** 0.5) * max_sq))
        # Background slots
        for row in range(max_sq):
            sy = bottom_y - row * step
            bars_svg.append(
                f'<rect x="{cx}" y="{sy}" width="{sq}" height="{sq}" rx="2.5" fill="{t["cell_off"]}"/>'
            )
            if row < filled:
                fill_c = t["red"] if row >= filled - 2 else (t["red_mid"] if row >= filled // 2 else t["red_deep"])
                bars_svg.append(
                    f'<rect class="br{row}" x="{cx}" y="{sy}" width="{sq}" height="{sq}" rx="2.5" fill="{fill_c}"/>'
                )
        bars_svg.append(
            f'<text x="{cx + 18}" y="76" font-family="{FONT_STACK}" font-size="14" font-weight="700" fill="{t["text"]}" text-anchor="middle">{val}</text>'
        )
        bars_svg.append(
            f'<text x="{cx + 18}" y="248" font-family="{FONT_STACK}" font-size="11.5" fill="{t["muted"]}" text-anchor="middle">{esc(label)}</text>'
        )

    # Widen each bar column to 3x11 squares (3x wide blocks) for bold LED look!
    bars_svg = []
    for idx, (label, val) in enumerate(metrics):
        cx = col_xs[idx]
        if val == 0:
            filled = 0
        else:
            filled = max(1, round(((val / max_val) ** 0.5) * max_sq))
        for row in range(max_sq):
            sy = bottom_y - row * step
            for sub in range(3):
                sx = cx + sub * 12
                bars_svg.append(
                    f'<rect x="{sx}" y="{sy}" width="10" height="10" rx="2" fill="{t["cell_off"]}"/>'
                )
                if row < filled:
                    fill_c = t["red"] if row >= filled - 2 else (t["red_mid"] if row >= filled // 2 else t["red_deep"])
                    bars_svg.append(
                        f'<rect class="br{row}" x="{sx}" y="{sy}" width="10" height="10" rx="2" fill="{fill_c}"/>'
                    )
        bars_svg.append(
            f'<text x="{cx + 17}" y="78" font-family="{FONT_STACK}" font-size="14" font-weight="700" fill="{t["text"]}" text-anchor="middle">{val}</text>'
        )
        bars_svg.append(
            f'<text x="{cx + 17}" y="249" font-family="{FONT_STACK}" font-size="11.5" fill="{t["muted"]}" text-anchor="middle">{esc(label)}</text>'
        )

    # Right card: Waffle grid of non-fork language bytes
    lang_bytes: dict[str, int] = {}
    for r in user["nonForkRepos"]["nodes"]:
        for edge in r["languages"]["edges"]:
            lname = edge["node"]["name"]
            lang_bytes[lname] = lang_bytes.get(lname, 0) + edge["size"]
    total_bytes = max(sum(lang_bytes.values()), 1)
    sorted_langs = sorted(lang_bytes.items(), key=lambda x: -x[1])
    top4 = sorted_langs[:4]
    other_bytes = sum(v for _, v in sorted_langs[4:])
    shares: list[tuple[str, float]] = [(k, v * 100.0 / total_bytes) for k, v in top4]
    if other_bytes > 0:
        shares.append(("Other", other_bytes * 100.0 / total_bytes))

    waffle_alloc = hamilton_round(shares, 100)
    swatch_colors = [t["red"], t["red_hi"], t["red_deep"], t["text"], t["muted"]]

    waffle_cells: list[str] = []
    for name_idx, (lname, pct, slots) in enumerate(waffle_alloc):
        waffle_cells.extend([swatch_colors[name_idx % len(swatch_colors)]] * slots)
    waffle_cells = (waffle_cells + [t["cell_off"]] * 100)[:100]

    waffle_css = []
    for diag in range(19):
        s = 4 + diag * 1.6
        e = s + 6
        waffle_css.append(
            f"@keyframes wf{diag} {{"
            f"0%,{s:.1f}% {{ opacity: 0.1; transform: scale(0.5); }}"
            f"{e:.1f}%,74% {{ opacity: 1; transform: scale(1); }}"
            f"88%,96% {{ opacity: 0.1; transform: scale(0.5); }}"
            f"100% {{ opacity: 0.1; transform: scale(0.5); }}"
            f"}} .wf{diag} {{ transform-box: fill-box; transform-origin: center; animation: wf{diag} 10s ease-out infinite; }}"
        )

    wx0, wy0 = 445, 78
    w_step = 15
    w_sz = 12
    waffle_svg = []
    for idx in range(100):
        r = idx // 10
        c = idx % 10
        sx = wx0 + c * w_step
        sy = wy0 + r * w_step
        waffle_svg.append(
            f'<rect x="{sx}" y="{sy}" width="{w_sz}" height="{w_sz}" rx="2.5" fill="{t["cell_off"]}"/>'
        )
        waffle_svg.append(
            f'<rect class="wf{r + c}" x="{sx}" y="{sy}" width="{w_sz}" height="{w_sz}" rx="2.5" fill="{waffle_cells[idx]}"/>'
        )

    legend_svg = []
    for idx, (lname, pct, _slots) in enumerate(waffle_alloc):
        ly = 92 + idx * 28
        col = swatch_colors[idx % len(swatch_colors)]
        legend_svg.append(
            f'<g font-family="{FONT_STACK}" font-size="12">'
            f'<rect x="614" y="{ly - 9}" width="10" height="10" rx="2.5" fill="{col}"/>'
            f'<text x="632" y="{ly}" fill="{t["text"]}">{esc(lname)}</text>'
            f'<text x="808" y="{ly}" fill="{t["muted"]}" text-anchor="end">{pct:.1f}%</text>'
            f"</g>"
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="GitHub activity stats and language breakdown">
  {svg_header_defs(t, include_glow=False)}
  <style>
    {"".join(bar_css)}
    {"".join(waffle_css)}
  </style>
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  {section_label_svg(2, 16, "stats", "gh api graphql --stats", t)}

  <!-- Left: Activity bar chart -->
  <rect x="0.5" y="28.5" width="406" height="{h - 29}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>
  <g font-family="{FONT_STACK}" font-size="12">
    <rect x="20" y="47" width="7" height="7" rx="1.5" fill="{t["red"]}"/>
    <text x="33" y="55" fill="{t["muted"]}">activity (last 12m + repos)</text>
  </g>
  {"".join(bars_svg)}

  <!-- Right: Languages waffle -->
  <rect x="423.5" y="28.5" width="406" height="{h - 29}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>
  <g font-family="{FONT_STACK}" font-size="12">
    <rect x="445" y="47" width="7" height="7" rx="1.5" fill="{t["red"]}"/>
    <text x="458" y="55" fill="{t["muted"]}">languages (non-fork bytes)</text>
  </g>
  {"".join(waffle_svg)}
  {"".join(legend_svg)}
</svg>
"""


def build_streak_svg(theme_name: str, user: dict[str, Any]) -> str:
    t = THEMES[theme_name]
    w, h = 830, 214
    weeks = user["contributionsCollection"]["contributionCalendar"]["weeks"]
    total, current_streak, longest_streak = compute_streaks(weeks)

    # Keep the most recent 52 weeks for crisp alignment
    weeks_52 = weeks[-52:]
    all_counts = [d["contributionCount"] for wk in weeks_52 for d in wk["contributionDays"]]
    max_c = max(all_counts + [1])

    def level_color(cnt: int) -> str:
        if cnt <= 0:
            return t["cell_off"]
        ratio = cnt / max_c
        if ratio <= 0.25:
            return t["red_dim"]
        if ratio <= 0.50:
            return t["red_deep"]
        if ratio <= 0.75:
            return t["red_mid"]
        return t["red"]

    # CSS column wave + sweeping highlight
    col_css = []
    for c in range(len(weeks_52)):
        s = 3 + c * 0.55
        e = s + 4.5
        col_css.append(
            f"@keyframes c{c} {{"
            f"0%,{s:.1f}% {{ opacity: 0.12; }}"
            f"{e:.1f}%,74% {{ opacity: 1; }}"
            f"88%,96% {{ opacity: 0.12; }}"
            f"100% {{ opacity: 0.12; }}"
            f"}} .wc{c} {{ animation: c{c} 11s ease-out infinite; }}"
        )

    col_css.append(
        "@keyframes sweep {"
        "0%,36% { transform: translateX(-30px); opacity: 0; }"
        "42% { opacity: 0.45; }"
        "68% { transform: translateX(570px); opacity: 0.45; }"
        "74%,100% { transform: translateX(580px); opacity: 0; }"
        "} .sweep-bar { animation: sweep 11s linear infinite; }"
    )

    gx0, gy0 = 46, 66
    step = 10.6
    sz = 8.4

    # Month labels (skip colliding label if next month starts within 2 columns)
    month_svg = []
    last_month = ""
    last_col = -10
    for c_idx, wk in enumerate(weeks_52):
        first_day = wk["contributionDays"][0]["date"]
        mon = dt.date.fromisoformat(first_day).strftime("%b")
        if mon != last_month and c_idx < len(weeks_52) - 1:
            if c_idx - last_col >= 3:
                mx = gx0 + c_idx * step
                month_svg.append(
                    f'<text x="{mx:.1f}" y="56" font-family="{FONT_STACK}" font-size="10" fill="{t["muted"]}">{mon}</text>'
                )
                last_col = c_idx
            last_month = mon

    # Weekday labels
    day_labels = [(1, "Mon"), (3, "Wed"), (5, "Fri")]
    wday_svg = [
        f'<text x="16" y="{gy0 + r * step + 7:.1f}" font-family="{FONT_STACK}" font-size="10" fill="{t["muted"]}">{lbl}</text>'
        for r, lbl in day_labels
    ]

    cells_svg = []
    for c_idx, wk in enumerate(weeks_52):
        cx = gx0 + c_idx * step
        for d in wk["contributionDays"]:
            r_idx = d["weekday"]
            cy = gy0 + r_idx * step
            col = level_color(d["contributionCount"])
            if d["contributionCount"] > 0:
                cells_svg.append(
                    f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{sz}" height="{sz}" rx="2" fill="{t["cell_off"]}"/>'
                    f'<rect class="wc{c_idx}" x="{cx:.1f}" y="{cy:.1f}" width="{sz}" height="{sz}" rx="2" fill="{col}"/>'
                )
            else:
                cells_svg.append(
                    f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{sz}" height="{sz}" rx="2" fill="{t["cell_off"]}"/>'
                )

    # Legend
    legend_colors = [t["cell_off"], t["red_dim"], t["red_deep"], t["red_mid"], t["red"]]
    leg_svg = [f'<text x="46" y="166" font-family="{FONT_STACK}" font-size="10" fill="{t["muted"]}">less</text>']
    for i, lc in enumerate(legend_colors):
        leg_svg.append(
            f'<rect x="{78 + i * 12}" y="158" width="8.5" height="8.5" rx="2" fill="{lc}"/>'
        )
    leg_svg.append(f'<text x="142" y="166" font-family="{FONT_STACK}" font-size="10" fill="{t["muted"]}">more</text>')

    date_start = weeks_52[0]["contributionDays"][0]["date"]
    date_end = weeks_52[-1]["contributionDays"][-1]["date"]

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="52-week contribution streak calendar">
  <defs>
    <clipPath id="hm-clip">
      <rect x="{gx0}" y="{gy0}" width="{len(weeks_52) * step:.0f}" height="{7 * step:.0f}" rx="2"/>
    </clipPath>
    <linearGradient id="sweep-grad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{t["red"]}" stop-opacity="0"/>
      <stop offset="50%" stop-color="{t["red"]}" stop-opacity="0.65"/>
      <stop offset="100%" stop-color="{t["red"]}" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <style>
    {"".join(col_css)}
  </style>
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  {section_label_svg(2, 16, "streak", "gh streak --52w", t)}
  <rect x="0.5" y="28.5" width="{w - 1}" height="{h - 29}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>

  {"".join(month_svg)}
  {"".join(wday_svg)}
  <g>{"".join(cells_svg)}</g>
  <g clip-path="url(#hm-clip)">
    <rect class="sweep-bar" x="{gx0}" y="{gy0 - 2}" width="32" height="{7 * step + 4:.0f}" fill="url(#sweep-grad)"/>
  </g>
  {"".join(leg_svg)}
  <text x="595" y="166" font-family="{FONT_STACK}" font-size="10" fill="{t["muted"]}" text-anchor="end">{date_start} .. {date_end}</text>

  <!-- Right metrics panel -->
  <line x1="614" y1="44" x2="614" y2="196" stroke="{t["border"]}" stroke-width="1"/>
  <g font-family="{FONT_STACK}">
    <rect x="632" y="53" width="7" height="7" rx="1.5" fill="{t["red"]}"/>
    <text x="645" y="60" font-size="11" fill="{t["muted"]}">last year total</text>
    <text x="632" y="84" font-size="22" font-weight="700" fill="{t["text"]}">{total}</text>

    <rect x="632" y="103" width="7" height="7" rx="1.5" fill="{t["red"]}"/>
    <text x="645" y="110" font-size="11" fill="{t["muted"]}">current streak</text>
    <text x="632" y="134" font-size="22" font-weight="700" fill="{t["red"]}">{current_streak}d</text>

    <rect x="632" y="153" width="7" height="7" rx="1.5" fill="{t["red"]}"/>
    <text x="645" y="160" font-size="11" fill="{t["muted"]}">longest streak</text>
    <text x="632" y="184" font-size="22" font-weight="700" fill="{t["text"]}">{longest_streak}d</text>
  </g>
</svg>
"""


def wrap_text(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    # Try splitting on '-' for long repo names cleanly
    if " " not in text and "-" in text:
        parts = text.split("-")
        lines: list[str] = []
        cur = ""
        for p in parts:
            cand = f"{cur}-{p}" if cur else p
            if len(cand) <= max_chars:
                cur = cand
            else:
                if cur:
                    lines.append(cur + "-")
                cur = p
        if cur:
            lines.append(cur)
        return lines[:2]
    words = text.split()
    lines = []
    cur = ""
    for w_word in words:
        cand = f"{cur} {w_word}".strip()
        if len(cand) <= max_chars:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w_word
    if cur:
        lines.append(cur)
    return lines[:2]


def build_projects_label_svg(theme_name: str) -> str:
    t = THEMES[theme_name]
    w, h = 830, 26
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="Featured projects">
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  {section_label_svg(2, 17, "projects", "gh repos list --pinned", t)}
</svg>
"""


def build_project_card_svg(theme_name: str, idx: int, proj: dict[str, Any], repo_node: dict[str, Any] | None) -> str:
    t = THEMES[theme_name]
    w, h = 404, 168
    repo_name = proj["repo"]
    stars = repo_node["stargazerCount"] if repo_node else 0
    lang = (repo_node.get("primaryLanguage") or {}).get("name") if repo_node else proj["lang"]
    url = repo_node["url"] if repo_node else f"https://github.com/{USERNAME}/{repo_name}"
    visibility = "Private" if (repo_node and repo_node.get("isPrivate")) else "Public"
    chips = proj["chips"]

    name_lines = wrap_text(repo_name, 36)
    desc_lines = wrap_text(proj["desc"], 48)

    # Top corner animated indicator squares (5 squares)
    sq_css = []
    for k in range(5):
        s = 4 + (idx * 3 + k) * 2.5
        e = s + 6
        sq_css.append(
            f"@keyframes p{idx}_{k} {{"
            f"0%,{s:.1f}% {{ opacity: 0.15; }}"
            f"{e:.1f}%,74% {{ opacity: 1; }}"
            f"88%,96% {{ opacity: 0.15; }}"
            f"100% {{ opacity: 0.15; }}"
            f"}} .ps{k} {{ animation: p{idx}_{k} 10s ease-out infinite; }}"
        )

    name_svg = []
    for li, line in enumerate(name_lines):
        name_svg.append(
            f'<text x="18" y="{33 + li * 16}" font-size="13" font-weight="700" fill="{t["red"]}">{esc(line)}</text>'
        )

    desc_y = 38 + len(name_lines) * 16 + 6
    desc_svg = []
    for li, line in enumerate(desc_lines):
        desc_svg.append(
            f'<text x="18" y="{desc_y + li * 16}" font-size="11.5" fill="{t["text"]}">{esc(line)}</text>'
        )

    chips_svg = []
    cx = 18
    cy = 112
    for chip in chips:
        cw = len(chip) * 7 + 16
        chips_svg.append(
            f'<rect x="{cx}" y="{cy}" width="{cw}" height="20" rx="6" fill="{t["pill_bg"]}" stroke="{t["pill_border"]}"/>'
            f'<text x="{cx + cw / 2:.1f}" y="{cy + 13.5}" font-size="10.5" fill="{t["text"]}" text-anchor="middle">{esc(chip)}</text>'
        )
        cx += cw + 6

    bar_squares = []
    for k in range(5):
        bar_squares.append(
            f'<rect x="{330 + k * 12}" y="142" width="8" height="8" rx="2" fill="{t["cell_off"]}"/>'
            f'<rect class="ps{k}" x="{330 + k * 12}" y="142" width="8" height="8" rx="2" fill="{t["red"] if k >= 3 else t["red_mid"]}"/>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{esc(repo_name)} project card">
  <style>
    {"".join(sq_css)}
  </style>
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  <a href="{esc(url)}" target="_blank">
    <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>
    <g font-family="{FONT_STACK}">
      {"".join(name_svg)}
      <rect x="334" y="19" width="56" height="20" rx="10" fill="{t["pill_bg"]}" stroke="{t["pill_border"]}"/>
      <text x="362" y="32.5" font-size="10.5" fill="{t["muted"]}" text-anchor="middle">{visibility}</text>
      {"".join(desc_svg)}
      {"".join(chips_svg)}
      <rect x="18" y="142" width="8" height="8" rx="2" fill="{t["red"]}"/>
      <text x="32" y="150" font-size="11" fill="{t["muted"]}">{esc(lang or "Code")} · ★ {stars}</text>
    </g>
    <g>{"".join(bar_squares)}</g>
  </a>
</svg>
"""


def build_button_svg(theme_name: str, label: str, icon_type: str, href: str) -> str:
    t = THEMES[theme_name]
    w, h = 160, 40
    if icon_type == "github":
        icon = f'<path d="M12 4a8 8 0 0 0-2.5 15.6c.4.1.5-.2.5-.4v-1.4c-2.2.5-2.7-1-2.7-1-.4-.9-.9-1.2-.9-1.2-.7-.5.1-.5.1-.5.8.1 1.2.8 1.2.8.7 1.2 1.9.9 2.3.7.1-.5.3-.9.5-1.1-1.8-.2-3.6-.9-3.6-4 0-.9.3-1.6.8-2.2-.1-.2-.4-1 .1-2.1 0 0 .7-.2 2.2.8a7.6 7.6 0 0 1 4 0c1.5-1 2.2-.8 2.2-.8.5 1.1.2 1.9.1 2.1.5.6.8 1.3.8 2.2 0 3.1-1.9 3.8-3.7 4 .3.3.6.8.6 1.5v2.2c0 .2.1.5.6.4A8 8 0 0 0 12 4z" fill="{t["text"]}"/>'
    elif icon_type == "linkedin":
        icon = f'<rect x="4" y="4" width="16" height="16" rx="3" fill="none" stroke="{t["red"]}" stroke-width="1.8"/><circle cx="8.5" cy="9" r="1.1" fill="{t["text"]}"/><path d="M8.5 11.5v5M12 16.5v-5m0 1.8c.5-1.3 3.5-1.5 3.5.7v2.5" stroke="{t["text"]}" stroke-width="1.7" stroke-linecap="round" fill="none"/>'
    else:
        icon = f'<rect x="4" y="6" width="16" height="12" rx="2.2" fill="none" stroke="{t["red"]}" stroke-width="1.8"/><path d="M4.5 7l7.5 6 7.5-6" fill="none" stroke="{t["text"]}" stroke-width="1.6" stroke-linejoin="round"/>'

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{esc(label)}">
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  <a href="{esc(href)}" target="_blank">
    <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="10" fill="{t["card"]}" stroke="{t["border"]}"/>
    <g transform="translate(18,8)">{icon}</g>
    <text x="52" y="24.5" font-family="{FONT_STACK}" font-size="12.5" font-weight="600" fill="{t["text"]}">{esc(label)}</text>
    <rect x="140" y="17" width="6" height="6" rx="1.5" fill="{t["red"]}"/>
  </a>
</svg>
"""


def build_footer_svg(theme_name: str, total_contributions: int) -> str:
    t = THEMES[theme_name]
    w, h = 830, 108
    n_squares = 48
    sq_css = []
    for k in range(n_squares):
        s = 4 + k * 0.9
        e = s + 2.5
        sq_css.append(
            f"@keyframes pb{k} {{"
            f"0%,{s:.1f}% {{ opacity: 0.08; }}"
            f"{e:.1f}%,75% {{ opacity: 1; }}"
            f"88%,96% {{ opacity: 0.08; }}"
            f"100% {{ opacity: 0.08; }}"
            f"}} .pb{k} {{ animation: pb{k} 10s linear infinite; }}"
        )

    bar_x0 = 22
    bar_step = 16.4
    squares = []
    for k in range(n_squares):
        sx = bar_x0 + k * bar_step
        col = t["red"] if k >= n_squares - 8 else (t["red_mid"] if k >= n_squares // 2 else t["red_deep"])
        squares.append(
            f'<rect x="{sx:.1f}" y="72" width="12" height="12" rx="2.5" fill="{t["cell_off"]}"/>'
            f'<rect class="pb{k}" x="{sx:.1f}" y="72" width="12" height="12" rx="2.5" fill="{col}"/>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="git push origin main terminal footer">
  <style>
    {"".join(sq_css)}
  </style>
  <rect width="{w}" height="{h}" fill="{t["bg"]}"/>
  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="12" fill="{t["card"]}" stroke="{t["border"]}"/>
  <g font-family="{FONT_STACK}" font-size="12.5">
    <rect x="22" y="23" width="8" height="8" rx="2" fill="{t["red"]}"/>
    <text x="38" y="31" fill="{t["red"]}" font-weight="700">$</text>
    <text x="52" y="31" fill="{t["text"]}">git push origin main</text>
    <text x="22" y="54" fill="{t["muted"]}">Writing objects: 100% ({total_contributions}/{total_contributions}), done.</text>
    <text x="808" y="54" fill="{t["red"]}" text-anchor="end" font-weight="700">100%</text>
  </g>
  <g>{"".join(squares)}</g>
</svg>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate GitHub profile SVGs for AadeeKanchan")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if API or avatar fetch fails")
    args = parser.parse_args()

    token = get_github_token()
    if not token:
        msg = "No GITHUB_TOKEN / GH_TOKEN / gh CLI token available."
        if args.strict:
            print(f"ERROR: {msg}", file=sys.stderr)
            return 1
        print(f"WARN: {msg} Keeping existing assets.", file=sys.stderr)
        return 0

    try:
        user = fetch_github_data(token)
        portrait = fetch_avatar_matrix(32)
    except Exception as exc:
        if args.strict:
            print(f"ERROR: Failed fetching GitHub data: {exc}", file=sys.stderr)
            return 1
        print(f"WARN: API/avatar fetch failed ({exc}). Keeping existing SVGs.", file=sys.stderr)
        return 0

    now_utc = dt.datetime.now(dt.timezone.utc)
    total_contributions = user["contributionsCollection"]["contributionCalendar"]["totalContributions"]
    nonfork_map = {r["name"]: r for r in user["nonForkRepos"]["nodes"]}

    outputs: dict[str, str] = {}
    for theme_name in ("dark", "light"):
        outputs[f"01-header-{theme_name}.svg"] = build_header_svg(theme_name, portrait)
        outputs[f"02-about-{theme_name}.svg"] = build_about_svg(theme_name, user, now_utc)
        outputs[f"03-stack-{theme_name}.svg"] = build_stack_svg(theme_name, user)
        outputs[f"04-stats-{theme_name}.svg"] = build_stats_svg(theme_name, user)
        outputs[f"05-streak-{theme_name}.svg"] = build_streak_svg(theme_name, user)
        outputs[f"06-projects-label-{theme_name}.svg"] = build_projects_label_svg(theme_name)
        for idx, proj in enumerate(FEATURED_PROJECTS, start=1):
            outputs[f"06-project-{idx}-{theme_name}.svg"] = build_project_card_svg(
                theme_name, idx, proj, nonfork_map.get(proj["repo"])
            )
        outputs[f"07-btn-github-{theme_name}.svg"] = build_button_svg(
            theme_name, "GitHub", "github", f"https://github.com/{USERNAME}"
        )
        outputs[f"07-btn-linkedin-{theme_name}.svg"] = build_button_svg(
            theme_name, "LinkedIn", "linkedin", "https://www.linkedin.com/in/aadee-kanchan"
        )
        outputs[f"07-btn-email-{theme_name}.svg"] = build_button_svg(
            theme_name, "Email", "email", "mailto:aadeekanchan@gmail.com"
        )
        outputs[f"07-footer-{theme_name}.svg"] = build_footer_svg(theme_name, total_contributions)

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    for fname, content in outputs.items():
        size_kb = len(content.encode("utf-8")) / 1024.0
        if size_kb > 300:
            raise RuntimeError(f"{fname} exceeds 300 KB ({size_kb:.1f} KB)")
        (ASSETS_DIR / fname).write_text(content, encoding="utf-8")
        print(f"Wrote {fname} ({size_kb:.1f} KB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
