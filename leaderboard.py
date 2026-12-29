"""Draws the full leaderboard for Discord: a set of wide cards that stack in one message.

    cards(games, pictures, "month", "2026-12")    one month so far, or a finished one
    cards(games, pictures, "winner", "2026-12")   the post once a month's last week is over
    cards(games, pictures, "week", "2026-12-27")  the week that ends on that Sunday, or "weekwinner"
    cards(games, pictures, "alltime")             everything, with the monthly winners

`games` is every game from wordle.tally() and `pictures` comes from wordle.pictures_for(). Pass the
week_points setting as `awards`.
pngs(cards) draws them, and layout(cards) is the Discord message that shows them. Discord shrinks
tall pictures until nobody can read them, so the board is several wide cards, not one tall one.

    python leaderboard.py       save sample cards from made-up players in leaderboard_demo/
"""
import base64
import datetime as dt
import math
import random
from html import escape
from typing import NamedTuple

import wordle

WIDTH, TALLEST = 1000, 625          # 16:10, the tallest shape Discord shows at full width
ROW, ROWS_PER_CARD, MOST_CARDS = 68, 8, 8
SHARPNESS = 1.5                     # picture pixels per page pixel, for sharp phones and zooming in
INK, CREAM, MUTED = "#1B2145", "#FFF7E3", "#B9C0DE"
GREEN, YELLOW, SLATE, CORAL = "#58B368", "#F4C04E", "#7C86A6", "#F0675C"
MEDALS = {1: "#FFC93C", 2: "#D5DCEB", 3: "#E39A5F"}
RINGS = ["#FF6B5E", "#3FA7F5", "#FFB52E", "#35C28B", "#B57BFF", "#FF7FB6", "#22C7D6", "#A3D139"]
OTHER_RING = "#9AA5C9"

# Sky top, sky bottom, far hill, near hill, what is falling
SEASONS = {
    1: ("#1E2A5E", "#5B86C9", "#A9C8EC", "#E8F2FC", "snow"),
    2: ("#4A1F5C", "#D9668F", "#A8416F", "#7A2C58", "heart"),
    3: ("#1F4E6B", "#6FBFA6", "#4B9C78", "#2F7A5C", "leaf"),
    4: ("#3B3A7A", "#E79ABF", "#9C6BA8", "#6B4A8C", "petal"),
    5: ("#1F5B8A", "#7CCBD8", "#5CB07A", "#3A8C5E", "petal"),
    6: ("#2A4A9A", "#FFB26B", "#D9727A", "#8E4A78", "spark"),
    7: ("#16296B", "#4F7BD9", "#3558A8", "#24407F", "spark"),
    8: ("#5A2A6E", "#FF9A5C", "#C95C5C", "#7E3A5E", "spark"),
    9: ("#3A3566", "#E8A25A", "#B8693F", "#7F4633", "autumn"),
    10: ("#2A1B4F", "#D9703A", "#6E3560", "#43234D", "autumn"),
    11: ("#2B2F55", "#B07A6A", "#6F5160", "#493A50", "autumn"),
    12: ("#141B4A", "#4A69B8", "#93B0E0", "#E6EFFB", "snow"),
}
ALL_TIME = ("#1A1547", "#6B4BB8", "#4A3594", "#33256F", "spark")


class Card(NamedTuple):
    html: str
    width: int
    height: int
    alt: str        # the same facts in words, for the picture's description in Discord


def placed(rows):
    """Standings from wordle.py as (rank, player, row)."""
    return [(row["rank"], row["player"], row) for row in rows]


def number(value, word):
    return f"{value:,} {word}" + ("" if value == 1 else "s")


def name_size(player, normal, room):
    """Long names get smaller letters before they get cut off. `room` is in letters."""
    return max(24, min(normal, round(normal * room / max(1, len(player)))))


def played(row):
    return f"{row['played']:,} played, avg {average(row)}"


def average(row):
    if not row["solved"]:
        return "–"
    return f"{row['average'] if 'average' in row else row['guesses'] / row['solved']:.1f}"


