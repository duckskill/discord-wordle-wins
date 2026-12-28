"""The Wordle leaderboard bot. Leave it running and it answers in Discord:

    /leaderboard          this month's points (or pick an earlier month)
    /alltime              points since the start, and the monthly winners

Each answer is a picture of the full leaderboard and a video of the race. After a month ends it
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


def board(games, limit=60):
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


def month_games(games, month):
    return wordle.by_month(games).get(month, []) if month else games


class WordleBot(discord.Client):
    def __init__(self, config, token):
        super().__init__(intents=discord.Intents(guilds=True),
                         allowed_mentions=discord.AllowedMentions.none())
        self.config, self.rest = config, wordle.Discord(token)
        self.server = discord.Object(id=int(config["server_id"]))
        self.tree = app_commands.CommandTree(self)
        self.updating, self.updated_at, self.games = asyncio.Lock(), 0.0, []
        self.rendering, self.pictures = asyncio.Lock(), {}
        self.add_commands()

    def add_commands(self):
        @self.tree.command(name="leaderboard", guild=self.server,
                           description="Wordle points this month, or in an earlier month")
        @app_commands.describe(month="Leave empty for this month")
        async def leaderboard(interaction: discord.Interaction, month: str = ""):
            await interaction.response.defer()
            await self.update()
            month = month or dt.date.today().isoformat()[:7]
            if month in wordle.by_month(self.games):
                await self.show(interaction.followup.send, month, month_message(self.games, month))
            elif month == dt.date.today().isoformat()[:7]:
                await interaction.followup.send(month_message(self.games, month))
            else:
                await interaction.followup.send("There are no scores for that month. Pick one from "
                                                "the list.")

        @leaderboard.autocomplete("month")
        async def months(_, typed: str):
            choices = [(wordle.month_name(m), m) for m in reversed(wordle.by_month(self.games))]
            return [app_commands.Choice(name=name, value=month) for name, month in choices
                    if typed.casefold() in name.casefold()][:25]

        @self.tree.command(name="alltime", guild=self.server,
                           description="All-time Wordle points and the monthly winners")
        async def alltime(interaction: discord.Interaction):
            await interaction.response.defer()
            await self.update()
            if self.games:
                await self.show(interaction.followup.send, None, alltime_message(self.games))
            else:
                await interaction.followup.send(alltime_message(self.games))

    async def show(self, send, month, words, headline="", posted=None):
        """Send the full leaderboard, then the race once it is ready.

        `words` is the leaderboard as text, used if the picture can't be made or sent.
        """
        html = wordle.page_html(month_games(self.games, month), self.pictures, month)
        name = f"wordle-{month or 'all-time'}"
        try:
            async with self.rendering:
                pages = await asyncio.to_thread(render.boards, html)
            # The description is what screen readers say.
            files = [discord.File(io.BytesIO(page), f"{name}-{number}.png",
                                  description=words.replace("*", "")[:1024])
                     for number, page in enumerate(pages[:10], 1)]
            waiting = "-# The race is on its way."
            message = await send(f"{headline}\n{waiting}".strip(), files=files, wait=True) \
                if posted is None else await send(f"{headline}\n{waiting}", files=files)
        except (render.Failed, discord.HTTPException) as problem:
            print(f"Couldn't show the leaderboard picture: {problem}")
            await send(words)
            if posted:
                posted()
            return
        if posted:
            posted()
        try:
            async with self.rendering:
                video = await asyncio.to_thread(render.video, html)
            await send(file=discord.File(video, f"{name}.mp4"))
        except (render.Failed, discord.HTTPException) as problem:
            print(f"Couldn't send the race: {problem}")
        await message.edit(content=headline or None)

    def read_new(self):
        names = {str(c.id): c.name for c in self.get_all_channels()}
        data = {"read_up_to": {}, "messages": {}, "people": {}, "skipped": {}}
        fresh = True
        try:
            with wordle.OneAtATime():
                data.update(wordle.load(wordle.DATA_FILE, {}))
                found = wordle.scan(self.rest, self.config, names, data, show=False)
                games, _, ids = wordle.tally(data, self.config)
                if games and (found or not self.pictures):
                    self.pictures = wordle.pictures_for(games, data, ids)
                    wordle.write_outputs(games, "wordle_wins", self.pictures)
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
            headline = text.split("\n")[0]
            try:
                await self.show(channel.send, month, text, headline,
                                posted=lambda: wordle.save(STATE_FILE, {"announced": month}))
                return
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
