"""The Wordle leaderboard bot. Leave it running and it answers in Discord:

    /leaderboard          this month's championship and weekly winners (or an earlier month)
    /alltime              Wordle points since the start, with weeks and months won
    /rules                how scores, weeks and months are decided

The first two answer with a picture of the full leaderboard and a video of the race. After a month ends it
posts both, with that month's winner, in the Wordle channel. Run wordle.py once first to connect
it. Needs a few packages:  python -m pip install -r requirements.txt

    python bot.py                run in this window
    python bot.py --background   run without a window, writing to bot_log.txt
    python bot.py --check        only make sure it is set up
    python bot.py --stop         stop the bot, wherever it is running
"""
import argparse
import asyncio
import datetime as dt
import io
import sys
import time
from functools import lru_cache

import leaderboard
import render
import wordle

try:
    import aiohttp
    import discord
    from discord import app_commands
    from discord.ext import tasks
except ImportError:
    sys.exit("This needs discord.py. Run:  python -m pip install -r requirements.txt")

STATE_FILE = wordle.HERE / "bot_state.json"
STOP_FILE = wordle.HERE / "bot_stop"
LOG_FILE = wordle.HERE / "bot_log.txt"
CHECK_EVERY_MINUTES = 10
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def plain(name):
    return discord.utils.escape_markdown(name)


def amount(number, word):
    return f"{number:,} {word}" + ("" if number == 1 else "s")


def lines_for(rows, detail):
    def place(row):
        return row["points"] and MEDALS.get(row["rank"]) or f"{row['rank']}."

    return "\n".join(f"{place(row)} **{plain(row['player'])}** "
                     f"{amount(row['points'], 'point')}{detail(row)}" for row in rows)


def fit(text):
    """Discord refuses messages over 2,000 characters."""
    while len(text) > 2000:
        text = text.rsplit("\n", 1)[0] if "\n" in text else text[:2000]
    return text


def day_name(date):
    day = dt.date.fromisoformat(date)
    return f"{day:%b} {day.day}"


def season_text(season):
    """A month's weekly winners and championship standings, with every player."""
    weekly = [f"{day_name(w['start'])} to {day_name(w['end'])}: "
              f"{plain(' & '.join(w['winners'])) or 'nobody'}, {w['standings'][0]['points']}"
              + ("" if w["final"] else " (still going)") for w in season["weeks"]]
    table = lines_for(season["standings"], lambda row: f", {amount(row['weeks_won'], 'week')} won"
                      if row["weeks_won"] else "")
    return "**Weekly winners**\n" + "\n".join(weekly) + "\n\n**Standings**\n" + table


def month_message(games, month, awards=None, today=None):
    title = f"**Wordle championship, {wordle.month_name(month)}**"
    if month not in wordle.by_month(games):
        return f"{title}\nNo scores yet."
    return fit(f"{title}\n{season_text(wordle.championship(games, month, awards, today))}")


def alltime_message(games, awards=None, today=None):
    if not games:
        return "No Wordle scores yet."

    def detail(row):
        won = [amount(row[f"{word}s_won"], word) for word in ("week", "month") if row[f"{word}s_won"]]
        return f", won {' and '.join(won)}" if won else ""

    return fit("**All-time Wordle points**\n" + lines_for(wordle.all_time(games, awards, today), detail))


def winner_message(games, month, awards=None, today=None):
    season = wordle.championship(games, month, awards, today)
    names = season["winners"]
    if not names:
        return None
    verb = "wins" if len(names) == 1 else "share"
    return fit(f"🏆 **{plain(' & '.join(names))}** {verb} {wordle.month_name(month)} with "
               f"{amount(season['points'], 'point')}!\n{season_text(season)}")


def rules_message(config, now=None):
    awards = config["week_points"]
    daily = ", ".join(f"{7 - guesses} for {guesses}" for guesses in range(2, 7))
    noon = (now or dt.datetime.now()).replace(hour=wordle.POST_UNTIL, minute=0, second=0, microsecond=0)
    return fit(f"""**How the Wordle championship works**

🟩 **Every day:** the fewer guesses, the more points. You get 6 points for solving it in 1 guess, then \
{daily}. A miss gets 0.

⭐ **Every week:** the most Wordle points from Monday to Sunday wins the week.

🏆 **Every month:** each week's top {len(awards)} get championship points, like in Formula 1: \
{", ".join(map(str, awards))}. The most championship points wins the month. A week counts toward the \
month its Sunday is in.

🤝 **Ties:** players tied in a week each get the full points for the place they share. A tied month \
goes to whoever won more weeks, and if that's tied too, they share it.

⏰ **Which scores count:** post your result by <t:{int(noon.timestamp())}:t> the day after the puzzle. \
If your post and the Wordle app disagree, the app's score counts.

📣 **The winner** is announced at the same time on the Monday after the month's last Sunday, or up to \
a day later if Sunday's results are late.

`/leaderboard` shows the championship, and `/alltime` adds up everyone's Wordle points since the start.""")


