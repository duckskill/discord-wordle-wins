"""Wordle wins tracker for a Discord server.

    python wordle.py            read new messages, then rebuild the results and animation
    python wordle.py --full     forget what was read and scan every message again
    python wordle.py --offline  rebuild from saved results without contacting Discord
    python wordle.py --days     also list which Wordle day each app summary was counted for
    python wordle.py --demo     build a sample animation from made-up players

Needs Python 3.9 or newer and nothing else. This program only reads messages. bot.py adds
Discord commands and a monthly post on top of it.
"""
import argparse
import base64
import csv
import datetime as dt
import getpass
import json
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
TOKEN_FILE = HERE / "bot_token.txt"      # secret: never share this file
CONFIG_FILE = HERE / "config.json"
DATA_FILE = HERE / "data.json"
PICTURES = HERE / "avatars"              # downloaded profile pictures
API = "https://discord.com/api/v10"
CDN = "https://cdn.discordapp.com/"
# View Channels, Read Message History, Send Messages, Attach Files
INVITE_PERMISSIONS = 1024 + 65536 + 2048 + 32768
POST_UNTIL = 12                          # hours after a puzzle's day that own posts still count
REREAD_DAYS = 3                          # how far back edits and deletions are noticed
DISCORD_EPOCH_MS = 1420070400000
DATA_FORMAT = 3                          # a new number makes the next run read everything again
WORDLE_DAY_ZERO = dt.date(2021, 6, 19)

DEFAULT_CONFIG = {
    "server_id": "",
    "channel_ids": [],
    "start_date": "2021-12-01",          # Wordle score sharing began that month
    "min_players_for_a_win": 1,
    "same_person": {},
    # What each place in a week is worth in the monthly championship, as in Formula 1.
    "week_points": [25, 18, 15, 12, 10, 8, 6, 4, 2, 1],
    # Whether bot.py posts each month's winner, and each week's, by itself.
    "monthly_posts": True,
    "weekly_posts": False,
    # Whether it posts the week's standings every day, once the Wordle app's results are in.
    "daily_posts": False,
}

# "Wordle 1,234 3/6*", "Wordle 215 X/6", "Wordle 1,000 (party emoji) 4/6"
SHARE = re.compile(r"\bWordle\s+#?(\d{1,3}(?:[.,\u00a0\u202f ]?\d{3})*)\b[^\w\n]{1,8}([1-6Xx])/6")
# "(crown) 3/6: <@123> @Some Name"
SUMMARY_LINE = re.compile(r"^[^\w\n]*([1-6Xx])/6\s*:\s*(.+)$", re.M)
QUOTED = re.compile(r"^>>> .*|^> [^\n]*", re.M | re.S)
STREAK = re.compile(r"(\d[\d,]*)\W+day\W+streak", re.I)
MENTION = re.compile(r"<@!?(\d+)>")


class Stop(Exception):
    """A problem the person can fix; shown without a traceback."""


class Busy(Stop):
    """Another window or the bot is updating the saved results."""


class Offline(Stop):
    """Discord can't be reached for now."""


class OneAtATime:
    """Keeps two programs from doing the same job at once, by default updating data.json.

    The system frees the lock if a program crashes.
    """

    def __init__(self, name="wordle.lock", busy="Another Wordle window or the bot is updating "
                 "right now. Try again when it's done."):
        self.name, self.busy = name, busy

    def __enter__(self):
        self.file = open(HERE / self.name, "a+")
        try:
            if sys.platform == "win32":
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise Busy(self.busy)
        return self

    def __exit__(self, *_):
        if sys.platform == "win32":
            import msvcrt
            self.file.seek(0)
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        self.file.close()


# ---------- Discord ----------

class Discord:
    def __init__(self, token):
        self.token = token

    def get(self, path):
        request = urllib.request.Request(API + path, headers={
            "Authorization": "Bot " + self.token,
            "User-Agent": "DiscordBot (https://discord.com, 1.0)",
        })
        for attempt in range(8):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    body = json.load(response)
                    if response.headers.get("X-RateLimit-Remaining") == "0":
                        time.sleep(float(response.headers.get("X-RateLimit-Reset-After", 1)))
                    return body
            except urllib.error.HTTPError as error:
                if error.code == 429:
                    time.sleep(float(error.headers.get("Retry-After", 2)) + 0.25)
                elif error.code >= 500:
                    time.sleep(2 ** min(attempt, 5))
                elif error.code == 401:
                    raise Stop("Discord did not accept the bot token. Delete bot_token.txt and run "
                               "this again with a fresh token.")
                else:
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                time.sleep(2 ** min(attempt, 5))
        raise Offline("Discord is not answering right now. Progress is saved, so just run this again.")


def snowflake(moment):
    return (int(moment.timestamp() * 1000) - DISCORD_EPOCH_MS) << 22


def sent_at(message_id):
    seconds = ((int(message_id) >> 22) + DISCORD_EPOCH_MS) / 1000
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)


# ---------- Reading Wordle messages ----------

def puzzle_for(day):
    return (day - WORDLE_DAY_ZERO).days


def day_of(puzzle):
    return WORDLE_DAY_ZERO + dt.timedelta(days=puzzle)


