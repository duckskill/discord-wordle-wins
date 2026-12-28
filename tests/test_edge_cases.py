"""Edge cases, with made-up data. Each test states the behaviour we want.
Run from the repo:  python tests/test_edge_cases.py     (or pass the repo folder as an argument)"""
import asyncio, datetime as dt, io, json, pathlib, sys, tempfile, traceback, urllib.error
ROOT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bot, render, wordle as w
from types import SimpleNamespace as NS

U, E = dt.timezone.utc, dt.timezone(dt.timedelta(hours=-5))
CFG = {**w.DEFAULT_CONFIG, "server_id": "5", "channel_ids": ["7"], "monthly_channel_id": "7"}
at = lambda *a, z=E: dt.datetime(*a, tzinfo=z)
P = lambda y, m, d: w.puzzle_for(dt.date(y, m, d))
count = 0

def msg(text, when, uid="1", app=False, name=None, **more):
    global count; count += 1
    return {"id": str(w.snowflake(when) + count), "content": text, "mentions": [],
            "author": {"id": uid, "username": "user" + uid, "global_name": name or "Name " + uid, "bot": app}, **more}
def share(puzzle, score, when, uid="1", **k): return msg(f"Wordle {puzzle:,} {score}/6", when, uid, **k)
def summary(rows, when, uid="99"):
    return msg("Here are yesterday's results:\n" + "\n".join(f"{s}/6: {n}" for s, n in rows), when, uid, True)
def new(): return {"read_up_to": {}, "messages": {}, "people": {}, "skipped": {}}
def read(messages, data=None):
    data = data or new()
    for m in messages:
        kind, entry = w.entry_for(m)
        if entry:
            data["messages"][m["id"]] = entry
            if kind == "share": w.remember(data, m["author"])
    return data
def scores(data): return {g["date"]: g["scores"] for g in w.tally(data, CFG, E)[0]}

class Fake:
    """Discord with one or more channels: {channel id: [messages]}. nicks: {user id: nickname}"""
    def __init__(self, channels, nicks=None): self.channels, self.nicks = channels, nicks or {}
    def get(self, path):
        if "/messages/" in path:
            _, _, c, _, i = path.split("/")
            for m in self.channels[c]:
                if m["id"] == i: return m
            raise urllib.error.HTTPError(path, 404, "", {}, io.BytesIO())
        if "/messages" in path:
            c = path.split("/")[2]
            if self.channels.get(c) is None: raise urllib.error.HTTPError(path, 404, "", {}, io.BytesIO())
            after = int(path.split("after=")[1].split("&")[0])
            return sorted((m for m in self.channels[c] if int(m["id"]) > after), key=lambda m: int(m["id"]))[:100][::-1]
        u = path.split("/")[-1]
        return {"user": {"id": u, "username": "user" + u, "global_name": "Name " + u}, "nick": self.nicks.get(u)}
def scan(fake, data):
    w.DATA_FILE, w.REREAD_DAYS = pathlib.Path(tempfile.mkdtemp()) / "data.json", 3650
    w.scan(fake, {**CFG, "channel_ids": list(fake.channels), "start_date": "2025-01-01"}, {}, data, show=False)
    return data

# ---- which day, and what counts as a score
def test_01_late_summary_does_not_replace_the_next_days():
    d = read([summary([(2, "<@1>"), (5, "<@2>")], at(2026, 12, 9, 13)),        # Dec 8, posted 13 hours late
              summary([(6, "<@1>"), (3, "<@2>")], at(2026, 12, 10, 0, 5))])     # Dec 9, on time
    assert len(scores(d)) == 2, f"two daily summaries became {len(scores(d))} day: {scores(d)}"
def test_02_one_odd_post_does_not_move_a_whole_summary():
    d = read([summary([(4, "<@1>"), (2, "<@2>"), (3, "<@3>")], at(2026, 12, 9, 0, 5)),   # Dec 8, on time
              share(P(2026, 12, 8), 4, at(2026, 12, 8, 9)), share(P(2026, 12, 9), 3, at(2026, 12, 9, 9)),
              summary([(4, "<@1>"), (6, "<@2>"), (5, "<@3>")], at(2026, 12, 10, 0, 5))])  # Dec 9; 1 posted 3, app says 4
    got = scores(d)
    assert got["2026-12-08"].get("2") == 2 and got.get("2026-12-09", {}).get("2") == 6, got