# ---------- Pieces ----------

CROWN = ('<svg class="crown" viewBox="0 0 64 46"><path d="M8 40 L3 11 L19 23 L32 3 L45 23 L61 11 '
         'L56 40Z" fill="#FFC93C" stroke="#1B2145" stroke-width="4" stroke-linejoin="round"/>'
         '<circle cx="32" cy="30" r="4" fill="#FF6B5E"/><circle cx="18" cy="31" r="3" fill="#3FA7F5"/>'
         '<circle cx="46" cy="31" r="3" fill="#3FA7F5"/></svg>')

STAR = ('<svg class="star" viewBox="0 0 40 40"><path d="M20 3 L25 14 L37 15.5 L28 24 L30.5 36 L20 30 '
        'L9.5 36 L12 24 L3 15.5 L15 14Z" fill="#8FE3A0" stroke="#1B2145" stroke-width="3" '
        'stroke-linejoin="round"/></svg>')

SHAPES = {
    "snow": ('<circle r="5" fill="#fff"/>',),
    "heart": ('<path d="M0 7 C-13 -3 -7 -12 0 -5 C7 -12 13 -3 0 7Z" fill="#FFB3CC"/>',),
    "petal": ('<path d="M0 -8 Q9 -2 0 9 Q-9 -2 0 -8Z" fill="#FFD3E4"/>',
              '<path d="M0 -8 Q9 -2 0 9 Q-9 -2 0 -8Z" fill="#fff"/>'),
    "leaf": ('<path d="M0 -10 Q10 0 0 10 Q-10 0 0 -10Z" fill="#B7E38C"/>',),
    "autumn": ('<path d="M0 -10 Q10 0 0 10 Q-10 0 0 -10Z" fill="#FFB52E"/>',
               '<path d="M0 -10 Q10 0 0 10 Q-10 0 0 -10Z" fill="#F0675C"/>'),
    "spark": ('<path d="M0 -9 Q1 -1 9 0 Q1 1 0 9 Q-1 1 -9 0 Q-1 -1 0 -9Z" fill="#FFE9A8"/>',),
    "confetti": tuple(f'<rect x="-6" y="-4" width="12" height="8" rx="2" fill="{c}"/>' for c in
                      ("#FF6B5E", "#3FA7F5", "#FFC93C", "#58B368", "#B57BFF", "#FF7FB6")),
}


def scenery(season, height, seed, hills=True, confetti=False):
    """The sky, hills and whatever the season drops."""
    top, bottom, far, near, falling = season
    rng = random.Random(seed)
    parts = [f'<defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop stop-color="{top}"/>'
             f'<stop offset="1" stop-color="{bottom}"/></linearGradient></defs>'
             f'<rect width="{WIDTH}" height="{height}" fill="url(#sky)"/>']
    if hills:
        base = height - 150
        parts += [f'<path d="M0 {base + 50} Q180 {base - 50} 400 {base + 40} T760 {base + 20} T1000 '
                  f'{base + 30} V{height} H0Z" fill="{far}"/>',
                  f'<path d="M0 {base + 100} Q260 {base + 30} 520 {base + 100} T1000 {base + 80} '
                  f'V{height} H0Z" fill="{near}"/>']

    def scatter(kind, count, low, high):
        for i in range(count):
            shape = SHAPES[kind][i % len(SHAPES[kind])]
            x, y = rng.uniform(0, WIDTH), rng.uniform(0, height)
            parts.append(f'<g transform="translate({x:.0f} {y:.0f}) rotate({rng.uniform(0, 360):.0f}) '
                         f'scale({rng.uniform(low, high):.2f})" opacity="{rng.uniform(.35, .95):.2f}">'
                         f'{shape}</g>')
    scatter(falling, height // 12, .4, 1.3)
    if confetti:
        scatter("confetti", 90, .8, 1.7)
    return (f'<svg class="scene" width="{WIDTH}" height="{height}" viewBox="0 0 {WIDTH} {height}">'
            + "".join(parts) + "</svg>")


def tiles(text):
    """The title as a finished Wordle guess."""
    colors, out, i = (GREEN, YELLOW, GREEN, SLATE, GREEN, YELLOW), [], 0
    for letter in text.upper():
        if letter == " ":
            out.append('<i class="space"></i>')
            continue
        out.append(f'<b style="background:{colors[i % len(colors)]}">{escape(letter)}</b>')
        i += 1
    return f'<div class="tiles">{"".join(out)}</div>'


def face(player, ring, pictures, crown=False):
    picture = pictures.get(player)
    inside = (f'<img src="{escape(picture)}" alt="">' if picture else
              f'<span>{escape(next(iter(player.strip()), "?").upper())}</span>')
    return (f'<div class="face" style="--ring:{ring}">{inside}{CROWN if crown else ""}</div>')


def page(body, height):
    fonts = "".join(
        f"@font-face{{font-family:'{file.stem}';font-weight:300 700;src:url(data:font/woff2;base64,"
        + base64.b64encode(file.read_bytes()).decode() + ")}"
        for file in (wordle.HERE / "fonts").glob("Fredoka*.woff2"))
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{fonts}{STYLE}'
            f'html{{zoom:{SHARPNESS}}}body{{height:{height}px}}</style></head><body>{body}</body></html>')


