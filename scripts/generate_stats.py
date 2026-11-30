#!/usr/bin/env python3
"""Genera las tarjetas SVG del perfil (stats, lenguajes y racha).

Solo habla con api.github.com y usa la biblioteca estandar: no depende de
servicios ni acciones de terceros. El token llega por la variable GH_TOKEN.
Con un token de permiso `read:user` la API incluye la actividad privada en el
calendario de contribuciones (si el ajuste "Private contributions" esta activo).

Uso: GH_TOKEN=... python3 scripts/generate_stats.py <usuario> <directorio_salida>
"""
import datetime as dt
import json
import os
import sys
import urllib.request
from xml.sax.saxutils import escape

API = "https://api.github.com/graphql"

# Tema tokyonight (mismos colores que las tarjetas anteriores).
BG, TITLE, TEXT, ICON, MUTED = "#1a1b27", "#70a5fd", "#38bdae", "#bf91f3", "#a9b1d6"
FONT = "Segoe UI, Ubuntu, Helvetica, Arial, sans-serif"
TOP_LANGS = 6

QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    name
    followers { totalCount }
    pullRequests { totalCount }
    issues { totalCount }
    repositories(ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC, first: 100) {
      totalCount
      nodes {
        stargazerCount
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      restrictedContributionsCount
      totalPullRequestReviewContributions
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def fetch(login: str, token: str) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    variables = {
        "login": login,
        "from": (now - dt.timedelta(days=364)).strftime("%Y-%m-%dT00:00:00Z"),
        "to": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    req = urllib.request.Request(
        API,
        data=json.dumps({"query": QUERY, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "profile-stats-generator"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.load(resp)
    if payload.get("errors") or not payload.get("data", {}).get("user"):
        raise SystemExit(f"GraphQL error: {payload.get('errors')}")
    return payload["data"]["user"]


def streaks(days: list) -> tuple:
    """Racha actual y mas larga (dias consecutivos con al menos una contribucion)."""
    days = sorted(days, key=lambda d: d["date"])
    longest = run = 0
    for d in days:
        run = run + 1 if d["contributionCount"] > 0 else 0
        longest = max(longest, run)
    current, idx = 0, len(days) - 1
    if idx >= 0 and days[idx]["contributionCount"] == 0:
        idx -= 1  # hoy aun puede no tener actividad: no corta la racha
    while idx >= 0 and days[idx]["contributionCount"] > 0:
        current += 1
        idx -= 1
    return current, longest


def card(width: int, height: int, title: str, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">'
        f'<rect width="{width}" height="{height}" rx="10" fill="{BG}"/>'
        f'<text x="25" y="35" font-family="{FONT}" font-size="18" font-weight="600" '
        f'fill="{TITLE}">{escape(title)}</text>{body}</svg>\n'
    )


def stats_card(user: dict) -> str:
    cc = user["contributionsCollection"]
    stars = sum(r["stargazerCount"] for r in user["repositories"]["nodes"])
    rows = [
        ("Contribuciones (12 meses)", cc["contributionCalendar"]["totalContributions"]),
        ("Commits (12 meses)", cc["totalCommitContributions"] + cc["restrictedContributionsCount"]),
        ("Pull requests", user["pullRequests"]["totalCount"]),
        ("Issues", user["issues"]["totalCount"]),
        ("Revisiones de codigo (12 meses)", cc["totalPullRequestReviewContributions"]),
        ("Estrellas en repos publicos", stars),
        ("Repositorios publicos", user["repositories"]["totalCount"]),
    ]
    body = "".join(
        f'<text x="25" y="{68 + i * 22}" font-family="{FONT}" font-size="13" fill="{TEXT}">'
        f'{escape(label)}</text>'
        f'<text x="395" y="{68 + i * 22}" text-anchor="end" font-family="{FONT}" font-size="13" '
        f'font-weight="700" fill="{MUTED}">{value:,}</text>'
        for i, (label, value) in enumerate(rows)
    )
    return card(420, 68 + len(rows) * 22 + 6, f"Estadisticas de {user['name'] or 'GitHub'}", body)


def langs_card(user: dict) -> str:
    totals, colors = {}, {}
    for repo in user["repositories"]["nodes"]:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            totals[name] = totals.get(name, 0) + edge["size"]
            colors[name] = edge["node"]["color"] or "#8b949e"
    top = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:TOP_LANGS]
    whole = sum(size for _, size in top) or 1
    body, x = "", 25.0
    for name, size in top:  # barra apilada
        w = 370 * size / whole
        body += f'<rect x="{x:.1f}" y="52" width="{w:.1f}" height="10" fill="{colors[name]}"/>'
        x += w
    for i, (name, size) in enumerate(top):  # leyenda en dos columnas
        cx, cy = 25 + (i % 2) * 190, 90 + (i // 2) * 24
        body += (f'<circle cx="{cx + 5}" cy="{cy - 4}" r="5" fill="{colors[name]}"/>'
                 f'<text x="{cx + 16}" y="{cy}" font-family="{FONT}" font-size="12" fill="{TEXT}">'
                 f'{escape(name)} {100 * size / whole:.1f}%</text>')
    return card(420, 90 + ((len(top) + 1) // 2) * 24 + 8, "Lenguajes mas usados", body)


def streak_card(user: dict) -> str:
    cal = user["contributionsCollection"]["contributionCalendar"]
    current, longest = streaks([d for w in cal["weeks"] for d in w["contributionDays"]])
    cols = [(cal["totalContributions"], "Contribuciones (12 meses)"),
            (current, "Racha actual (dias)"), (longest, "Racha mas larga (dias)")]
    body = "".join(
        f'<text x="{70 + i * 140}" y="85" text-anchor="middle" font-family="{FONT}" font-size="28" '
        f'font-weight="700" fill="{ICON}">{value:,}</text>'
        f'<text x="{70 + i * 140}" y="110" text-anchor="middle" font-family="{FONT}" font-size="11" '
        f'fill="{TEXT}">{escape(label)}</text>'
        for i, (value, label) in enumerate(cols)
    )
    return card(420, 135, "Racha de contribuciones", body)


def main() -> None:
    login, out = sys.argv[1], sys.argv[2]
    token = os.environ.get("GH_TOKEN")
    if not token:
        raise SystemExit("Falta GH_TOKEN")
    user = fetch(login, token)
    os.makedirs(out, exist_ok=True)
    for name, svg in (("stats.svg", stats_card(user)), ("top-langs.svg", langs_card(user)),
                      ("streak.svg", streak_card(user))):
        if "<svg" not in svg or "went wrong" in svg:
            raise SystemExit(f"{name} invalido")
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            fh.write(svg)
        print("ok", name)


if __name__ == "__main__":
    main()