def month_to_announce(state, now):
    """The month that just ended, if its winner still has to be posted.

    A month ends with its last Sunday. This waits until noon on the Monday, because the last day's
    results are posted after midnight.
    """
    day = (now - dt.timedelta(hours=12)).date()
    month = day.isoformat()[:7]
    if wordle.last_sunday(month) >= day:
        month = (day.replace(day=1) - dt.timedelta(days=1)).isoformat()[:7]
    return month if state.get("announced", "") < month else None


def months_to_announce(state, games, now, awards=None):
    """Every finished month whose winner still has to be posted, oldest first.

    A month can wait one more day for the app's summary of its last Sunday.
    """
    newest = month_to_announce({}, now)
    due = []
    for month in wordle.by_month(games):
        last = wordle.last_sunday(month)
        waited = now - dt.timedelta(hours=12) >= dt.datetime.combine(last, dt.time()) + dt.timedelta(days=2)
        there = any(game["date"] == last.isoformat() and game.get("complete", True) for game in games)
        if state.get("announced", "") < month <= newest and (there or waited) \
                and winner_message(games, month, awards):
            due.append(month)
    return due


def current_month(games, today=None):
    """The championship month being played, or the last one with scores until someone plays."""
    month = wordle.sunday((today or dt.date.today()).isoformat()).isoformat()[:7]
    played = list(wordle.by_month(games))
    return month if month in played or not played else played[-1]


@lru_cache(maxsize=8)
def drawn(cards):
    return leaderboard.pngs(cards)