STYLE = """
*{box-sizing:border-box;margin:0}
html{overflow:hidden}
body{width:1000px;position:relative;overflow:hidden;color:#FFF7E3;
  font:600 34px/1.15 Fredoka,"Fredoka-ext","Segoe UI","Segoe UI Emoji","Noto Color Emoji",sans-serif}
.scene{position:absolute;inset:0}
.tiles{position:absolute;top:30px;left:0;right:0;display:flex;justify-content:center;gap:7px}
.tiles b{width:66px;height:66px;border-radius:12px;display:grid;place-items:center;font-size:46px;
  font-weight:700;border:4px solid #1B2145;box-shadow:0 5px 0 #1B2145;text-shadow:0 2px 0 #1B214588}
.tiles .space{width:24px}
.under{position:absolute;top:116px;left:40px;right:40px;text-align:center;font-size:32px;
  text-shadow:0 2px 6px #1B2145;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.face{position:relative;width:var(--size);height:var(--size);flex:none}
.face img,.face span{width:100%;height:100%;border-radius:50%;display:grid;place-items:center;
  object-fit:cover;border:calc(var(--size)*.07) solid var(--ring);outline:4px solid #1B2145;
  background:#39427A;font-size:calc(var(--size)*.46)}
.crown{position:absolute;width:62%;left:19%;top:-34%;overflow:visible}
.podium{position:absolute;left:35px;right:35px;bottom:0;display:flex;align-items:flex-end;
  justify-content:center;gap:12px}
.step{width:302px;display:flex;flex-direction:column;align-items:center}
.step .name{max-width:298px;margin:12px 0 10px;padding:4px 18px;border-radius:22px;background:#1B2145;
  font-size:34px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.block{width:100%;border:5px solid #1B2145;border-bottom:0;border-radius:22px 22px 0 0;color:#1B2145;
  text-align:center;background:var(--medal);box-shadow:inset 0 12px 0 #ffffff66;padding-top:20px}
.block .points{font-size:58px;font-weight:700;line-height:1}
.block .points span{font-size:30px;margin-left:8px;font-weight:600}
.block small{font-size:27px;display:block;margin-top:6px;font-weight:600}
.rays{position:absolute;left:0;top:0}
.block small svg{position:static;width:34px;margin:0 5px 0 10px;vertical-align:-4px}
.block small .star{width:30px}
.panel{position:absolute;inset:16px;border-radius:24px;background:#1B2145E8;padding:0 24px 0 12px}
.row{height:68px;display:flex;align-items:center;gap:18px}
.row+.row{border-top:2px solid #39427A}
.row .rank{width:58px;text-align:right;font-size:34px;color:#B9C0DE}
.row .face{--size:52px}
.row .middle{flex:1;min-width:0}
.row .line{display:flex;align-items:baseline;gap:14px}
.row .name{font-size:36px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.row .won{font-size:28px;color:#FFC93C;white-space:nowrap;display:flex;align-items:center;gap:6px}
.row .won svg{position:static;width:32px;flex:none}
.row .won .star,.key .star{width:28px}
.key svg{position:static;width:32px;vertical-align:-4px;margin-right:7px}
.row .stats{margin-left:auto;font-size:26px;font-weight:500;color:#B9C0DE;white-space:nowrap}
.bar{height:11px;margin-top:3px;display:flex;gap:3px}
.bar i{border-radius:4px;min-width:4px}
.row .points{width:104px;text-align:right;font-size:44px;font-weight:700;line-height:1}
.key{height:46px;display:flex;align-items:center;justify-content:center;gap:28px;font-size:26px;
  font-weight:500;color:#B9C0DE;border-bottom:2px solid #39427A}
.key i{display:inline-block;width:20px;height:20px;border-radius:5px;margin-right:9px;vertical-align:-2px}
.week{width:58px;height:46px;border-radius:9px;display:grid;place-items:center;font-size:29px;
  font-weight:700;flex:none;border:3px solid transparent}
.week.none{border-color:#39427A}
.week.zero{background:#39427A;color:#B9C0DE}
.weeks{display:flex;gap:8px;flex:none}
.head{height:46px;display:flex;align-items:center;gap:18px;font-size:26px;font-weight:500;color:#B9C0DE;
  border-bottom:2px solid #39427A}
.head .left{flex:1;padding-left:12px}
.head .weeks span{width:58px;text-align:center}
.head .total{width:104px;text-align:right}
.months .foot{grid-column:1/3;height:58px;display:flex;align-items:center;justify-content:center;
  font-size:27px;font-weight:500;color:#B9C0DE;border-top:2px solid #39427A}
.months{display:grid;grid-template-columns:1fr 1fr;gap:0 26px;padding:0 12px}
.months h2{grid-column:1/3;font-size:36px;font-weight:600;height:62px;display:flex;align-items:center;
  justify-content:center;gap:14px}
.months h2 svg{position:static;width:44px}
.month{height:84px;display:flex;align-items:center;gap:14px;border-top:2px solid #39427A;min-width:0}
.month .face{--size:58px}
.tied{grid-column:1/3}
.faces{display:flex}
.faces .face+.face{margin-left:-20px}
.month>div:nth-child(2){flex:1;min-width:0}
.month p{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:32px}
.month small{font-size:26px;font-weight:500;color:#B9C0DE}
.month>b{font-size:36px;font-weight:700}
"""