def message_text(message):
    """All text in a message, including embeds and component blocks."""
    parts = [message.get("content") or ""]
    for embed in message.get("embeds") or []:
        parts += [embed.get("title") or "", embed.get("description") or ""]
        for field in embed.get("fields") or []:
            parts += [field.get("name") or "", field.get("value") or ""]

    def walk(items):
        for item in items or []:
            if isinstance(item.get("content"), str):
                parts.append(item["content"])
            walk(item.get("components"))

    walk(message.get("components"))
    return "\n".join(part for part in parts if part)


def parse(message, local_zone=None):
    """Return (kind, results). Each result is [puzzle, player, guesses]; guesses 7 means X/6.

    A player is a Discord user id, or "@Name" when Discord only gave a plain name.
    """
    text = message_text(message)
    posted = sent_at(message["id"])
    if message["author"].get("bot"):
        rows = SUMMARY_LINE.findall(text)
        if not rows or "result" not in text.lower():
            return ("unread" if rows else None), []
        # Summaries don't say which puzzle they are for, so this is only a first guess.
        # summary_days() works it out once every message is known.
        puzzle = puzzle_for((posted.astimezone(local_zone) - dt.timedelta(hours=12)).date())
        results = []
        for score, names in rows:
            guesses = 7 if score in "Xx" else int(score)
            players = MENTION.findall(names)
            plain = MENTION.sub(" ", names).replace("**", "")
            players += ["@" + n.strip() for n in re.split(r"(?:^|\s)@", plain)[1:] if n.strip()]
            results += [[puzzle, player, guesses] for player in players]
        return "summary", results

    results, late = [], False
    for number, score in SHARE.findall(QUOTED.sub("", text)):
        puzzle = int(re.sub(r"\D", "", number))
        # Skip archive games. Puzzles start up to a day ahead of UTC in the far east.
        if not -2 <= puzzle - puzzle_for(posted.date()) <= 1:
            late = True
            continue
        results.append([puzzle, message["author"]["id"], 7 if score in "Xx" else int(score)])
    if results:
        return "share", results
    return ("late" if late else None), []


def entry_for(message, channel=None):
    """What to save about a message with results: (kind, entry), or (kind, None) without any."""
    kind, results = parse(message)
    if not results:
        return kind, None
    streak = STREAK.search(message_text(message)) if kind == "summary" else None
    return kind, {"kind": kind, "results": results, "channel": channel,
                  "author": message["author"]["id"], "edited": message.get("edited_timestamp"),
                  "streak": int(streak[1].replace(",", "")) if streak else None}


def written_at(message_id, entry):
    """When a saved message got its present text."""
    edited = entry.get("edited")
    return dt.datetime.fromisoformat(edited.replace("Z", "+00:00")) if edited else sent_at(message_id)


def too_late(puzzle, moment, local_zone=None):
    """Whether something posted at a moment comes after a puzzle's deadline, noon the next day."""
    deadline = dt.datetime.combine(day_of(puzzle), dt.time()) + dt.timedelta(hours=24 + POST_UNTIL)
    return moment.astimezone(local_zone).replace(tzinfo=None) > deadline


# ---------- Setup and scanning ----------

def saved_data(full=False):
    """What was read before, or a clean start if it was saved without the details used now."""
    data = load(DATA_FILE, {})
    if full or data.get("format") != DATA_FORMAT:
        data = {"people": data.get("people", {})}       # with the names they had before
    return {"format": DATA_FORMAT, "read_up_to": {}, "messages": {}, "people": {}, "skipped": {},
            **data}


def load(path, default):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1), "utf-8")
    for attempt in range(20):
        try:
            temporary.replace(path)
            return
        except PermissionError:      # Windows refuses while another program is reading the file
            if attempt == 19:
                raise
            time.sleep(0.1)


def get_token():
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text("utf-8").strip()
    print("First run: paste your bot token and press Enter. Nothing appears as you paste.\n"
          "It is saved only in bot_token.txt in this folder.")
    token = getpass.getpass("Bot token: ").strip()
    if not token:
        raise Stop("No token was entered. See README.md for where to find it.")
    return token


def choose(prompt, options, label):
    for number, option in enumerate(options, 1):
        print(f"  {number}. {label(option)}")
    while True:
        picked = re.findall(r"\d+", input(prompt))
        if picked and all(1 <= int(n) <= len(options) for n in picked):
            return [options[int(n) - 1] for n in picked]
        print("Please type a number from the list.")


def connect(config):
    token = get_token()
    discord = Discord(token)
    app = discord.get("/applications/@me")
    TOKEN_FILE.write_text(token, "utf-8")
    if not app.get("flags", 0) & ((1 << 18) | (1 << 19)):
        raise Stop("The bot can't read message text yet. Open\n"
                   f"  https://discord.com/developers/applications/{app['id']}/bot\n"
                   "turn on 'Message Content Intent', save, and run this again.")

    servers = discord.get("/users/@me/guilds")
    if not servers:
        raise Stop("The bot isn't in a server yet. Someone with 'Manage Server' there "
                   "needs to open this link:\n  https://discord.com/oauth2/authorize?client_id="
                   f"{app['id']}&scope=bot&permissions={INVITE_PERMISSIONS}\nThen run this again.")
    if config["server_id"] not in [s["id"] for s in servers]:
        server = servers[0]
        if len(servers) > 1:
            print("Which server?")
            server = choose("Number: ", servers, lambda s: s["name"])[0]
        config["server_id"], config["channel_ids"] = server["id"], []

    channels = [c for c in discord.get(f"/guilds/{config['server_id']}/channels")
                if c["type"] in (0, 5)]
    if not config["channel_ids"]:
        print("Which channels have Wordle results? Pick every channel you've played in.")
        picked = choose("Numbers, separated by spaces: ", channels, lambda c: "#" + c["name"])
        config["channel_ids"] = [c["id"] for c in picked]
        save(CONFIG_FILE, config)
    return discord, {c["id"]: c["name"] for c in channels}


