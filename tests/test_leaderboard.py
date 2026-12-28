"""Checks the leaderboard cards without Discord or a browser. Run: python tests/test_leaderboard.py"""
import datetime as dt, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import leaderboard as board, wordle
if not hasattr(wordle, "championship"):
    sys.exit("Needs wordle.championship() and wordle.titles(), which are not merged yet")
TODAY = dt.date(2026, 12, 28)
G = lambda date, **s: {"date": date, "puzzle": 1, "scores": s, "winners": []}
games, pictures = board.demo()
for kind, month, count in (("month", "2026-12", 4), ("winner", "2026-11", 4), ("alltime", None, 4)):
    made = board.cards(games, pictures, kind, month, TODAY)
    assert len(made) == count and all(c.height <= board.TALLEST and len(c.alt) <= 1024 for c in made)
    everyone = [r[1] for r in wordle.championship(games, month, TODAY)[1]] if month else pictures
    for player in everyone:
        assert sum(f">{player}<" in c.html for c in made), player                 # everyone is on it
assert "still going" in board.cards(games, {}, "month", "2026-12", dt.date(2026, 12, 27))[0].html
assert "final result" in board.cards(games, {}, "month", "2026-12", TODAY)[0].html   # last week is over
assert "final result" in board.cards(games, {}, "month", "2026-11", TODAY)[0].html
tie = [G("2026-12-01", a=2, b=2, c=3)]
assert "a &amp; b tie for December 2026!" in board.cards(tie, {}, "winner", "2026-12")[0].html
assert [r for r, _, _ in board.ranked(tie)] == [1, 1, 3]
assert board.cards([], {}) == board.cards(games, {}, "month", "2020-01") == []
for scores in ({"a": 7}, {"a": 7, "b": 7}, {f"p{i}": 3 for i in range(5)}):
    assert board.cards([G("2026-12-01", **scores)], {}, "winner", "2026-12")
assert "<script>" not in board.cards([G("2026-12-01", **{"<script>": 3})], {}, "month", "2026-12")[0].html
big = board.cards([G(f"{y}-{m:02}-01", **{f"p{i}": 3 for i in range(90)}) for y in (2024, 2025)
                   for m in range(1, 13)], {}, "alltime", today=TODAY)
assert len(big) == 9 and "top 59 shown" in big[0].html          # leaves room for the video: 10 files
view = board.layout(made, "Hi", "Soon", "race.mp4")
assert len(view.to_components()) == len(made) + 3
print("ok")