# ---------- Cards ----------

def rays():
    """Sunbeams behind the winner."""
    beams = "".join(f'<path d="M0 0 L-46 -900 L46 -900Z" transform="rotate({turn})"/>'
                    for turn in range(0, 360, 24))
    return (f'<svg class="rays" width="{WIDTH}" height="{TALLEST}" fill="#FFE9A8" opacity=".17">'
            f'<g transform="translate(500 290)">{beams}</g></svg>')


def top_card(rows, title, under, notes, season, pictures, party):
    """The title and the podium."""
    steps = []
    for place, (rank, player, row) in enumerate(rows[:3]):
        size, height = {1: (150, 190), 2: (124, 158), 3: (112, 132)}[rank]
        portrait = face(player, RINGS[place], pictures, rank == 1 and row["points"] > 0)
        steps.append(
            f'<div class="step" style="--size:{size}px">{portrait}'
            f'<div class="name" style="font-size:{name_size(player, 34, 16)}px">{escape(player)}</div>'
            f'<div class="block" style="height:{height}px;--medal:{MEDALS[rank]}">'
            f'<div class="points">{row["points"]:,}<span>{"point" if row["points"] == 1 else "points"}'
            f'</span></div><small>{notes(row)}</small></div></div>')
    if len(steps) > 1:
        steps[0], steps[1] = steps[1], steps[0]         # second, first, third
    body = (scenery(season, TALLEST, title, confetti=party) + (rays() if party else "")
            + tiles(title) + f'<div class="under">{escape(under)}</div>'
            f'<div class="podium">{"".join(steps)}</div>')
    alt = f"{title}. {under}. " + ", ".join(
        f"{rank}. {player} {row['points']:,}" for rank, player, row in rows[:3])
    return Card(page(body, TALLEST), WIDTH, TALLEST, alt[:1000])