class WordleBot(discord.Client):
    def __init__(self, config, token):
        super().__init__(intents=discord.Intents(guilds=True),
                         allowed_mentions=discord.AllowedMentions.none())
        self.config, self.rest = config, wordle.Discord(token)
        self.awards = config["week_points"]
        self.server = discord.Object(id=int(config["server_id"]))
        self.tree = app_commands.CommandTree(self)
        self.updating, self.updated_at, self.games = asyncio.Lock(), 0.0, []
        self.rendering, self.pictures = asyncio.Lock(), {}
        self.add_commands()

    def add_commands(self):
        @self.tree.command(name="leaderboard", guild=self.server,
                           description="This month's Wordle championship and weekly winners")
        @app_commands.describe(month="Leave empty for this month")
        async def leaderboard(interaction: discord.Interaction, month: str = ""):
            await interaction.response.defer()
            await self.update()
            month = month or current_month(self.games)
            if month in wordle.by_month(self.games):
                await self.show(interaction.followup.send, month,
                                month_message(self.games, month, self.awards))
            elif not self.games:
                await interaction.followup.send("No Wordle scores yet.")
            else:
                await interaction.followup.send("There are no scores for that month. Pick one from "
                                                "the list.")

        @leaderboard.autocomplete("month")
        async def months(_, typed: str):
            choices = [(wordle.month_name(m), m) for m in reversed(wordle.by_month(self.games))]
            return [app_commands.Choice(name=name, value=month) for name, month in choices
                    if typed.casefold() in name.casefold()][:25]

        @self.tree.command(name="alltime", guild=self.server,
                           description="All-time Wordle points, with weeks and months won")
        async def alltime(interaction: discord.Interaction):
            await interaction.response.defer()
            await self.update()
            if self.games:
                await self.show(interaction.followup.send, None,
                                alltime_message(self.games, self.awards))
            else:
                await interaction.followup.send(alltime_message(self.games, self.awards))

        @self.tree.command(name="rules", guild=self.server,
                           description="How the weekly winners and the monthly champion are decided")
        async def rules(interaction: discord.Interaction):
            await interaction.response.send_message(rules_message(self.config))

    async def show(self, send, month, words, headline="", posted=None):
        """Send the full leaderboard, then add the race to it once that is ready.

        `words` is the leaderboard as text, used if the pictures can't be made or sent. `posted` is
        called as soon as the leaderboard is up, and marks the monthly winner's post.
        """
        kind = "winner" if posted else "month" if month else "alltime"
        cards = tuple(leaderboard.cards(self.games, self.pictures, kind, month, self.awards))

        def files(pictures):
            return [discord.File(io.BytesIO(picture), leaderboard.picture_name(number),
                                 description=card.alt)
                    for number, (picture, card) in enumerate(zip(pictures, cards), 1)]

        try:
            async with self.rendering:
                pictures = await asyncio.to_thread(drawn, cards)
            view = leaderboard.layout(cards, headline, "The race is on its way.")
        except Exception as problem:
            print(f"Couldn't draw the leaderboard: {problem}")
            await send(words)
            if posted:
                posted()
            return
        try:
            message = await send(view=view, files=files(pictures), **({} if posted else {"wait": True}))
        except discord.DiscordServerError:
            raise                       # it may have been posted anyway, so don't send it again
        except discord.HTTPException as problem:
            print(f"Couldn't show the leaderboard picture: {problem}")
            await send(words)
            if posted:
                posted()
            return
        if posted:
            posted()
        # Nothing below may raise: the leaderboard is up, and a retry would post it twice.
        name = f"wordle-{month or 'all-time'}.mp4"
        try:
            html = wordle.page_html(self.games, self.pictures, month, awards=self.awards)
            async with self.rendering:
                video = await asyncio.to_thread(render.video, html)
            try:
                await message.edit(view=leaderboard.layout(cards, headline, video=name),
                                   attachments=files(pictures) + [discord.File(video, name)])
                return
            except discord.HTTPException as problem:
                print(f"Couldn't add the race to the leaderboard, so it goes below: {problem}")
            await send(file=discord.File(video, name))
        except Exception as problem:
            print(f"Couldn't send the race: {problem}")
        try:
            await message.edit(view=leaderboard.layout(cards, headline))
        except Exception as problem:
            print(f"Couldn't finish the leaderboard message: {problem}")

    def read_new(self, recheck):
        names = {str(c.id): c.name for c in self.get_all_channels()}
        fresh = True
        try:
            with wordle.OneAtATime():
                data = wordle.saved_data()
                found = wordle.scan(self.rest, self.config, names, data, show=False, recheck=recheck)
                games, _, ids = wordle.tally(data, self.config)
                if games and (found or not self.pictures):
                    self.pictures = wordle.pictures_for(games, data, ids)
                    wordle.write_outputs(games, "wordle_wins", self.pictures, awards=self.awards)
        except wordle.Busy:             # "Update Wordle" is running, so use what is saved
            data = wordle.saved_data()
            games, fresh = wordle.tally(data, self.config)[0], False
        return games, fresh

    async def update(self, recheck=False):
        """Read new messages unless that happened in the last minute. False if it couldn't."""
        async with self.updating:
            if self.updated_at and time.monotonic() - self.updated_at < 60:
                return True
            try:
                self.games, fresh = await asyncio.to_thread(self.read_new, recheck)
            except Exception as problem:        # stay online and answer from the last good results
                print(f"Couldn't read new messages: {problem}")
                return False
            if fresh:
                self.updated_at = time.monotonic()
            return fresh

    async def setup_hook(self):
        await self.tree.sync(guild=self.server)
        self.watcher = asyncio.create_task(self.watch_for_stop())

    async def watch_for_stop(self):
        while not STOP_FILE.exists():
            await asyncio.sleep(2)
        print("Stopping.")
        await self.close()

    async def on_ready(self):
        print(f"{self.user} is online.")
        channel = self.get_channel(int(self.config["monthly_channel_id"]))
        if not channel:
            print("It can't see the channel for monthly winners. Check monthly_channel_id in "
                  "config.json.")
        else:
            allowed = channel.permissions_for(channel.guild.me)
            missing = [name for name, has in (("Send Messages", allowed.send_messages),
                                              ("Attach Files", allowed.attach_files)) if not has]
            if missing:
                print(f"In #{channel.name} it is missing {' and '.join(missing)}. Ask an admin to "
                      "allow that, or monthly winners won't be posted properly.")
            elif not self.config["monthly_posts"]:
                print("Monthly winners won't be posted, because monthly_posts is off in config.json.")
            else:
                print(f"Monthly winners will be posted in #{channel.name}.")
        if not self.check.is_running():
            self.check.start()

    def winner_is_up(self, month):
        """Whether this bot already posted a month's winner, going by the channel itself."""
        after = wordle.snowflake(dt.datetime.combine(wordle.last_sunday(month), dt.time(),
                                                     dt.timezone.utc))
        while True:
            page = self.rest.get(f"/channels/{self.config['monthly_channel_id']}/messages"
                                 f"?limit=100&after={after}")
            for message in page:
                headline = wordle.message_text(message).split("\n")[0]
                if message["author"]["id"] == str(self.user.id) and headline.startswith("🏆") \
                        and wordle.month_name(month) in headline:
                    return True
            if len(page) < 100:
                return False
            after = max(int(message["id"]) for message in page)

    @tasks.loop(minutes=CHECK_EVERY_MINUTES)
    async def check(self):
        try:
            await self.post_winner(await self.update(recheck=True))
        except Exception as problem:    # an error here would end the loop, or repeat it right away
            print(f"The check for a monthly winner failed, trying again in {CHECK_EVERY_MINUTES} "
                  f"minutes: {problem!r}")

    async def post_winner(self, fresh):
        now = dt.datetime.now()
        if not STATE_FILE.exists():     # first start: only announce months that end from now on
            wordle.save(STATE_FILE, {"announced": month_to_announce({}, now)})
            return
        try:
            state = dict(wordle.load(STATE_FILE, {}))
        except ValueError:              # damaged, so only the newest month, if it isn't up yet
            newest = dt.date.fromisoformat(month_to_announce({}, now) + "-01")
            state = {"announced": (newest - dt.timedelta(days=1)).isoformat()[:7]}
        if not self.config["monthly_posts"] or not fresh:
            return
        due = months_to_announce(state, self.games, now, self.awards)
        channel = self.get_channel(int(self.config["monthly_channel_id"]))
        if not due or not channel:
            return
        month = due[0]

        def posted():
            try:
                wordle.save(STATE_FILE, {"announced": month})
            except OSError as problem:
                print(f"Couldn't save that {wordle.month_name(month)} was posted: {problem}")

        # The channel knows best: a post can go through while the answer to it gets lost.
        if await asyncio.to_thread(self.winner_is_up, month):
            posted()
            return
        text = winner_message(self.games, month, self.awards)
        await self.show(channel.send, month, text, text.split("\n")[0], posted=posted)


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