def test_03_quoted_score_is_not_the_quoters():
    p = P(2026, 12, 9)
    assert w.parse(msg(f"> Wordle {p:,} 2/6\nhow??", at(2026, 12, 9, 9)))[1] == [], "a quoted score was given to the person quoting"
def test_04_impossible_future_puzzle_is_refused():
    p = P(2026, 12, 15)
    assert w.parse(share(p, 1, at(2026, 12, 13, 12, z=U)))[1] == [], "a puzzle two days ahead, out nowhere on earth, was counted"
def test_05_other_bots_cannot_add_scores():
    d = read([summary([(4, "<@1>")], at(2026, 12, 9, 0, 5)), summary([(1, "<@2>")], at(2026, 12, 9, 0, 6), uid="55")])
    assert "2" not in scores(d)["2026-12-08"], "another bot's list was read as the Wordle app's"
def test_06_own_post_does_not_beat_the_app():
    p = P(2026, 12, 8)
    d = read([share(p, 1, at(2026, 12, 8, 9)), summary([(5, "<@1>"), (3, "<@2>")], at(2026, 12, 9, 0, 5))])
    assert scores(d)["2026-12-08"]["Name 1"] == 5, "a typed 1/6 replaced the app's 5/6"
def test_07_edited_score_is_picked_up():
    m = share(P(2026, 12, 8), 2, at(2026, 12, 8, 9)); f = Fake({"7": [m]}); d = scan(f, new())
    m["content"] = m["content"].replace("2/6", "5/6"); scan(f, d)
    assert scores(d)["2026-12-08"]["Name 1"] == 5, "an edit was never read"
def test_08_deleted_score_is_dropped():
    now = dt.datetime.now(U) - dt.timedelta(minutes=5); p = w.puzzle_for(now.date())     # still open
    a, b = share(p, 2, now), share(p, 4, now, "2")
    f = Fake({"7": [a, b]}); d = scan(f, new()); f.channels["7"].remove(a); scan(f, d)
    assert "Name 1" not in scores(d)[now.date().isoformat()], "a deleted post still counts"

# ---- people
def test_09_renamed_player_stays_one_person():
    p = P(2026, 12, 8); f = Fake({"7": [share(p, 3, at(2026, 12, 8, 9))]}, {"1": "Oldie"}); d = scan(f, new())
    f.channels["7"] += [summary([(3, "@Oldie")], at(2026, 12, 9, 0, 5))]; f.nicks["1"] = "Newbie"
    scan(f, d)
    assert scores(d)["2026-12-08"] == {"Newbie": 3}, f"one person became {scores(d)['2026-12-08']}"
def test_10_removed_nickname_is_forgotten():
    p = P(2026, 12, 8); f = Fake({"7": [share(p, 3, at(2026, 12, 8, 9))]}, {"1": "Champ"}); d = scan(f, new())
    f.nicks = {"2": "Champ"}
    f.channels["7"] += [share(p + 1, 3, at(2026, 12, 9, 9)), share(p + 1, 4, at(2026, 12, 9, 9), "2")]; scan(f, d)
    assert "Name 1" in scores(d)["2026-12-09"], f"player 1 still has a nickname that now belongs to player 2: {scores(d)['2026-12-09']}"
def test_11_same_name_does_not_make_a_third_player():
    p = P(2026, 12, 8)
    d = read([share(p, 3, at(2026, 12, 8, 9), "1", name="Sam"), share(p, 5, at(2026, 12, 8, 9), "2", name="Sam"),
              summary([(3, "@Sam"), (5, "@Sam")], at(2026, 12, 9, 0, 5))])
    assert len(scores(d)["2026-12-08"]) == 2, f"two people became {scores(d)['2026-12-08']}"