def points_bar(scores, most):
    """As long as the player's points, colored by how many guesses earned them."""
    parts = []
    for color, group in ((GREEN, (1, 2, 3)), (YELLOW, (4, 5)), (SLATE, (6,))):
        points = sum(7 - g for g in scores if g in group)
        if points:
            parts.append(f'<i style="background:{color};width:{100 * points / most:.2f}%"></i>')
    return f'<div class="bar">{"".join(parts)}</div>'


def won_badges(row):
    """How many months (crown) and weeks (star) someone won."""
    return "".join(f"{icon}{row[key]}" for icon, key in
                   ((CROWN, "months_won"), (STAR, "weeks_won")) if row[key])


def list_card(rows, first, head, middle, season, pictures):
    """Everyone below the podium. `middle` draws what stands between a player's face and points."""
    height = 32 + ROW * len(rows) + (46 if head else 0)
    lines = []
    for place, (rank, player, row) in enumerate(rows, first):
        ring = RINGS[place - 1] if place <= len(RINGS) else OTHER_RING
        lines.append(f'<div class="row"><div class="rank">{rank}</div>{face(player, ring, pictures)}'
                     f'{middle(player, row)}<div class="points">{row["points"]:,}</div></div>')
    body = (scenery(season, height, f"list{first}", hills=False)
            + f'<div class="panel">{head}{"".join(lines)}</div>')
    alt = ", ".join(f"{rank}. {player} {row['points']:,}" for rank, player, row in rows)
    return Card(page(body, height), WIDTH, height, alt[:1000])


def winners_card(heading, won, season, pictures, rings, foot=""):
    """Two columns of winners. `won` holds (names, when, points)."""
    lines, cells = [], 0
    for names, when, points in won:
        title, tied = " & ".join(names), len(names) > 1
        if tied and cells % 2:          # a tie takes a whole line, so every name fits
            lines.append('<div class="month"></div>')
            cells += 1
        cells += 2 if tied else 1
        faces = "".join(face(name, rings.get(name, OTHER_RING), pictures) for name in names[:4])
        lines.append(f'<div class="month{" tied" if tied else ""}"><div class="faces">{faces}</div><div><p style="font-size:{name_size(title, 32, 40 if tied else 17)}px">{escape(title)}</p>'
                     f'<small>{when}</small></div><b>{points:,}</b></div>')
    if cells % 2:
        lines.append('<div class="month"></div>')
    height = 32 + 62 + 84 * math.ceil(cells / 2) + (58 if foot else 0)
    body = (scenery(season, height, heading, hills=False)
            + f'<div class="panel months"><h2>{heading}</h2>{"".join(lines)}'
            + (f'<div class="foot">{foot}</div>' if foot else "") + "</div>")
    alt = "; ".join(f"{when}: {' & '.join(names)} {points:,}" for names, when, points in won)
    return Card(page(body, height), WIDTH, height, alt[:1000])


def week_tiles(player, weeks):
    """One tile per week with the championship points it gave. Dots mean the week is still going."""
    out = []
    for week in weeks:
        mine = next((row for row in week["standings"] if row["player"] == player), None)
        if not mine:
            out.append('<div class="week none"></div>')
        elif not week["final"]:
            out.append('<div class="week none">...</div>')
        elif not mine["award"]:
            out.append('<div class="week zero">0</div>')
        else:
            color = MEDALS.get(mine["rank"], GREEN)
            out.append(f'<div class="week" style="background:{color};color:{INK}">'
                       f'{mine["award"]}</div>')
    return f'<div class="weeks">{"".join(out)}</div>'