def only_copy():
    return wordle.OneAtATime("bot.lock", "The Wordle bot is already running. If it's in a window, "
                             "close that window first.")


async def go_online(config, token):
    async with WordleBot(config, token) as client:
        await client.start(token)


def run_politely():
    """On Windows, let games and other programs go first, also while a video is being made."""
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)     # below normal


def run(background):
    with only_copy():
        STOP_FILE.unlink(missing_ok=True)
        run_politely()
        discord.utils.setup_logging(level=30, root=False)
        while True:
            try:
                asyncio.run(go_online(*prepare()))
                break
            except (wordle.Offline, wordle.Busy, OSError, aiohttp.ClientError,
                    discord.HTTPException, discord.GatewayNotFound) as problem:
                # After Windows starts, the internet may take a while to come up.
                if not background:
                    raise
                print(f"Couldn't connect, trying again in a minute: {problem}")
                for _ in range(30):
                    if STOP_FILE.exists():
                        break
                    time.sleep(2)
            if STOP_FILE.exists():
                break
        STOP_FILE.unlink(missing_ok=True)


def stop():
    for waited in range(20):
        try:
            with only_copy():
                STOP_FILE.unlink(missing_ok=True)
                print("The bot is stopped." if waited else "The bot wasn't running.")
                return
        except wordle.Busy:
            STOP_FILE.touch()
            time.sleep(2)
    raise wordle.Stop("The bot is still finishing something. It will stop by itself soon.")


class Log:
    """Writes to bot_log.txt with the time in front of each line."""

    def __init__(self):
        big = LOG_FILE.exists() and LOG_FILE.stat().st_size > 500_000
        self.file = open(LOG_FILE, "w" if big else "a", encoding="utf-8", buffering=1)
        self.fresh = True

    def write(self, text):
        for line in text.splitlines(keepends=True):
            if self.fresh and line.strip():
                self.file.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  ")
            self.file.write(line)
            self.fresh = line.endswith("\n")
        return len(text)

    def flush(self):
        self.file.flush()

    def isatty(self):
        return False


def main():
    parser = argparse.ArgumentParser(description="The Wordle leaderboard bot.")
    for name, text in (("--background", "run without a window"), ("--check", "only check setup"),
                       ("--stop", "stop the running bot")):
        parser.add_argument(name, action="store_true", help=text)
    args = parser.parse_args()
    if args.background:
        sys.stdout = sys.stderr = Log()
        # Nobody can answer questions without a window.
        if not (wordle.TOKEN_FILE.exists() and wordle.load(wordle.CONFIG_FILE, {}).get("channel_ids")):
            raise wordle.Stop("Run bot.py in a window once first, to set it up.")
    else:
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if args.stop:
        stop()
    elif args.check:
        with only_copy():
            prepare()
        print("The bot is set up.")
    else:
        run(args.background)


if __name__ == "__main__":
    try:
        main()
    except (wordle.Stop, discord.LoginFailure) as problem:
        print(f"\n{problem}")
        sys.exit(1)
    except KeyboardInterrupt:
        pass
