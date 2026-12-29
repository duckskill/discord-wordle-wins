"""Checks the leaderboard cards without Discord or a browser. Run: python tests/test_leaderboard.py"""
import datetime as dt, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import leaderboard as board, wordle
TODAY = dt.date(2026, 12, 28)
G = lambda date, **s: {"date": date, "puzzle": 1, "scores": s, "winners": []}
games, pictures = board.demo()
html = lambda games, kind, month, today=TODAY: board.cards(games, {}, kind, month, today=today)[0].html
for kind, month, count in (("month", "2026-12", 4), ("winner", "2026-11", 4), ("alltime", None, 4),
                           ("month", "2027-01", 2)):
    made = board.cards(games, pictures, kind, month, today=TODAY)
    rows = wordle.championship(games, month, today=TODAY)["standings"] if month else \
        wordle.all_time(games, today=TODAY)
    assert len(made) == count and all(c.height <= board.TALLEST and len(c.alt) <= 1024 for c in made)
    for row in rows:                                                # everyone is on it
        assert sum(f">{row['player']}<" in card.html for card in made), row
for kind, end, said in (("week", "2027-01-03", "still going"), ("week", "2026-12-20", "final result"), ("weekwinner", "2026-12-20", " Dec 14 to 20!")):
    made = board.cards(games, pictures, kind, end, today=TODAY); week = next(w for w in wordle.weeks(games, today=TODAY) if w["end"] == end)
    assert said in made[0].html and all(sum(f">{r['player']}<" in c.html for c in made) for r in week["standings"])
assert board.cards(games, {}, "week", "2020-01-05") == []
assert "still going" in html(games, "month", "2026-12", dt.date(2026, 12, 27))
assert "final result" in html(games, "month", "2026-12")            # its last week is over
january = board.cards(games, {}, "month", "2027-01", today=TODAY)
assert "Week 1 of 5, Dec 28 to Jan 3. The month ends Jan 31, 2027" in january[0].html
assert "Championship points start Jan 4" in january[1].html
running = board.cards(games, {}, "month", "2026-12", today=dt.date(2026, 12, 23))
assert ", leading" in running[1].html and ">...<" in running[2].html
tie = [G("2026-12-01", a=2, b=2, c=3)]
assert "a &amp; b tie for December 2026!" in html(tie, "winner", "2026-12")
assert "Top 2 get 9 5" in board.cards(tie, {}, "winner", "2026-12", [9, 5], TODAY)[1].html
assert board.cards([], {}) == board.cards(games, {}, "month", "2020-01") == []
for scores in ({"a": 7}, {"a": 7, "b": 7}, {f"p{i}": 3 for i in range(5)}):
    for today in (TODAY, dt.date(2026, 12, 2)):
        for kind in ("month", "winner", "alltime"):
            assert board.cards([G("2026-12-01", **scores)], {}, kind, "2026-12", today=today)
assert "<script>" not in html([G("2026-12-01", **{"<script>": 3})], "month", "2026-12")
big = board.cards([G(f"{y}-{m:02}-01", **{f"p{i}": 3 for i in range(90)}) for y in (2024, 2025)
                   for m in range(1, 13)], {}, "alltime", today=TODAY)
assert len(big) == 9 and "top 59 shown" in big[0].html          # leaves room for the video: 10 files
assert len(board.layout(made, "Hi", "Soon", "race.mp4").to_components()) == len(made) + 3
print("ok")