def span(week):
    start, end = dt.date.fromisoformat(week["start"]), dt.date.fromisoformat(week["end"])
    return f"{start:%b} {start.day} to " + (f"{end:%b} " if end.month != start.month else "") + str(end.day)


def split(rows):
    """Even groups, so the last card isn't left with a single row."""
    count = math.ceil(len(rows) / ROWS_PER_CARD)
    size, extra = divmod(len(rows), count) if count else (0, 0)
    groups, start = [], 0
    for i in range(count):
        end = start + size + (i < extra)
        groups.append(rows[start:end])
        start = end
    return groups


def month_cards(games, month, season, party, pictures, awards, today):
    """Podium, each week's winner, then everyone's championship points week by week."""
    contest = wordle.championship(games, month, awards, today)
    weeks, rows = contest["weeks"], placed(contest["standings"])
    if not rows:
        return []
    date = dt.date.fromisoformat(month + "-01")
    if not any(week["final"] for week in weeks):
        return first_week_cards(weeks[-1], date, season, pictures)
    names = contest["winners"]
    if party and names:
        under = f"{' & '.join(names)} {'wins' if len(names) == 1 else 'tie for'} {date:%B %Y}!"
    else:
        under = (f"{date.year} championship, {shown_players(rows)}, "
                 + ("final result" if contest["final"] else "still going"))
    rings = ring_colors(rows)

    def notes(row):
        return number(row["weeks_won"], "week") + " won" if row["weeks_won"] else played(row)

    made = [top_card(rows, f"{date:%B}", under, notes, season, pictures, party)]
    won = [(week["winners"], span(week) + ("" if week["final"] else ", leading"),
            week["standings"][0]["points"]) for week in weeks if week["winners"]]
    if won:
        scale = " ".join(str(points) for points in awards)
        made.append(winners_card(f"{STAR}Weekly winners", won, season, pictures, rings,
                                 f"Most Wordle points wins. Top {len(awards)} get {scale}"))
    head = ('<div class="head"><div class="left">Championship points</div><div class="weeks">'
            + "".join(f"<span>W{i}</span>" for i in range(1, len(weeks) + 1))
            + '</div><div class="total">Total</div></div>')

    def middle(player, _):
        size = name_size(player, 36, 17 if len(weeks) > 4 else 20)
        return (f'<div class="middle"><div class="name" style="font-size:{size}px">{escape(player)}'
                f'</div></div>{week_tiles(player, weeks)}')

    return made + list_cards(rows, head, middle, season, pictures, every=True)


def first_week_cards(week, date, season, pictures):
    """Before a month's first week is over nobody has championship points, so show the week."""
    rows = placed(week["standings"])
    monday = dt.date.fromisoformat(week["end"]) + dt.timedelta(days=1)
    last = wordle.last_sunday(f"{date:%Y-%m}")
    under = (f"Week 1 of {(last.day - 1) // 7 + 1}, {span(week)}. "
             f"The month ends {last:%b} {last.day}, {last.year}")
    head = ('<div class="head"><div class="left">Wordle points so far. Championship points start '
            f'{monday:%b} {monday.day}</div>'
            '<div class="total">Points</div></div>')

    def middle(player, row):
        return (f'<div class="middle"><div class="line"><div class="name" style="font-size:'
                f'{name_size(player, 36, 20)}px">{escape(player)}</div>'
                f'<div class="stats">{played(row)}</div></div></div>')

    return ([top_card(rows, f"{date:%B}", under, played, season, pictures, False)]
            + list_cards(rows, head, middle, season, pictures, every=True))


