"""The Wordle leaderboard bot. Leave it running and it answers in Discord:

    /leaderboard          this month's points (or pick an earlier month)
    /alltime              points since the start, and every monthly winner

After a month ends it posts that month's winner in the Wordle channel. Run wordle.py once first
to connect it. Needs discord.py:  python -m pip install -r requirements.txt
"""
import asyncio
import datetime as dt
import sys
import time

import wordle

try:
    import discord
    from discord import app_commands
    from discord.ext import tasks
except ImportError:
    sys.exit("This needs discord.py. Run:  python -m pip install -r requirements.txt")

STATE_FILE = wordle.HERE / "bot_state.json"
CHECK_EVERY_MINUTES = 10
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def plain(name):
    return discord.utils.escape_markdown(name)


def board(games, limit=15):
    """Ranked lines for a Discord message. Equal points share a rank."""
    lines, rank, last = [], 0, None
    rows = wordle.standings(games)
    for position, (player, row) in enumerate(rows, 1):
        if row["points"] != last:
            rank, last = position, row["points"]
        if position <= limit:
            points = f"{row['points']:,} point" + ("" if row["points"] == 1 else "s")
            lines.append(f"{MEDALS.get(rank, f'{rank}.')} **{plain(player)}** {points} "
                         f"({row['played']} played)")
    if len(rows) > limit:
        lines.append(f"and {len(rows) - limit} more")
    return "\n".join(lines)


def fit(text):
    """Discord refuses messages over 2,000 characters."""
    while len(text) > 2000:
        text = text.rsplit("\n", 1)[0] if "\n" in text else text[:2000]
    return text


def month_message(games, month):
    played = wordle.by_month(games).get(month)
    title = f"**Wordle leaderboard, {wordle.month_name(month)}**"
    return fit(f"{title}\n{board(played)}") if played else f"{title}\nNo scores yet."


def alltime_message(games, today=None):
    if not games:
        return "No Wordle scores yet."
    won = wordle.month_winners(games, today)[-12:][::-1]
    lines = [f"{wordle.month_name(w['month'])}: {plain(' & '.join(w['winners']))}, {w['points']}"
             for w in won]
    text = f"**All-time Wordle leaderboard**\n{board(games)}"
    return fit(text + ("\n\n**Monthly winners**\n" + "\n".join(lines) if lines else ""))


def winner_message(games, month):
    played = wordle.by_month(games).get(month, [])
    names, points = wordle.champions(played)
    if not names:
        return None
    verb = "wins" if len(names) == 1 else "tie for"
    return fit(f"🏆 **{plain(' & '.join(names))}** {verb} {wordle.month_name(month)} with "
               f"{points} points!\n{board(played)}")


def month_to_announce(state, now):
    """The month that just ended, if its winner still has to be posted.

    Waits until noon on the 1st, because the last day's results are posted after midnight.
    """
    last = (now.date().replace(day=1) - dt.timedelta(days=1)).isoformat()[:7]
    if now.day == 1 and now.hour < 12:
        return None
    return last if state.get("announced", "") < last else None


