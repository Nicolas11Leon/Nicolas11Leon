#!/usr/bin/env python3
"""Genera las tarjetas SVG del perfil (stats, lenguajes y racha).

Solo usa la biblioteca estandar y habla unicamente con api.github.com: no
depende de servicios ni acciones de terceros. El diseno (tema tokyonight) vive
en scripts/templates/*.svg.tmpl; este script solo rellena los datos.
El token llega por GH_TOKEN. Con permiso `read:user` el calendario incluye la
actividad privada (si "Private contributions" esta activo en el perfil).

Uso: GH_TOKEN=... python3 scripts/generate_stats.py <usuario> <directorio_salida>
"""
import datetime as dt
import json
import os
import pathlib
import sys
import urllib.request
from xml.sax.saxutils import escape

API = "https://api.github.com/graphql"
TEMPLATES = pathlib.Path(__file__).parent / "templates"
TOP_LANGS = 6
BAR_WIDTH = 370  # ancho de la barra de lenguajes en la plantilla

# Mediana y peso de cada metrica en el calculo del rango (algoritmo de
# github-readme-stats): rango = 1 - sum(peso_i * cdf(valor_i / mediana_i)) / sum(pesos).
COMMITS_MEDIAN, COMMITS_W = 250, 2
PRS_MEDIAN, PRS_W = 50, 3
ISSUES_MEDIAN, ISSUES_W = 25, 1
REVIEWS_MEDIAN, REVIEWS_W = 2, 1
STARS_MEDIAN, STARS_W = 50, 4
FOLLOWERS_MEDIAN, FOLLOWERS_W = 10, 1
THRESHOLDS = (1, 12.5, 25, 37.5, 50, 62.5, 75, 87.5, 100)
LEVELS = ("S", "A+", "A", "A-", "B+", "B", "B-", "C+", "C")
RANK_CIRCLE_LENGTH = 251.32741228718345  # 2*pi*r con r = 40 (circulo de la plantilla)

