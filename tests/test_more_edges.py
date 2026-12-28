"""Second round. Run from the repo: python tests/test_more_edges.py (or pass the repo folder)."""
import asyncio, copy, pathlib, sys
ROOT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_edge_cases import *
import leaderboard
real_layout, real_name, real_drawn, real_lb = leaderboard.layout, leaderboard.picture_name, bot.drawn, bot.leaderboard
real_scores = scores

NOW = dt.datetime.now(E).replace(microsecond=0)
DAY = (NOW - dt.timedelta(days=2)).date()                     # inside the 3 days that are read again
Q, NEXT = w.puzzle_for(DAY), DAY + dt.timedelta(days=1)
on = lambda day, h, m=0: dt.datetime.combine(day, dt.time(h, m), E)
def edited(m, score, when):
    m = copy.deepcopy(m); m["content"] = f"Wordle {Q:,} {score}/6"; m["edited_timestamp"] = when.isoformat(); return m
def got(d): return scores(d).get(DAY.isoformat(), {})

def test_24_edit_before_noon_counts():
    m = share(Q, 5, on(DAY, 9)); f = Fake({"7": [m]}); d = scan(f, new())
    f.channels["7"] = [edited(m, 2, on(DAY, 10))]; scan(f, d); assert got(d) == {"Name 1": 2}, got(d)
def test_25_edit_after_noon_changes_nothing():
    m = share(Q, 5, on(DAY, 9)); f = Fake({"7": [m]}); d = scan(f, new())
    f.channels["7"] = [edited(m, 1, on(NEXT, 12, 30))]; scan(f, d); assert got(d) == {"Name 1": 5}, f"5/6 became {got(d)} after the deadline"
def test_26_delete_after_noon_changes_nothing():
    a, b = share(Q, 5, on(DAY, 9)), share(Q, 3, on(DAY, 9), "2"); f = Fake({"7": [a, b]}); d = scan(f, new())
    f.channels["7"] = [b]; scan(f, d); assert got(d).get("Name 1") == 5, f"a post deleted after the deadline took its score with it: {got(d)}"
def test_27_text_edited_into_a_score_after_noon_does_not_count():
    m = msg("good morning", on(DAY, 9)); f = Fake({"7": [m]}); d = scan(f, new())
    f.channels["7"] = [edited(m, 1, on(NEXT, 12, 30))]; scan(f, d); assert not got(d), f"an old message edited into a 1/6 counted: {got(d)}"
def test_28_losing_read_history_does_not_erase_scores():
    f = Fake({"7": [share(Q, 3, on(DAY, 9))], "8": []}); d = scan(f, new())
    f.channels["7"] = []           # Discord answers with an empty list, not an error, without Read Message History
    scan(f, d); assert got(d) == {"Name 1": 3}, "an empty answer from Discord erased the last days' scores"
def test_29_full_scan_keeps_old_names():
    f = Fake({"7": [share(Q, 3, on(DAY, 9))]}, {"1": "Oldie"}); d = scan(f, new())
    f.channels["7"] += [summary([(3, "@Oldie")], on(NEXT, 0, 5))]; f.nicks["1"] = "Newbie"; scan(f, d)
    d = scan(f, w.saved_data(True)); assert got(d) == {"Newbie": 3}, f"after --full: {got(d)}"

def people(**names): return {i[1:]: {"username": "user" + i[1:], "nick": n} for i, n in names.items()}
def shared(rows, own=(), **names):
    d = read([share(Q, s, on(DAY, 9), u) for u, s in own] + [summary(rows, on(NEXT, 0, 5))]); d["people"] = people(**names)
    g = w.tally(d, CFG, E)[0][0]; return g["scores"], g["sure"]
def test_30_shared_names():
    sams = dict(u1="Sam", u2="Sam")
    for rows in ([(3, "@Sam"), (5, "@Sam")], [(5, "@Sam"), (3, "@Sam")]):
        assert shared(rows, [("1", 3)], **sams)[0] == {"Sam (user1)": 3, "Sam (user2)": 5}
    assert shared([(3, "@Sam"), (4, "@Sam"), (6, "@Sam")], [("1", 4), ("3", 6)], **sams, u3="Sam")[0] == {"Sam (user1)": 4, "Sam (user2)": 3, "Sam (user3)": 6}
    assert shared([(3, "@Sam <@2>")], **sams)[0] == {"Sam (user1)": 3, "Sam (user2)": 3}
    s, sure = shared([(3, "@Sam"), (5, "@Sam"), (4, "<@9>")], **sams); assert not sure and "Sam" not in s, (s, sure)

def client():
    async def make(): return bot.WordleBot(CFG, "x")
    c = asyncio.run(make()); c._connection.user = NS(id=42); return c
def up(messages, month="2026-12"):
    c = client()
    def get(path):
        after = int(path.split("after=")[1])
        return sorted((m for m in messages if int(m["id"]) > after), key=lambda m: int(m["id"]))[:100][::-1]
    c.rest = NS(get=get); return c.winner_is_up(month)
def by_bot(text="", when=at(2026, 12, 28, 12), who="42", **more): return {**msg(text, when, who, True), **more}
HEAD = "🏆 **a** wins December 2026 with 25 points!"
def test_31_winner_is_up():
    bot.leaderboard = real_lb
    games = [game("2026-12-26", a=3, b=4)]
    cards = tuple(leaderboard.cards(games, {}, "winner", "2026-12", CFG["week_points"]))
    async def parts():
        return [real_layout(cards, HEAD, "The race is on its way.").to_components(), real_layout(cards, HEAD, video="x.mp4").to_components(), real_layout(cards, HEAD).to_components()]
    for p in asyncio.run(parts()): assert up([by_bot(components=p)]), "the bot can't recognize its own winner post"
    assert up([by_bot(bot.winner_message(games, "2026-12", today=dt.date(2026, 12, 29)))]), "text version not recognized"
    assert not up([]) and not up([by_bot(HEAD, who="43")]) and not up([by_bot(HEAD)], "2026-11")
    assert not up([by_bot(bot.month_message(games, "2026-12", today=dt.date(2026, 12, 28))), by_bot(bot.rules_message(CFG))])
    board = tuple(leaderboard.cards(games, {}, "month", "2026-12", CFG["week_points"]))
    async def one(): return real_layout(board).to_components()
    assert not up([by_bot(components=asyncio.run(one()))]), "a /leaderboard answer was taken for the winner post"
    busy = [msg("hi", at(2026, 12, 28, 13) + dt.timedelta(seconds=i)) for i in range(250)]
    assert up([by_bot(HEAD)] + busy) and up(busy + [by_bot(HEAD, at(2026, 12, 29, 1))]) and not up(busy)

if __name__ == "__main__":
    failed = 0
    for name, test in sorted((n, t) for n, t in globals().items() if n.startswith("test_") and n[5:7] >= "24"):
        try: test(); print("ok  ", name)
        except AssertionError as e: failed += 1; print("FAIL", name, "-", e)
        except Exception: failed += 1; print("ERROR", name); traceback.print_exc()
    sys.exit(f"{failed} failed" if failed else None)