def week_cards(week, season, party, pictures):
    """One week: Wordle points, and what they earned in the championship once it is over."""
    rows, final = placed(week["standings"]), week["final"]
    end = dt.date.fromisoformat(week["end"])
    title = wordle.week_name(week["end"]).split(" of ")[0]
    names = week["winners"]
    if party and names:
        under = f"{' & '.join(names)} {'wins' if len(names) == 1 else 'tie for'} {span(week)}!"
    else:
        under = f"{end:%B %Y}, {span(week)}, " + (
            "final result" if final else "final at noon" if week["all_in"] else "still going")
    head = ('<div class="head"><div class="left">Wordle points</div>'
            + (f'<div>{end:%B} points</div>' if final else "") + '<div class="total">Total</div></div>')

    def notes(row):
        return f"+{row['award']} for {end:%B}" if row["award"] else played(row)

    def middle(player, row):
        color = f' style="background:{GREEN};color:{INK}"' if row["award"] else ""
        award = (f'<div class="week{"" if row["award"] else " zero"}"{color}>{row["award"]}</div>'
                 if final else "")
        return (f'<div class="middle"><div class="line"><div class="name" style="font-size:'
                f'{name_size(player, 36, 20)}px">{escape(player)}</div>'
                f'<div class="stats">{played(row)}</div></div></div>{award}')

    return ([top_card(rows, title, under, notes, season, pictures, party)]
            + list_cards(rows, head, middle, season, pictures, every=True))


def alltime_cards(games, pictures, awards, today):
    """Podium, everyone's Wordle points, then the monthly winners."""
    rows = placed(wordle.all_time(games, awards, today))
    first = dt.date.fromisoformat(games[0]["date"])
    made = [top_card(rows, "All time", f"Since {first:%B %Y}, {shown_players(rows)}, "
                     f"{number(len(games), 'puzzle')}", lambda row: won_badges(row) or played(row),
                     ALL_TIME, pictures, False)]
    scores = {player: [game["scores"][player] for game in games if player in game["scores"]]
              for _, player, _ in rows}
    most = max(1, rows[0][2]["points"])
    head = ('<div class="key">' + "".join(
        f'<span><i style="background:{color}"></i>{label}</span>' for color, label in
        ((GREEN, "in 1 to 3"), (YELLOW, "in 4 or 5"), (SLATE, "in 6")))
        + f"<span>{CROWN}months won</span><span>{STAR}weeks won</span></div>")

    def middle(player, row):
        return (f'<div class="middle"><div class="line"><div class="name" style="font-size:'
                f'{name_size(player, 36, 16)}px">{escape(player)}</div>'
                f'<div class="won">{won_badges(row)}</div>'
                f'<div class="stats">{played(row)}</div></div>'
                f'{points_bar(scores[player], most)}</div>')

    made += list_cards(rows, head, middle, ALL_TIME, pictures)
    won = [(one["winners"], wordle.month_name(one["month"]), one["points"])
           for one in wordle.month_winners(games, awards, today)[-12:][::-1]]
    if won:
        made.append(winners_card(f"{CROWN}Monthly winners", won, ALL_TIME, pictures,
                                 ring_colors(rows)))
    return made


ROOM = 3 + ROWS_PER_CARD * (MOST_CARDS - 1)     # players that fit


def shown_players(rows):
    return number(len(rows), "player") + (f" (top {ROOM} shown)" if len(rows) > ROOM else "")


def ring_colors(rows):
    return {player: RINGS[i] if i < len(RINGS) else OTHER_RING
            for i, (_, player, _) in enumerate(rows)}


def list_cards(rows, head, middle, season, pictures, every=False):
    made, start = [], 4
    for group in split(rows[3:ROOM]):
        made.append(list_card(group, start, head if every or start == 4 else "", middle, season, pictures))
        start += len(group)
    return made


def cards(games, pictures, kind="month", month=None, awards=None, today=None):
    """The cards to send, top to bottom. Empty when nobody has a score.

    For a week, `month` is the Sunday it ends on.
    """
    today = today or wordle.settled_day()
    awards = wordle.DEFAULT_CONFIG["week_points"] if awards is None else awards
    if not games:
        return []
    if kind == "alltime":
        return alltime_cards(games, pictures, awards, today)
    if kind in ("week", "weekwinner"):
        week = next((week for week in wordle.weeks(games, awards, today) if week["end"] == month), None)
        return week_cards(week, SEASONS[int(month[5:7])], kind == "weekwinner", pictures) if week else []
    month = month or wordle.sunday(today.isoformat()).isoformat()[:7]
    return month_cards(games, month, SEASONS[int(month[5:])], kind == "winner", pictures,
                       awards, today)