# ---- when a winner is final, and the monthly post
def test_12_week_is_not_final_before_sundays_results():
    games, real = [{"date": "2026-12-26", "puzzle": 1, "scores": {"a": 3}, "winners": ["a"]}], w.dt
    w.dt = NS(**{**vars(dt), "datetime": NS(now=lambda: dt.datetime(2026, 12, 28, 0, 1))})
    try: final = w.weeks(games)[0]["final"]
    finally: w.dt = real
    assert not final, "at 00:01 Monday the week is final with no Sunday scores"

def run_checks(moments, games, state={"announced": "2026-11"}, send=None, save=None, draw=None):
    async def go():
        client = bot.WordleBot(CFG, "x"); sent = []
        folder = pathlib.Path(tempfile.mkdtemp()); bot.STATE_FILE = folder / "state.json"
        bot.STATE_FILE.write_text(json.dumps(state) if isinstance(state, dict) else state, "utf-8")
        async def edit(**k): pass
        async def deliver(text=None, files=None, file=None, view=None):
            if view or text: sent.append(view or text)
            if send and (view or text): send(len(sent))
            return NS(edit=edit)
        bot.render = NS(Failed=render.Failed, video=lambda h: __file__)
        bot.drawn = draw or (lambda cards: [b"png"])
        bot.leaderboard = NS(cards=lambda *a, **k: (), layout=lambda cards, headline="", *a, **k: headline,
                             picture_name=lambda n: f"{n}.png")
        client.get_channel = lambda _: NS(send=deliver)
        client._connection.user = NS(id=42)
        client.rest = NS(get=lambda path: [{"id": str(i), "content": "", "author": {"id": "42"}, "components": [{"content": t}]}
                                           for i, t in enumerate(sent)])
        now = [None]
        class Date(dt.date):
            @classmethod
            def today(cls): return dt.date(now[0].year, now[0].month, now[0].day)
        real, real_save = w.dt, w.save
        fake = NS(datetime=NS(now=lambda *_: now[0], combine=dt.datetime.combine), timedelta=dt.timedelta, date=Date, time=dt.time, timezone=dt.timezone)
        bot.dt = fake
        w.dt = NS(datetime=NS(now=lambda *_: now[0], fromtimestamp=dt.datetime.fromtimestamp), timedelta=dt.timedelta, date=Date, timezone=dt.timezone)
        if save: w.save = save(real_save)
        problems = []
        try:
            for moment in moments:
                now[0] = moment
                async def update(**_): client.games = games(moment); return True
                client.update = update
                try: await client.check.coro(client)
                except Exception as problem: problems.append(problem)
        finally: w.dt, w.save, bot.dt = real, real_save, dt
        return sent, problems
    return asyncio.run(go())
game = lambda date, **s: {"date": date, "puzzle": w.puzzle_for(dt.date.fromisoformat(date)), "scores": s, "winners": []}

def test_13_post_waits_for_a_late_sunday_summary():
    early, full = [game("2026-12-26", a=3, b=4)], [game("2026-12-26", a=3, b=4), game("2026-12-27", a=7, b=1)]
    sent, _ = run_checks([dt.datetime(2026, 12, 28, 12, 5), dt.datetime(2026, 12, 28, 15)],
                         lambda now: full if now.hour >= 14 else early)
    assert sent and "**b**" in sent[0], f"posted without Sunday's scores: {sent}"
def test_14_announced_winner_cannot_change_later():
    sat = [share(P(2026, 12, 26), s, at(2026, 12, 26, 9), u) for u, s in (("1", 3), ("2", 4))]
    late = share(P(2026, 12, 27), 1, at(2026, 12, 29, 15), "2")                  # Sunday's puzzle, posted Tuesday
    win = lambda ms: w.championship(w.tally(read(ms), CFG)[0], "2026-12", today=dt.date(2026, 12, 30))["winners"]
    assert win(sat) == win(sat + [late]), f"{win(sat)} was posted Monday, then a Tuesday post made it {win(sat + [late])}"
def test_15_every_missed_month_is_posted():
    games = [game("2026-12-26", a=3), game("2027-01-30", b=3)]
    sent, _ = run_checks([dt.datetime(2027, 2, 2, 13), dt.datetime(2027, 2, 2, 13, 10)], lambda _: games)
    assert any("December 2026" in t for t in sent), f"PC off all January, December was never posted: {sent}"