DAYS = "date contributionCount"
PROFILE_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    name login createdAt
    followers { totalCount }
    pullRequests { totalCount }
    issues { totalCount }
    repositoriesContributedTo(first: 1, contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]) { totalCount }
    repositories(ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC, first: 100) {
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
      contributionYears
    }
  }
}
"""


def token_sees_private(token: str) -> bool:
    """True si el token puede leer repos privados (permiso `repo` de un token classic).

    Sin ese permiso, los totales de PRs e issues solo cuentan repos publicos y son
    una cota inferior; la tarjeta lo marca con un "+". Los tokens de Actions no
    exponen sus permisos en x-oauth-scopes, asi que cuentan como "sin acceso".
    """
    req = urllib.request.Request("https://api.github.com/rate_limit",
                                 headers={"Authorization": f"bearer {token}",
                                          "User-Agent": "profile-stats-generator"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        scopes = [x.strip() for x in resp.headers.get("x-oauth-scopes", "").split(",")]
    return "repo" in scopes


def graphql(query: str, variables: dict, token: str) -> dict:
    req = urllib.request.Request(
        API, data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "profile-stats-generator"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.load(resp)
    if payload.get("errors") or not payload.get("data", {}).get("user"):
        raise SystemExit(f"GraphQL error: {payload.get('errors')}")
    return payload["data"]["user"]


def fetch_days(login: str, years: list, token: str) -> list:
    """Todos los dias con contribuciones, un calendario por anio (limite de la API)."""
    fields = "".join(
        f'y{y}: contributionsCollection(from: "{y}-01-01T00:00:00Z", to: "{y}-12-31T23:59:59Z") '
        f"{{ contributionCalendar {{ weeks {{ contributionDays {{ {DAYS} }} }} }} }}\n"
        for y in years)
    user = graphql("query($login: String!) { user(login: $login) { " + fields + " } }",
                   {"login": login}, token)
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    days = [d for y in years for w in user[f"y{y}"]["contributionCalendar"]["weeks"]
            for d in w["contributionDays"] if d["date"] <= today]  # sin dias futuros
    return sorted(days, key=lambda d: d["date"])


def streaks(days: list) -> tuple:
    """((racha_actual, inicio, fin), (racha_maxima, inicio, fin)) en dias consecutivos."""
    best, run_start, run = (0, None, None), None, 0
    for i, d in enumerate(days):
        if d["contributionCount"] > 0:
            run_start = run_start or d["date"]
            run += 1
            if run > best[0]:
                best = (run, run_start, d["date"])
        else:
            run_start, run = None, 0
    i = len(days) - 1
    if i >= 0 and days[i]["contributionCount"] == 0:
        i -= 1  # hoy aun puede no tener actividad: no corta la racha
    end = days[i]["date"] if i >= 0 else None
    cur = 0
    while i >= 0 and days[i]["contributionCount"] > 0:
        cur += 1
        i -= 1
    start = days[i + 1]["date"] if cur else None
    return (cur, start, end), best


def rank(commits, prs, issues, reviews, stars, followers) -> tuple:
    """Devuelve (nivel, percentil). Menor percentil = mejor rango."""
    expo = lambda x: 1 - 2 ** -x          # CDF exponencial de mediana 1
    lognorm = lambda x: x / (1 + x)        # aproximacion de la CDF log-normal
    total_w = COMMITS_W + PRS_W + ISSUES_W + REVIEWS_W + STARS_W + FOLLOWERS_W
    score = (COMMITS_W * expo(commits / COMMITS_MEDIAN) + PRS_W * expo(prs / PRS_MEDIAN)
             + ISSUES_W * expo(issues / ISSUES_MEDIAN) + REVIEWS_W * expo(reviews / REVIEWS_MEDIAN)
             + STARS_W * lognorm(stars / STARS_MEDIAN)
             + FOLLOWERS_W * lognorm(followers / FOLLOWERS_MEDIAN)) / total_w
    percentile = (1 - score) * 100
    level = next(lv for lv, th in zip(LEVELS, THRESHOLDS) if percentile <= th)
    return level, percentile


def fill(name: str, values: dict) -> str:
    svg = (TEMPLATES / f"{name}.svg.tmpl").read_text(encoding="utf-8")
    for key, value in values.items():
        svg = svg.replace("{{" + key + "}}", str(value))
    if "{{" in svg or "<svg" not in svg or "went wrong" in svg:
        raise SystemExit(f"{name}: plantilla sin rellenar o SVG invalido")
    return svg


def fmt_date(iso: str, today: dt.date) -> str:
    d = dt.date.fromisoformat(iso)
    base = f"{d.strftime('%b')} {d.day}"
    return base if d.year == today.year else f"{base}, {d.year}"


def stats_card(user: dict, commits: int, reviews: int, exact: bool) -> str:
    stars = sum(r["stargazerCount"] for r in user["repositories"]["nodes"])
    prs, issues = user["pullRequests"]["totalCount"], user["issues"]["totalCount"]
    contribs = user["repositoriesContributedTo"]["totalCount"]
    level, percentile = rank(commits, prs, issues, reviews, stars, user["followers"]["totalCount"])
    name = escape(user["name"] or user["login"])
    mark = "" if exact else "+"  # cota inferior: no incluye repos privados
    return fill("stats", {
        "NAME": name, "RANK": level, "OFFSET": f"{percentile / 100 * RANK_CIRCLE_LENGTH:.4f}",
        "STARS": stars, "COMMITS": commits, "PRS": f"{prs}{mark}", "ISSUES": f"{issues}{mark}",
        "CONTRIBS": f"{contribs}{mark}",
        "DESC": f"Total Stars Earned: {stars}, Total Commits (last year): {commits}, "
                f"Total PRs: {prs}{mark}, Total Issues: {issues}{mark}, Contributed to: {contribs}{mark}"})


def langs_card(user: dict) -> str:
    totals, colors = {}, {}
    for repo in user["repositories"]["nodes"]:
        for edge in repo["languages"]["edges"]:
            lang = edge["node"]["name"]
            totals[lang] = totals.get(lang, 0) + edge["size"]
            colors[lang] = edge["node"]["color"] or "#858585"
    top = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:TOP_LANGS]
    whole = sum(size for _, size in top) or 1
    bars, x = "", 0.0
    for lang, size in top:
        w = BAR_WIDTH * size / whole
        bars += (f'\n  <rect\n    mask="url(#rect-mask)"\n    data-testid="lang-progress"\n    x="{x:.2f}"\n'
                 f'    y="0"\n    width="{w:.2f}"\n    height="8"\n    fill="{colors[lang]}"\n  />\n')
        x += w
    rows = (TOP_LANGS + 1) // 2  # leyenda en dos columnas, rellenando primero la izquierda
    legend = ""
    for col in range(2):
        legend += f'<g transform="translate({col * 150}, 0)">'
        for r, (lang, size) in enumerate(top[col * rows:(col + 1) * rows]):
            delay = 450 + (col * rows + r) * 150
            legend += (f'<g transform="translate(0, {r * 25})">\n    <g class="stagger" style="animation-delay: {delay}ms">\n'
                       f'<circle cx="5" cy="6" r="5" fill="{colors[lang]}" />\n'
                       f"<text data-testid=\"lang-name\" x=\"15\" y=\"10\" class='lang-name'>\n"
                       f"  {escape(lang)} {100 * size / whole:.2f}%\n</text>\n    </g>\n  </g>")
        legend += "</g>"
    return fill("top-langs", {"BARS": bars, "LEGEND": legend})


def streak_card(user: dict, days: list) -> str:
    today = dt.datetime.now(dt.timezone.utc).date()
    (cur, cs, ce), (best, bs, be) = streaks(days)
    span = lambda a, b: f"{fmt_date(a, today)} - {fmt_date(b, today)}" if a else "-"
    return fill("streak", {
        "TOTAL": f"{sum(d['contributionCount'] for d in days):,}",
        "TOTAL_RANGE": f"{fmt_date(user['createdAt'][:10], today)} - Present",
        "CUR": cur, "CUR_RANGE": span(cs, ce), "LONG": best, "LONG_RANGE": span(bs, be)})


def main() -> None:
    login, out = sys.argv[1], pathlib.Path(sys.argv[2])
    token = os.environ.get("GH_TOKEN")
    if not token:
        raise SystemExit("Falta GH_TOKEN")
    now = dt.datetime.now(dt.timezone.utc)
    user = graphql(PROFILE_QUERY, {
        "login": login, "from": (now - dt.timedelta(days=364)).strftime("%Y-%m-%dT00:00:00Z"),
        "to": now.strftime("%Y-%m-%dT%H:%M:%SZ")}, token)
    cc = user["contributionsCollection"]
    days = fetch_days(login, cc["contributionYears"], token)
    out.mkdir(parents=True, exist_ok=True)
    cards = {
        "stats.svg": stats_card(user, cc["totalCommitContributions"] + cc["restrictedContributionsCount"],
                                cc["totalPullRequestReviewContributions"], token_sees_private(token)),
        "top-langs.svg": langs_card(user),
        "streak.svg": streak_card(user, days),
    }
    for filename, svg in cards.items():
        (out / filename).write_text(svg, encoding="utf-8")
        print("ok", filename)


if __name__ == "__main__":
    main()