class WordleBot(discord.Client):
    def __init__(self, config, token):
        super().__init__(intents=discord.Intents(guilds=True),
                         allowed_mentions=discord.AllowedMentions.none())
        self.config, self.rest = config, wordle.Discord(token)
        self.server = discord.Object(id=int(config["server_id"]))
        self.tree = app_commands.CommandTree(self)
        self.updating, self.updated_at, self.games = asyncio.Lock(), 0.0, []
        self.add_commands()

    def add_commands(self):
        @self.tree.command(name="leaderboard", guild=self.server,
                           description="Wordle points this month, or in an earlier month")
        @app_commands.describe(month="Leave empty for this month")
        async def leaderboard(interaction: discord.Interaction, month: str = ""):
            await interaction.response.defer()
            await self.update()
            month = month or dt.date.today().isoformat()[:7]
            known = month in wordle.by_month(self.games) or month == dt.date.today().isoformat()[:7]
            await interaction.followup.send(month_message(self.games, month) if known else
                                            "There are no scores for that month. Pick one from the list.")

        @leaderboard.autocomplete("month")
        async def months(_, typed: str):
            choices = [(wordle.month_name(m), m) for m in reversed(wordle.by_month(self.games))]
            return [app_commands.Choice(name=name, value=month) for name, month in choices
                    if typed.casefold() in name.casefold()][:25]

        @self.tree.command(name="alltime", guild=self.server,
                           description="All-time Wordle points and every monthly winner")
        async def alltime(interaction: discord.Interaction):
            await interaction.response.defer()
            await self.update()
            await interaction.followup.send(alltime_message(self.games))

    def read_new(self):
        names = {str(c.id): c.name for c in self.get_all_channels()}
        data = {"read_up_to": {}, "messages": {}, "people": {}, "skipped": {}}
        fresh = True
        try:
            with wordle.OneAtATime():
                data.update(wordle.load(wordle.DATA_FILE, {}))
                found = wordle.scan(self.rest, self.config, names, data, show=False)
                games, _, ids = wordle.tally(data, self.config)
                if games and (found or not self.games):
                    wordle.write_outputs(games, "wordle_wins",
                                         wordle.pictures_for(games, data, ids))
        except wordle.Busy:             # "Update Wordle" is running, so use what is saved
            data.update(wordle.load(wordle.DATA_FILE, {}))
            games, fresh = wordle.tally(data, self.config)[0], False
        return games, fresh

    async def update(self):
        """Read new messages unless that happened in the last minute. False if it couldn't."""
        async with self.updating:
            if self.updated_at and time.monotonic() - self.updated_at < 60:
                return True
            try:
                self.games, fresh = await asyncio.to_thread(self.read_new)
            except Exception as problem:        # stay online and answer from the last good results
                print(f"Couldn't read new messages: {problem}")
                return False
            if fresh:
                self.updated_at = time.monotonic()
            return fresh

    async def setup_hook(self):
        await self.tree.sync(guild=self.server)

    async def on_ready(self):
        print(f"{self.user} is online. Leave this window open.")
        channel = self.get_channel(int(self.config["monthly_channel_id"]))
        if not channel:
            print("It can't see the channel for monthly winners. Check monthly_channel_id in "
                  "config.json.")
        elif not channel.permissions_for(channel.guild.me).send_messages:
            print(f"It can't post in #{channel.name}. Ask an admin to give it Send Messages there, "
                  "or monthly winners won't be posted.")
        else:
            print(f"Monthly winners will be posted in #{channel.name}.")
        if not self.check.is_running():
            self.check.start()

    @tasks.loop(minutes=CHECK_EVERY_MINUTES)
    async def check(self):
        fresh = await self.update()
        state = wordle.load(STATE_FILE, {})
        now = dt.datetime.now()
        if not state:       # first start: only announce months that end from now on
            last = (now.date().replace(day=1) - dt.timedelta(days=1)).isoformat()[:7]
            wordle.save(STATE_FILE, {"announced": last})
            return
        month = month_to_announce(state, now)
        if not month or not fresh:
            return
        text = winner_message(self.games, month)
        channel = self.get_channel(int(self.config["monthly_channel_id"]))
        if text:
            if not channel:
                return
            try:
                await channel.send(text)
            except discord.HTTPException as problem:
                print(f"Couldn't post the {wordle.month_name(month)} winner, will try again: {problem}")
                return
        wordle.save(STATE_FILE, {"announced": month})


def prepare():
    with wordle.OneAtATime():
        config = {**wordle.DEFAULT_CONFIG, **wordle.load(wordle.CONFIG_FILE, {})}
        _, names = wordle.connect(config)
        if str(config.get("monthly_channel_id") or "") not in names:
            chosen = config["channel_ids"]
            config["monthly_channel_id"] = next(
                (c for c in chosen if "wordle" in names.get(c, "").lower()), chosen[-1])
            wordle.save(wordle.CONFIG_FILE, config)
    return config, wordle.get_token()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        settings, secret = prepare()
        WordleBot(settings, secret).run(secret, log_level=30)
    except wordle.Stop as problem:
        sys.exit(f"\n{problem}")
