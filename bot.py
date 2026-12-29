"""The Wordle leaderboard bot. Leave it running and it answers in Discord:

    /leaderboard          this month's championship and weekly winners (or an earlier month)
    /week                 this week's Wordle points so far (or an earlier week)
    /alltime              Wordle points since the start, with weeks and months won
    /rules                how scores, weeks and months are decided

/leaderboard and /alltime answer with a picture of the full leaderboard and a video of the race.
After a month ends it posts both, with that month's winner, in the Wordle channel. With weekly_posts
or daily_posts on, it posts each week's winner or the daily standings too. Run wordle.py once first
to connect it. Needs a few packages:  python -m pip install -r requirements.txt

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


def dates_of(week):
    return f"{day_name(week['start'])} to {day_name(week['end'])}"


def find_week(games, end, awards=None, today=None):
    return next((week for week in wordle.weeks(games, awards, today) if week["end"] == end), None)


def week_lines(week):
    return lines_for(week["standings"], lambda row: f", +{row['award']} for the month"
                     if row["award"] else "")


def week_message(games, end, awards=None, today=None):
    week, title = find_week(games, end, awards, today), wordle.week_name(end)
    if not week:
        return f"**Wordle, {title}**\nNo scores yet."
    state = "" if week["final"] else ", final at noon" if week["all_in"] else ", still going"
    return fit(f"**Wordle, {title}** ({dates_of(week)}{state})\n"
               + week_lines(week))


def daily_message(games, date, awards=None, today=None):
    """The standings of a day's week, for when that day's results are in."""
    day, end = dt.date.fromisoformat(date), wordle.sunday(date).isoformat()
    return fit(f"📊 **Standings after {day:%A}, {day:%B} {day.day}**\n"
               + week_message(games, end, awards, today))


def week_winner_message(games, end, awards=None, today=None):
    week = find_week(games, end, awards, today)
    if not week or not week["winners"]:
        return None
    names = week["winners"]
    return fit(f"⭐ **{plain(' & '.join(names))}** {'wins' if len(names) == 1 else 'share'} "
               f"{wordle.week_name(end)} with {amount(week['standings'][0]['points'], 'point')}!\n"
               + week_lines(week))


def current_week(games, today=None):
    """The Sunday of the week being played, or of the last one with scores until someone plays."""
    end = wordle.sunday((today or dt.date.today()).isoformat()).isoformat()
    played = [week["end"] for week in wordle.weeks(games)]
    return end if end in played or not played else played[-1]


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

📣 **The {"winners are" if config["weekly_posts"] else "winner is"}** announced at the same time on \
{"Mondays, with the month's champion after its last Sunday" if config["weekly_posts"] else
 "the Monday after the month's last Sunday"}, or up to a day later if Sunday's results are late.

`/week` shows this week so far, `/leaderboard` shows the championship, and `/alltime` adds up \
everyone's Wordle points since the start.""")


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
    """Every finished month whose winner still has to be posted, oldest first."""
    today = (now - dt.timedelta(hours=12)).date()
    return [season["month"] for season in wordle.month_winners(games, awards, today)
            if season["month"] > state.get("announced", "")]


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

        @self.tree.command(name="week", guild=self.server,
                           description="Wordle points this week so far, for every player")
        @app_commands.describe(week="Leave empty for this week")
        async def week_command(interaction: discord.Interaction, week: str = ""):
            await interaction.response.defer()
            await self.update()
            end = week or current_week(self.games)
            if find_week(self.games, end):
                await self.show(interaction.followup.send, None,
                                week_message(self.games, end, self.awards), week=end)
            else:
                await interaction.followup.send("There are no scores for that week. Pick one from "
                                                "the list." if self.games else "No Wordle scores yet.")

        @week_command.autocomplete("week")
        async def pick_week(_, typed: str):
            choices = [(f"{dates_of(week)}, {week['end'][:4]}", week["end"])
                       for week in reversed(wordle.weeks(self.games))]
            return [app_commands.Choice(name=name, value=end) for name, end in choices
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

    async def show(self, send, month, words, headline="", posted=None, week=None):
        """Send the full leaderboard, then add the race to it once that is ready.

        `words` is the leaderboard as text, used if the pictures can't be made or sent. `posted` is
        called as soon as the leaderboard is up, for posts nobody asked for. A `week`, given as its
        Sunday, has no race.
        """
        kind = "winner" if posted else "month" if month else "alltime"
        if week:
            kind = "weekwinner" if headline.startswith("⭐") else "week"
        cards = tuple(leaderboard.cards(self.games, self.pictures, kind, week or month, self.awards))

        def files(pictures):
            return [discord.File(io.BytesIO(picture), leaderboard.picture_name(number),
                                 description=card.alt)
                    for number, (picture, card) in enumerate(zip(pictures, cards), 1)]

        try:
            async with self.rendering:
                pictures = await asyncio.to_thread(drawn, cards)
            view = leaderboard.layout(cards, headline, "" if week else "The race is on its way.")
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
        if week:
            return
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
            if not recheck and self.updated_at and time.monotonic() - self.updated_at < 60:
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
            elif self.config["daily_posts"]:
                print(f"The week's standings will be posted daily in #{channel.name}.")
            if not self.config["monthly_posts"]:
                print("Monthly winners won't be posted, because monthly_posts is off in config.json.")
            else:
                print(f"Monthly winners will be posted in #{channel.name}.")
        if not self.check.is_running():
            self.check.start()

    def winner_is_up(self, period):
        """Whether this bot already posted something, going by the channel itself: the winner of a
        month ("2026-12") or of the week that ends on a Sunday ("2026-12-27"), or the standings
        after a day ("after 2026-12-28")."""
        if period.startswith("after "):
            end = dt.date.fromisoformat(period[6:])
            icon, name = "📊", f"{end:%A}, {end:%B} {end.day}*"
        elif len(period) > 7:
            end = dt.date.fromisoformat(period)
            icon, name = "⭐", wordle.week_name(period)
        else:
            end = wordle.last_sunday(period)
            icon, name = "🏆", wordle.month_name(period)
        after = wordle.snowflake(dt.datetime.combine(end, dt.time(), dt.timezone.utc))
        while True:
            page = self.rest.get(f"/channels/{self.config['monthly_channel_id']}/messages"
                                 f"?limit=100&after={after}")
            for message in page:
                headline = wordle.message_text(message).split("\n")[0]
                if message["author"]["id"] == str(self.user.id) and name in headline \
                        and headline.startswith(icon):
                    return True
            if len(page) < 100:
                return False
            after = max(int(message["id"]) for message in page)

    @tasks.loop(minutes=CHECK_EVERY_MINUTES)
    async def check(self):
        try:
            await self.post_winners(await self.update(recheck=True))
        except Exception as problem:    # an error here would end the loop, or repeat it right away
            print(f"The check for winners failed, trying again in {CHECK_EVERY_MINUTES} "
                  f"minutes: {problem!r}")

    async def post_winners(self, fresh):
        now = dt.datetime.now()
        if not STATE_FILE.exists():     # first start: only announce months that end from now on
            wordle.save(STATE_FILE, {"announced": month_to_announce({}, now)})
            return
        try:
            state = dict(wordle.load(STATE_FILE, {}))
        except ValueError:              # damaged, so only the newest month, if it isn't up yet
            newest = dt.date.fromisoformat(month_to_announce({}, now) + "-01")
            state = {"announced": (newest - dt.timedelta(days=1)).isoformat()[:7]}
        channel = self.get_channel(int(self.config["monthly_channel_id"]))
        if not fresh or not channel:
            return

        def save(**changes):
            state.update(changes)
            try:
                wordle.save(STATE_FILE, state)
            except OSError as problem:
                print(f"Couldn't save which winners were posted: {problem}")

        due = months_to_announce(state, self.games, now, self.awards) \
            if self.config["monthly_posts"] else []
        if due:
            month, last = due[0], wordle.last_sunday(due[0]).isoformat()
            text = winner_message(self.games, month, self.awards)
            # The month's post also shows its last week, so that week doesn't get its own.
            await self.post_once(channel, month, text, lambda: save(
                announced=month, announced_week=max(last, state.get("announced_week", "")),
                daily=max(last, state.get("daily", ""))), month=month)
            return

        over = [week["end"] for week in wordle.weeks(self.games, self.awards) if week["final"]]
        if over and (not self.config["weekly_posts"] or "announced_week" not in state):
            if state.get("announced_week") != over[-1]:     # so turning it on posts no old weeks
                save(announced_week=over[-1])
        for end in (end for end in over if end > state.get("announced_week", "")):
            text = week_winner_message(self.games, end, self.awards)
            in_month_post = (self.config["monthly_posts"] and end[:7] <= state.get("announced", "")
                             and end == wordle.last_sunday(end[:7]).isoformat())
            if not text or in_month_post:
                save(announced_week=end)
                continue
            await self.post_once(channel, end, text, lambda: save(
                announced_week=end, daily=max(end, state.get("daily", ""))), week=end)
            return

        # Every day, once the app's results are in. After a break only the newest day is posted.
        newest = max((game["date"] for game in self.games if game.get("complete", True)), default="")
        if newest <= state.get("daily", ""):
            return
        if not self.config["daily_posts"] or "daily" not in state:
            save(daily=newest)
            return
        await self.post_once(channel, f"after {newest}", daily_message(self.games, newest, self.awards),
                             lambda: save(daily=newest), week=wordle.sunday(newest).isoformat())

    async def post_once(self, channel, period, text, posted, month=None, week=None):
        # The channel knows best: a post can go through while the answer to it gets lost.
        if await asyncio.to_thread(self.winner_is_up, period):
            posted()
            return
        await self.show(channel.send, month, text, text.split("\n")[0], posted=posted, week=week)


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