def test_16_no_repeat_when_saving_fails():
    calls = [0]
    def save(real):
        def f(path, value):
            calls[0] += 1
            if calls[0] == 1: raise PermissionError("file in use")
            real(path, value)
        return f
    sent, _ = run_checks([dt.datetime(2026, 12, 29, 13), dt.datetime(2026, 12, 29, 13, 10)], lambda _: [game("2026-12-26", a=3)], save=save)
    assert len(sent) == 1, f"posted {len(sent)} times"
def test_17_no_repeat_when_the_connection_drops_after_sending():
    def send(n):
        if n == 1: raise bot.aiohttp.ServerDisconnectedError()
    sent, _ = run_checks([dt.datetime(2026, 12, 29, 13), dt.datetime(2026, 12, 29, 13, 10)], lambda _: [game("2026-12-26", a=3)], send=send)
    assert len(sent) == 1, f"posted {len(sent)} times"
def test_18_damaged_state_file_does_not_stop_the_checks():
    _, problems = run_checks([dt.datetime(2026, 12, 29, 13)], lambda _: [game("2026-12-26", a=3)], state="")
    assert not problems, f"{problems[0]!r} stops the check loop until a restart"
def test_18b_unexpected_drawing_error_still_posts_the_text():
    def draw(cards): raise RuntimeError("the browser driver is broken")
    sent, problems = run_checks([dt.datetime(2026, 12, 29, 13)], lambda _: [game("2026-12-26", a=3)], draw=draw)
    assert sent and not problems, f"{problems[0]!r} stops the check loop, and nothing was posted"
def test_19_one_unreadable_channel_does_not_block_the_other():
    d = new()
    try: scan(Fake({"7": [share(P(2026, 12, 8), 3, at(2026, 12, 8, 9))], "8": None}), d)
    except w.Stop as problem: raise AssertionError(f"nothing is saved or posted from any channel: {problem}")

# ---- already right; keep these passing
def test_20_calendar_agrees_everywhere():
    day = dt.date(2025, 1, 1)
    while day < dt.date(2032, 1, 1):
        end = w.sunday(day.isoformat()); month = end.isoformat()[:7]
        assert end.weekday() == 6 and 0 <= (end - day).days < 7 and end <= w.last_sunday(month)
        if day == w.last_sunday(day.isoformat()[:7]):
            before = f"{(day.replace(day=1) - dt.timedelta(days=1)):%Y-%m}"
            noon = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(12))
            assert bot.month_to_announce({"announced": before}, noon) == day.isoformat()[:7]
            assert bot.month_to_announce({"announced": before}, noon - dt.timedelta(minutes=1)) is None
        day += dt.timedelta(days=1)
def test_21_time_zones_hard_mode_and_double_posts():
    p = P(2026, 12, 31)
    assert w.parse(share(p + 1, 3, at(2026, 12, 31, 11, z=U)))[1] and w.parse(share(p, 3, at(2027, 1, 1, 9, z=U)))[1]
    assert w.parse(msg(f"Wordle {p:,} 3/6*", at(2026, 12, 31, 9)))[1][0][2] == 3
    d = read([share(p, 3, at(2026, 12, 31, 9)), share(p, 1, at(2026, 12, 31, 10)), summary([(3, "<@1>")], at(2027, 1, 1, 0, 5))])
    assert scores(d) == {"2026-12-31": {"Name 1": 3}}
def test_22_clock_changes():
    for y, m, d in ((2026, 3, 8), (2026, 11, 1)):
        for zone in (-5, -4):
            r = w.parse(summary([(3, "<@1>")], at(y, m, d, 0, 5, z=dt.timezone(dt.timedelta(hours=zone)))), dt.timezone(dt.timedelta(hours=zone)))[1]
            assert r[0][0] == P(y, m, d) - 1

if __name__ == "__main__":
    failed = 0
    for name, test in sorted((n, t) for n, t in globals().items() if n.startswith("test_")):
        try: test(); print("ok  ", name)
        except AssertionError as e: failed += 1; print("FAIL", name, "-", e)
        except Exception: failed += 1; print("ERROR", name); traceback.print_exc()
    sys.exit(f"{failed} failed" if failed else None)