# ---------- Pictures and the Discord message ----------

def pngs(made):
    """The cards as PNG files, in order. Raises render.Failed if they can't be drawn."""
    import render
    if not made:
        return []
    pictures = []
    with render.opened("<!DOCTYPE html><title>Leaderboard</title>") as browser:
        for card in made:
            browser.set_viewport_size({"width": round(card.width * SHARPNESS),
                                       "height": round(card.height * SHARPNESS)})
            browser.set_content(card.html, wait_until="load")
            browser.evaluate("document.fonts.ready.then(() => true)")
            pictures.append(browser.screenshot())
    return pictures


def picture_name(number):
    return f"leaderboard-{number}.png"


def layout(made, headline="", note="", video=None):
    """A discord.py view with the cards under each other, then the race if there is one.

    Send it with one file per card, named picture_name(1), picture_name(2) and so on, and no other
    text. `headline` goes above the cards and `note` in small print below. `video` is the file name
    of the race. Each picture gets a gallery of its own, because Discord crops pictures that share one.
    """
    import discord
    view = discord.ui.LayoutView(timeout=None)
    if headline:
        view.add_item(discord.ui.TextDisplay(headline))
    shown = [(picture_name(i), card.alt) for i, card in enumerate(made, 1)]
    if video:
        shown.append((video, "Animated race of the points, day by day"))
    for name, alt in shown:
        view.add_item(discord.ui.MediaGallery(
            discord.MediaGalleryItem(f"attachment://{name}", description=alt)))
    if note:
        view.add_item(discord.ui.TextDisplay(f"-# {note}"))
    return view


def demo():
    """Made-up players and scores, enough to fill every card."""
    rng = random.Random(4)
    names = ["Maple", "Captain Waffles", "Juniper", "mossy_rock", "Biscuit 🍪", "Orbit",
             "The Great Pancake Bandit", "pixelfern", "Noodle", "Zephyr", "𝓵𝓾𝓷𝓪", "Tango",
             "quietstorm", "Pickle Rick", "Beans", "Kiwi", "sir_loin", "Dot", "ñandú"]
    games, day = [], dt.date(2026, 9, 14)
    while day <= dt.date(2026, 12, 28):
        scores = {name: min(7, max(2, round(rng.gauss(3.6 + i * .07, 1))))
                  for i, name in enumerate(names) if rng.random() < max(.25, .98 - i * .035)}
        best = min(scores.values())
        games.append({"puzzle": wordle.puzzle_for(day), "date": day.isoformat(), "scores": scores,
                      "winners": [p for p, g in scores.items() if g == best < 7]})
        day += dt.timedelta(days=1)
    animals = list(wordle.demo_pictures().values())
    pictures = {}
    for i, name in enumerate(names):
        if i % 7 != 6:          # some people have no picture
            svg = base64.b64decode(animals[i % 6].split(",")[1]).decode()
            svg = svg.replace("<svg ", f'<svg style="filter:hue-rotate({i * 47}deg)" ', 1)
            pictures[name] = ("data:image/svg+xml;base64,"
                              + base64.b64encode(svg.encode()).decode())
    return games, pictures


if __name__ == "__main__":
    folder = wordle.HERE / "leaderboard_demo"
    folder.mkdir(exist_ok=True)
    sample, avatars = demo()
    for kind, month in (("month", "2026-12"), ("winner", "2026-11"), ("alltime", None)):
        drawn = pngs(cards(sample, avatars, kind, month, today=dt.date(2026, 12, 28)))
        for i, picture in enumerate(drawn, 1):
            (folder / f"{kind}-{i}.png").write_bytes(picture)
    print(f"Saved in {folder}")
