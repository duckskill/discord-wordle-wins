"""Checks the bot's messages and monthly post without connecting. Run: python tests/test_bot.py"""
import asyncio, datetime as dt, pathlib, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import bot, render, wordle
from types import SimpleNamespace as NS
G = lambda date, **s: {"date": date, "puzzle": 1, "scores": s, "winners": []}
games = [G("2026-11-30", a_b=1, c=7), G("2026-12-01", a_b=2, c=2)]
NEW_YEAR = dt.date(2027, 1, 1)
print(bot.month_message(games, "2026-12", today=dt.date(2026, 12, 5)), bot.alltime_message(games, today=NEW_YEAR), bot.winner_message(games, "2026-12", today=NEW_YEAR), sep="\n\n")
assert "wins December 2026 with 25 points" in bot.winner_message(games, "2026-12", today=NEW_YEAR)
assert bot.winner_message(games, "2026-10") is None and "No scores" in bot.month_message(games, "2026-10")
many = [G("2026-12-01", **{f"player{'x' * 60}{i}": 3 for i in range(80)})]
assert len(bot.month_message(many, "2026-12")) <= 2000 and len(bot.alltime_message(many)) <= 2000
at = lambda *a: dt.datetime(*a)
for now, month in ((at(2026, 12, 27, 23), None), (at(2026, 12, 28, 9), None), (at(2026, 12, 28, 12), "2026-12"),
                   (at(2027, 1, 1, 12), "2026-12"), (at(2027, 1, 31, 23), "2026-12"),
                   (at(2027, 2, 1, 11), "2026-12"), (at(2027, 2, 1, 12), "2027-01")):
    assert bot.month_to_announce({"announced": "2026-11"}, now) == month, now
played = [{"date": "2026-12-27"}]
assert bot.current_month(played, dt.date(2026, 12, 28)) == "2026-12"       # nobody has played yet
assert bot.current_month(played + [{"date": "2026-12-28"}], dt.date(2026, 12, 28)) == "2027-01"
assert bot.month_to_announce({"announced": "2026-12"}, at(2027, 1, 5)) is None

async def flow():
    config = {**wordle.DEFAULT_CONFIG, "server_id": "5", "channel_ids": ["7"], "monthly_channel_id": "7"}
    client = bot.WordleBot(config, "x")
    assert {c.name for c in client.tree.get_commands(guild=client.server)} == {"leaderboard", "alltime"}
    bot.STATE_FILE = pathlib.Path(tempfile.mkdtemp()) / "state.json"
    sent, fresh = [], True
    edits = []
    async def edit(content): edits.append(content)
    async def send(text=None, files=None, file=None): sent.append(text or file.filename); return NS(edit=edit)
    bot.render = NS(Failed=render.Failed, boards=lambda html: [b"png"], video=lambda html: __file__)
    async def update(): client.games = games; return fresh
    client.get_channel, client.update = lambda _: NS(send=send), update
    now = at(2026, 12, 28, 10)
    bot.dt = NS(datetime=NS(now=lambda: now), timedelta=dt.timedelta, date=dt.date)
    await client.check.coro(client); assert not sent             # first start posts nothing old
    now = at(2027, 1, 1, 13); fresh = False
    await client.check.coro(client); assert not sent             # waits for fresh results
    fresh = True
    await client.check.coro(client); await client.check.coro(client)
    assert len(sent) == 2 and "December 2026" in sent[0] and sent[1] == "wordle-2026-12.mp4"   # posted once
    assert edits == [sent[0].split("\n")[0]]                     # "on its way" is gone
    def broken(html): raise render.Failed("no browser")
    bot.render.boards = broken; sent.clear()
    await client.show(send, "2026-12", "the text")
    assert sent == ["the text"]                                  # falls back to text
asyncio.run(flow())
print("ok")