def picture_path(user, member=None, server_id=None):
    """Where Discord keeps someone's profile picture: server picture, own picture, or default."""
    if member and member.get("avatar"):
        return f"guilds/{server_id}/users/{user['id']}/avatars/{member['avatar']}.png"
    if user.get("avatar"):
        return f"avatars/{user['id']}/{user['avatar']}.png"
    return f"embed/avatars/{(int(user['id']) >> 22) % 6}.png"


def picture_data(path):
    """A profile picture as a data: address, downloaded once. The page needs it inside itself,
    because browsers won't save a video that contains pictures from other sites."""
    if not re.fullmatch(r"[\w/]+\.png", path or ""):
        return None
    saved = PICTURES / path.replace("/", "_")
    if not saved.exists():
        request = urllib.request.Request(CDN + path + "?size=128",
                                         headers={"User-Agent": "DiscordBot (https://discord.com, 1.0)"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                image = response.read(2_000_000)
        except OSError:
            return None
        if not image.startswith(b"\x89PNG"):
            return None
        PICTURES.mkdir(exist_ok=True)
        saved.write_bytes(image)
    return "data:image/png;base64," + base64.b64encode(saved.read_bytes()).decode()


def remember(data, user, nick=None):
    names = data["people"].setdefault(user["id"], {})
    for key, value in (("username", user.get("username")),
                       ("global", user.get("global_name")), ("nick", nick)):
        if value:
            names[key] = value
            # App summaries sometimes only have a plain name, so remember who used it when.
            seen = names.setdefault("used", {}).setdefault(value.casefold(), [time.time()] * 2)
            seen[1] = time.time()


def shown_profile(names):
    return [names.get(key) for key in ("nick", "global", "username", "picture")]


def start_of(config):
    """The oldest message id worth reading, from the start_date setting."""
    try:
        day = dt.date.fromisoformat(config["start_date"])
    except (TypeError, ValueError):
        raise Stop('In config.json, write start_date like "2025-01-31".')
    return snowflake(dt.datetime.combine(day, dt.time(), dt.timezone.utc))


def scan(discord, config, channel_names, data, show=True, recheck=True):
    """Read every channel at the same time. Returns how much is new or changed.

    `recheck` also reads the last few days again, to notice edited and deleted messages, and looks
    for new names and profile pictures.
    """
    start, lock, stop = start_of(config), threading.Lock(), threading.Event()
    recent = snowflake(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=REREAD_DAYS))
    status, unreadable = {}, []

    def label(channel):
        return "#" + channel_names.get(channel, channel)

    def show_status():
        if show:
            line = " | ".join(f"{label(c)}: {s['read']:,} read, {s['at']}, {s['found']:,} with results"
                              for c, s in status.items())
            print("\r" + line.ljust(150), end="", flush=True)

    def read_channel(channel):
        # Carry on from last time, or jump ahead if the start date is later than that.
        done = int(data["read_up_to"].get(channel, 0))
        first = max(min(done, recent) if recheck else done, start)
        after, mine, kept = str(first), status[channel], set()

        def after_deadline(entry, moment):
            return entry["kind"] == "share" and all(
                too_late(puzzle, moment) for puzzle, _, _ in entry["results"])

        def settled(message_id, new=None):
            """Own posts can't be changed or taken back once their puzzle's deadline is over."""
            old = data["messages"].get(message_id)
            if not old or not after_deadline(old, dt.datetime.now(dt.timezone.utc)):
                return False
            return not new or after_deadline(new, written_at(message_id, new))

        while not stop.is_set():
            try:
                page = discord.get(f"/channels/{channel}/messages?limit=100&after={after}")
            except urllib.error.HTTPError as error:
                if error.code not in (403, 404):
                    raise
                with lock:
                    mine["at"] = "can't be read"
                    unreadable.append(
                        f"The bot can't read {label(channel)}. If it still exists, give the bot 'View "
                        "Channel' and 'Read Message History' in that channel's permissions.")
                return
            if not page:
                break
            with lock:
                for message in page:
                    kind, entry = entry_for(message, channel)
                    if settled(message["id"], entry):
                        continue
                    if entry:
                        kept.add(message["id"])
                        mine["found"] += data["messages"].get(message["id"]) != entry
                        data["messages"][message["id"]] = entry
                        if kind == "share":
                            remember(data, message["author"])
                        for user in message.get("mentions") or []:
                            remember(data, user)
                    elif kind:
                        data["skipped"][message["id"]] = {
                            "why": kind, "channel": label(channel),
                            "text": message_text(message)[:400]}
                after = max((m["id"] for m in page), key=int)
                mine["read"] += len(page)
                mine["at"] = f"{sent_at(after):%b %Y}"
                data["read_up_to"][channel] = str(max(int(after), done))
                if mine["read"] % 2000 < 100:
                    save(DATA_FILE, data)
                show_status()
        with lock:
            if not stop.is_set():       # everything after `first` was read, so the rest is gone
                gone = [i for i, m in data["messages"].items() if m["channel"] == channel
                        and first < int(i) <= done and i not in kept]
                if gone and not mine["read"]:       # Discord's answer without Read Message History
                    mine["at"] = "can't be read"
                    unreadable.append(f"{label(channel)} looks empty now, so the bot may have lost "
                                      "'Read Message History' there. Its saved results are kept.")
                    return
                gone = [i for i in gone if not settled(i)]
                for message_id in gone:
                    del data["messages"][message_id]
                mine["found"] += len(gone)
            mine["at"] = "stopped" if stop.is_set() else "done"
            show_status()

    for channel in config["channel_ids"]:
        status[channel] = {"read": 0, "found": 0, "at": "starting"}
    with ThreadPoolExecutor(max(1, len(status))) as pool:
        waiting = {pool.submit(read_channel, channel) for channel in status}
        try:
            while waiting:
                finished, waiting = wait(waiting, timeout=0.5, return_when="FIRST_EXCEPTION")
                for one in finished:
                    one.result()
        finally:
            stop.set()          # after an error or Ctrl+C, let the other channels finish their page
    if show:
        print()

    if unreadable and len(unreadable) == len(status):
        raise Stop("\n".join(unreadable))
    for problem in unreadable:
        print(problem)

    found = sum(s["found"] for s in status.values())
    ids = {r[1] for m in data["messages"].values() for r in m["results"] if r[1][0] != "@"}
    unknown = {i for i in ids if "picture" not in data["people"].get(i, {})}
    before = json.dumps([shown_profile(names) for names in data["people"].values()])
    for user_id in sorted(ids if found or recheck else unknown):
        member, user = None, None
        try:
            member = discord.get(f"/guilds/{config['server_id']}/members/{user_id}")
            user = member["user"]
        except urllib.error.HTTPError as error:
            if error.code not in (403, 404):     # 404: they left the server
                raise
            try:
                user = discord.get(f"/users/{user_id}")
            except urllib.error.HTTPError:
                user = {"id": user_id}
        if member:
            data["people"].setdefault(user_id, {}).pop("nick", None)    # it may have been removed
        remember(data, user, member and member.get("nick"))
        data["people"][user_id]["picture"] = picture_path(user, member, config["server_id"])
    save(DATA_FILE, data)
    return found + (before != json.dumps([shown_profile(names) for names in data["people"].values()]))


# ---------- Tallying ----------

def summary_days(messages, own, local_zone=None):
    """Work out which puzzle each of the app's daily summaries is for.

    `messages` are (id, channel, streak, {player: guesses}); `own` has people's own posts, which
    do carry the puzzle number, as {(puzzle, player): guesses}. Returns {id: (puzzle, sure)}.

    Every possible day gets a penalty from three clues, and the cheapest run of days wins:
    - When it was posted. A summary normally comes soon after its day ends.
    - Whether its scores match what people posted themselves.
    - The summaries around it in the same channel. Each is a later puzzle than the one before,
      and the group's streak goes up by one a day.
    A day is sure when every other choice is clearly worse.
    """
    def time_penalty(message_id, puzzle):
        posted = sent_at(message_id).astimezone(local_zone).replace(tzinfo=None)
        ended = dt.datetime.combine(day_of(puzzle) + dt.timedelta(days=1), dt.time())
        hours = (posted - ended).total_seconds() / 3600
        if hours < 0:           # over already only for people further east
            return -hours / 4 + (4 if hours < -12 else 0)
        # "Yesterday" is never two days ago, unless a lot points that way.
        return max(0, hours - 12) / 6 + (4 if hours > 24 else 0)

    def score_penalty(scores, puzzle):
        known = [(own[puzzle, player], guesses) for player, guesses in scores.items()
                 if (puzzle, player) in own]
        return sum(-1.2 if mine == guesses else 3 for mine, guesses in known)

    def step_penalty(before, after, streak_before, streak_after):
        gap = after - before
        if gap < 1:
            return 6
        if not streak_before or not streak_after:
            return 0
        restarted = streak_after < gap
        return 0 if restarted or gap == streak_after - streak_before else 6

    channels = defaultdict(list)
    for message_id, channel, streak, scores in messages:
        first = puzzle_for(sent_at(message_id).astimezone(local_zone).date())
        channels[channel].append((int(message_id), streak, {
            puzzle: time_penalty(message_id, puzzle) + score_penalty(scores, puzzle)
            for puzzle in range(first - 2, first + 1)
            if time_penalty(message_id, puzzle) <= 10}))

    chosen = {}
    for run in channels.values():
        run.sort(key=lambda item: item[0])

        def cheapest(run, backwards):
            """For each summary and day, the lowest penalty of everything before it."""
            totals = [dict.fromkeys(run[0][2], 0)]
            for (_, streak_a, days_a), (_, streak_b, days_b) in zip(run, run[1:]):
                totals.append({b: min(
                    totals[-1][a] + days_a[a] + (step_penalty(b, a, streak_b, streak_a) if backwards
                                                 else step_penalty(a, b, streak_a, streak_b))
                    for a in days_a) for b in days_b})
            return totals

        ahead, behind = cheapest(run, False), cheapest(run[::-1], True)[::-1]
        for (message_id, _, days), before, after in zip(run, ahead, behind):
            ranking = sorted((before[puzzle] + days[puzzle] + after[puzzle], -puzzle)
                             for puzzle in days)
            sure = len(ranking) == 1 or ranking[1][0] - ranking[0][0] >= 1.5
            chosen[str(message_id)] = (-ranking[0][1], sure)
    return chosen


class Results(NamedTuple):
    own: dict           # people's own posts, {(puzzle, name): guesses}; the first post counts
    late: set           # the ones among them that were posted too late for points
    summaries: list     # the app's, [(id, channel, streak, {name: guesses})]
    unclear: dict       # scores under a name several people share, {summary id: [(people, guesses)]}
    ids: dict           # the user id behind each name


def read_results(data, config, local_zone=None):
    """Put names to everyone and sort the results by where they came from."""
    people = data["people"]

    def shown(user_id):
        names = people.get(user_id, {})
        return names.get("nick") or names.get("global") or names.get("username") or user_id

    aliases = {k.casefold(): v for k, v in config["same_person"].items()}
    display_count, ids = defaultdict(set), {}
    for user_id in people:
        display_count[shown(user_id)].add(user_id)

    def owners(plain, message_id):
        """Who a plain name belonged to: whoever used it closest to then, or several if unclear."""
        when, distance = sent_at(message_id).timestamp(), {}
        for user_id, names in people.items():
            known = {**{str(n).casefold(): None for k, n in names.items() if k in
                        ("nick", "global", "username")}, **names.get("used", {})}
            if plain.casefold() in known:
                first, last = known[plain.casefold()] or (when, when)
                distance[user_id] = max(first - when, when - last, 0)
        nearest = min(distance.values(), default=0)
        # Names seen for the first time in the same scan can't be told apart by time.
        return [user_id for user_id, far in distance.items() if far - nearest < 3600]

    def name_of(player):
        name = shown(player)
        if name.casefold() in aliases:
            ids.setdefault(aliases[name.casefold()], player)
            return aliases[name.casefold()]
        if len(display_count[name]) > 1:
            name = f"{name} ({people[player].get('username', player)})"
        ids[name] = player
        return name

    newest_first = sorted(data["messages"].items(), reverse=True,
                          key=lambda item: (written_at(*item), int(item[0])))
    own, late = {}, set()
    for message_id, message in newest_first:
        for puzzle, player, guesses in message["results"] if message["kind"] == "share" else ():
            key = puzzle, name_of(player)
            own[key] = guesses
            on_time = not too_late(puzzle, written_at(message_id, message), local_zone)
            (late.discard if on_time else late.add)(key)

    # Only the Wordle app's summaries count: the bot that posted most of them.
    authors = Counter(message.get("author") for _, message in reversed(newest_first)
                      if message["kind"] == "summary")
    app = authors.most_common(1)[0][0] if authors else None
    summaries, unclear = [], {}
    for message_id, message in newest_first:
        if message["kind"] != "summary" or message.get("author") != app:
            continue
        scores, unclear[message_id] = {}, []
        for _, player, guesses in message["results"]:
            if player[0] != "@":
                scores[name_of(player)] = guesses
                continue
            match = [name_of(user_id) for user_id in owners(player[1:], message_id)]
            if len(set(match)) > 1:
                unclear[message_id].append((match, guesses))
            else:
                scores[match[0] if match else aliases.get(player[1:].casefold(), player[1:])] = guesses
        summaries.append((message_id, message.get("channel"), message.get("streak"), scores))
    return Results(own, late, summaries, unclear, ids)


def tally(data, config, local_zone=None):
    """Merge duplicate posts and work out who won each day.

    People's own posts count for the puzzle number in them, until noon the next day. That way a
    winner can't change once it is announced. The app's summaries count whenever they arrive.
    Returns the games, days with clashing summaries, and the user id behind each name.
    """
    own, late, summaries, unclear, ids = read_results(data, config, local_zone)
    days, clashes, unsure, complete, settled = defaultdict(dict), set(), set(), set(), set()
    for message_id, (puzzle, sure) in summary_days(summaries, own, local_zone).items():
        scores = next(s[3] for s in summaries if s[0] == message_id)
        complete.add(puzzle)
        if not sure:
            unsure.add(puzzle)
        for name, guesses in scores.items():
            if days[puzzle].setdefault(name, guesses) != guesses:
                clashes.add(puzzle)
        # Two people can have the same name. Their own posts tell them apart, or only one is left.
        for people, guesses in unclear[message_id]:
            people = [name for name in people if name not in scores]
            mine = [name for name in people if own.get((puzzle, name)) == guesses]
            silent = [name for name in people if (puzzle, name) not in own]
            if mine or len(silent) == 1:
                scores[(mine or silent)[0]] = days[puzzle][(mine or silent)[0]] = guesses
            else:
                unsure.add(puzzle)
        if sure:
            settled.update((puzzle, name) for name in scores)
    # The app's score beats a typed one, unless that summary might be for another day.
    for (puzzle, name), guesses in own.items():
        if (puzzle, name) not in late and (puzzle, name) not in settled:
            days[puzzle][name] = guesses

    games = []
    for puzzle in sorted(days):
        scores = days[puzzle]
        best = min(scores.values())
        contested = len(scores) >= config["min_players_for_a_win"]
        winners = sorted(p for p, g in scores.items() if g == best and best < 7 and contested)
        games.append({"puzzle": puzzle, "date": day_of(puzzle).isoformat(),
                      "scores": scores, "winners": winners,
                      "sure": puzzle not in unsure, "complete": puzzle in complete})
    return games, clashes, ids


def standings(games):
    """Players with their Wordle points, most first. 1 guess is 6 points, 6 is 1, a miss is 0."""
    table = {}
    for game in games:
        for player, guesses in game["scores"].items():
            row = table.setdefault(player, {"points": 0, "wins": 0, "solved": 0, "played": 0,
                                            "guesses": 0})
            row["points"] += 7 - guesses
            row["played"] += 1
            row["solved"] += guesses < 7
            row["guesses"] += guesses if guesses < 7 else 0
            row["wins"] += player in game["winners"]
    return sorted(table.items(),
                  key=lambda r: (-r[1]["points"], -r[1]["solved"], r[0].casefold()))


def month_name(month):
    return f"{dt.date.fromisoformat(month + '-01'):%B %Y}"


def sunday(date):
    """The last day of the week a date is in. Weeks run Monday to Sunday."""
    day = dt.date.fromisoformat(date)
    return day + dt.timedelta(days=6 - day.weekday())


def settled_day():
    """Today, or until noon still yesterday, because the last results come in after midnight."""
    return (dt.datetime.now() - dt.timedelta(hours=12)).date()


def week_over(end, games, today):
    """Whether a week is final. It waits a day longer if the app's summary of Sunday isn't in."""
    there = any(game["date"] == end.isoformat() and game.get("complete", True) for game in games)
    return end < today - dt.timedelta(days=0 if there else 1)


def week_name(end):
    """Such as 'week 4 of December 2026', for the week that ends on a Sunday."""
    return f"week {(int(end[8:]) - 1) // 7 + 1} of {month_name(end[:7])}"


def last_sunday(month):
    """The day a championship month ends."""
    first = dt.date.fromisoformat(month + "-01")
    last = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    return last - dt.timedelta(days=(last.weekday() + 1) % 7)


def by_month(games):
    """Games grouped by championship month, such as '2026-12', oldest first.

    A week counts for the month its Sunday is in, so a month is made of whole weeks.
    """
    months = defaultdict(list)
    for game in games:
        months[sunday(game["date"]).isoformat()[:7]].append(game)
    return dict(sorted(months.items()))


def ranked(rows, key):
    """Adds each row's place, best first. Equal rows share a place."""
    rows = sorted(rows, key=lambda row: ([-value for value in key(row)],
                                         -row.get("wordle_points", 0), row["player"].casefold()))
    for position, row in enumerate(rows):
        tied = position and key(row) == key(rows[position - 1])
        row["rank"] = rows[position - 1]["rank"] if tied else position + 1
    return rows


def weeks(games, awards=None, today=None):
    """Every week, oldest first:

    {start, end, month, final, all_in, winners, standings: [{player, points, played, solved,
    guesses, rank, award}]}

    `points` are Wordle points. `award` is what the place is worth in the monthly championship;
    tied players each get it in full. In a week that is still going, `final` is False and nobody
    has an award yet. `all_in` is True once the app's results for its Sunday are in.
    """
    awards = DEFAULT_CONFIG["week_points"] if awards is None else awards
    today = today or settled_day()
    grouped = defaultdict(list)
    for game in games:
        grouped[sunday(game["date"])].append(game)
    result = []
    for end, played in sorted(grouped.items()):
        final = week_over(end, played, today)
        rows = ranked([{"player": player, "points": row["points"], "played": row["played"],
                        "solved": row["solved"], "guesses": row["guesses"]}
                       for player, row in standings(played)], lambda row: (row["points"],))
        for row in rows:
            worth = final and row["points"] and row["rank"] <= len(awards)
            row["award"] = awards[row["rank"] - 1] if worth else 0
        result.append({"start": (end - dt.timedelta(days=6)).isoformat(), "end": end.isoformat(),
                       "month": end.isoformat()[:7], "final": final,
                       "all_in": any(game["date"] == end.isoformat() and game.get("complete", True)
                                     for game in played),
                       "winners": [r["player"] for r in rows if r["rank"] == 1 and r["points"]],
                       "standings": rows})
    return result


def championship(games, month, awards=None, today=None):
    """One month's championship:

    {month, final, winners, points, weeks, standings: [{player, points, weeks_won, wordle_points,
    played, solved, guesses, rank}]}

    `points` are championship points from finished weeks. Equal points are split by weeks won, and
    then shared. `weeks` is as in weeks(), including one that is still going.
    """
    today = today or settled_day()
    mine = [week for week in weeks(games, awards, today) if week["month"] == month]
    table = {}
    for week in mine:
        for row in week["standings"]:
            total = table.setdefault(row["player"], {"player": row["player"], "points": 0,
                                                     "weeks_won": 0, "wordle_points": 0, "played": 0,
                                                     "solved": 0, "guesses": 0})
            total["wordle_points"] += row["points"]
            for count in ("played", "solved", "guesses"):
                total[count] += row[count]
            total["points"] += row["award"]
            total["weeks_won"] += week["final"] and row["player"] in week["winners"]
    rows = ranked(table.values(), lambda row: (row["points"], row["weeks_won"]))
    return {"month": month, "final": week_over(last_sunday(month), games, today),
            "weeks": mine, "standings": rows,
            "winners": [r["player"] for r in rows if r["rank"] == 1 and r["points"]],
            "points": rows[0]["points"] if rows else 0}


def month_winners(games, awards=None, today=None):
    """The championships of finished months that have a winner, oldest first."""
    seasons = [championship(games, month, awards, today) for month in by_month(games)]
    return [season for season in seasons if season["final"] and season["winners"]]


def all_time(games, awards=None, today=None):
    """[{player, points, played, solved, average, weeks_won, months_won, rank}] by Wordle points."""
    weekly = [w for week in weeks(games, awards, today) if week["final"] for w in week["winners"]]
    monthly = [w for season in month_winners(games, awards, today) for w in season["winners"]]
    return ranked([{"player": player, "points": row["points"], "played": row["played"],
                    "solved": row["solved"],
                    "average": round(row["guesses"] / row["solved"], 2) if row["solved"] else None,
                    "weeks_won": weekly.count(player), "months_won": monthly.count(player)}
                   for player, row in standings(games)], lambda row: (row["points"],))


def pictures_for(games, data, ids):
    """Everyone's profile pictures."""
    pictures = {}
    for player, _ in standings(games):
        image = picture_data(data["people"].get(ids.get(player), {}).get("picture"))
        if image:
            pictures[player] = image
    return pictures


def page_html(games, pictures, month=None, demo=False, today=None, awards=None):
    """The animation page, for one month or for everything. `games` is always the full list."""
    today = today or settled_day()
    season = championship(games, month, awards, today) if month else None
    if month:
        title = month_name(month)
        crown = f"Most Wordle points in {title.split()[0]}"
    else:
        title, crown = "All time", "All-time leader"
    payload = {
        "games": by_month(games).get(month, []) if month else games,
        "period": {"kind": "month", "month": month, "final": season["final"]} if month
        else {"kind": "all", "final": False},
        "championship": season,
        "weeks": season["weeks"] if month else weeks(games, awards, today),
        "months": [] if month else month_winners(games, awards, today),
        "pictures": pictures, "title": title, "crown": crown, "oneMonth": bool(month), "demo": demo}
    text = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    return (HERE / "animation_template.html").read_text("utf-8").replace("/*DATA*/null", text)


def write_outputs(games, stem, pictures, demo=False, awards=None):
    with open(HERE / f"{stem}.csv", "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["date", "puzzle", "player", "guesses", "points", "won_the_day"])
        for game in games:
            for player, guesses in sorted(game["scores"].items(), key=lambda s: s[1]):
                writer.writerow([game["date"], game["puzzle"], player,
                                 "X" if guesses == 7 else guesses, 7 - guesses,
                                 "yes" if player in game["winners"] else ""])
    target = HERE / f"{stem}.html"
    target.write_text(page_html(games, pictures, demo=demo, awards=awards), "utf-8")
    return target


def demo_games():
    rng = random.Random(7)
    skill = {"Player A": 3.7, "Player B": 3.9, "Player C": 4.0, "Player D": 4.1,
             "Player E": 4.3, "Player F": 4.5}
    games = []
    for puzzle in range(1500, 1680):
        scores = {p: min(7, max(2, round(rng.gauss(mean, 1.0))))
                  for p, mean in skill.items() if rng.random() < 0.8}
        if scores:
            best = min(scores.values())
            games.append({"puzzle": puzzle, "date": day_of(puzzle).isoformat(), "scores": scores,
                          "winners": sorted(p for p, g in scores.items() if g == best < 7)})
    return games


def demo_pictures():
    """Made-up profile pictures: simple animal faces."""
    looks = [("#ffd166", "#e07a3f", "M22 44 L34 12 L56 32Z M106 44 L94 12 L72 32Z"),
             ("#9ad1d4", "#5b7f95", "M20 40 a18 18 0 1 1 30 -14Z M108 40 a18 18 0 1 0 -30 -14Z"),
             ("#f7a1c4", "#fff4f8", "M40 36 Q30 -4 48 4 Q58 14 54 34Z M88 36 Q98 -4 80 4 Q70 14 74 34Z"),
             ("#b8e986", "#4f9d4a", "M34 40 a14 14 0 1 1 26 -8Z M94 40 a14 14 0 1 0 -26 -8Z"),
             ("#c3b1e1", "#6b5b95", "M24 50 L20 16 L52 34Z M104 50 L108 16 L76 34Z"),
             ("#ffb4a2", "#8d5a4a", "M18 56 Q8 22 38 30Z M110 56 Q120 22 90 30Z")]
    pictures = {}
    for name, (back, fur, ears) in zip("ABCDEF", looks):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128">'
               f'<rect width="128" height="128" fill="{back}"/><path d="{ears}" fill="{fur}"/>'
               f'<ellipse cx="64" cy="70" rx="42" ry="38" fill="{fur}"/>'
               '<circle cx="48" cy="64" r="8" fill="#fff"/><circle cx="80" cy="64" r="8" fill="#fff"/>'
               '<circle cx="50" cy="65" r="4" fill="#222"/><circle cx="82" cy="65" r="4" fill="#222"/>'
               '<path d="M54 84 Q64 94 74 84" stroke="#222" stroke-width="4" fill="none" '
               'stroke-linecap="round"/></svg>')
        pictures[f"Player {name}"] = ("data:image/svg+xml;base64,"
                                      + base64.b64encode(svg.encode()).decode())
    return pictures


def show_days(data, config):
    """List every app summary with the day it was counted for and the evidence, without names."""
    games = {game["puzzle"]: game for game in tally(data, config)[0]}
    own, late, summaries, _, _ = read_results(data, config)
    chosen = summary_days(summaries, own)
    differ = sum(own.get((chosen[i][0], name), guesses) != guesses
                 for i, _, _, scores in summaries for name, guesses in scores.items())
    print(f"\n{len(own)} results from own posts, each counted for the puzzle number in it.\n"
          f"{len(late)} of them came after noon the next day, so they got no points.\n"
          f"{differ} differ from the app's score, which counts unless the day is marked ?.\n"
          f"{len(summaries)} app summaries:\n{'posted':18}{'streak':>7}  counted for      "
          "own posts of that day that agree / disagree")
    for message_id, _, streak, scores in sorted(summaries, key=lambda item: int(item[0])):
        puzzle, sure = chosen[message_id]
        same = [own[puzzle, p] == g for p, g in scores.items() if (puzzle, p) in own]
        print(f"{sent_at(message_id).astimezone():%Y-%m-%d %H:%M}  {streak or '-':>7}  "
              f"{day_of(puzzle)}  {'    ' if sure else ' ?  '}{sum(same)} / {len(same) - sum(same)}")
    first, last = min(games), max(games)
    missing = [day_of(p).isoformat() for p in range(first, last) if p not in games]
    print(f"Days with no results at all: {', '.join(missing) or 'none'}")


def report(args):
    config = {**DEFAULT_CONFIG, **load(CONFIG_FILE, {})}
    data = load(DATA_FILE, saved_data()) if args.offline else saved_data(args.full)
    if not args.offline:
        discord, channel_names = connect(config)
        scan(discord, config, channel_names, data)
    games, clashes, ids = tally(data, config)
    if not games:
        raise Stop("No Wordle results found. Check the channels in config.json, or delete that "
                   "file to choose again.")
    page = write_outputs(games, "wordle_wins", pictures_for(games, data, ids),
                         awards=config["week_points"])
    print(f"\n{len(games):,} days of Wordle, {games[0]['date']} to {games[-1]['date']}")
    awards = config["week_points"]
    print(f"{'':24}{'points':>8}{'weeks won':>11}{'months won':>12}{'solved':>8}{'played':>8}"
          f"{'average':>9}")
    for row in all_time(games, awards):
        print(f"{row['player'][:23]:24}{row['points']:>8,}{row['weeks_won']:>11}"
              f"{row['months_won']:>12}{row['solved']:>8}{row['played']:>8}{row['average'] or '-':>9}")
    for month in by_month(games):
        season = championship(games, month, awards)
        print(f"\n{month_name(month)}{'' if season['final'] else ', so far'}")
        for week in season["weeks"]:
            best = week["standings"][0]["points"]
            print(f"  {week['start']} to {week['end']}  "
                  f"{'won by' if week['final'] else 'led by'} {' & '.join(week['winners'])}, "
                  f"{best} Wordle points")
        for row in season["standings"]:
            if row["points"]:
                print(f"  {row['rank']:>3}. {row['player'][:23]:24}{row['points']:>4}"
                      f"{row['weeks_won']:>4} weeks won")
    if args.days:
        show_days(data, config)
    unsure = [game["date"] for game in games if not game["sure"]]
    if unsure:
        print(f"\nPart of the app's summary is a best guess on {len(unsure)} days: {', '.join(unsure)}")
    late = sum(s["why"] == "late" for s in data["skipped"].values())
    unread = len(data["skipped"]) - late
    if late:
        print(f"\nLeft out {late} shares of puzzles that weren't from that day.")
    if unread:
        print(f"\n{unread} bot messages had scores in a layout this doesn't know. "
              "They are under 'skipped' in data.json.")
    if clashes:
        print(f"\n{len(clashes)} days have app summaries that disagree, so their scores may be "
              "off: " + ", ".join(day_of(p).isoformat() for p in sorted(clashes)[:10]))
    return page


def main():
    parser = argparse.ArgumentParser(description="Count Wordle wins from a Discord server.")
    parser.add_argument("--full", action="store_true", help="scan every message again")
    parser.add_argument("--offline", action="store_true", help="rebuild from saved results")
    parser.add_argument("--days", action="store_true", help="show how each summary got its day")
    parser.add_argument("--demo", action="store_true", help="sample animation, made-up players")
    parser.add_argument("--no-open", action="store_true", help="don't open the animation")
    args = parser.parse_args()

    if args.demo:
        page = write_outputs(demo_games(), "demo", demo_pictures(), demo=True)
    elif args.offline:
        page = report(args)
    else:
        with OneAtATime():
            page = report(args)
    print(f"\nAnimation: {page}")
    if not args.no_open:
        webbrowser.open(page.as_uri())


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except Stop as problem:
        sys.exit(f"\n{problem}")
    except KeyboardInterrupt:
        sys.exit("\nStopped. Progress is saved up to the last checkpoint.")
