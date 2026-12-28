"""Wordle wins tracker for a Discord server.

    python wordle.py            read new messages, then rebuild the results and animation
    python wordle.py --full     forget what was read and scan every message again
    python wordle.py --offline  rebuild from saved results without contacting Discord
    python wordle.py --demo     build a sample animation from made-up players

Needs Python 3.9 or newer and nothing else. The bot only ever reads messages.
"""
import argparse
import csv
import datetime as dt
import getpass
import json
import random
import re
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOKEN_FILE = HERE / "bot_token.txt"      # secret: never share this file
CONFIG_FILE = HERE / "config.json"
DATA_FILE = HERE / "data.json"
API = "https://discord.com/api/v10"
READ_PERMISSIONS = 1024 + 65536          # View Channels + Read Message History
DISCORD_EPOCH_MS = 1420070400000
WORDLE_DAY_ZERO = dt.date(2021, 6, 19)

DEFAULT_CONFIG = {
    "server_id": "",
    "channel_ids": [],
    "start_date": "2021-12-01",          # Wordle score sharing began that month
    "min_players_for_a_win": 1,
    "same_person": {},
}

# "Wordle 1,234 3/6*", "Wordle 215 X/6", "Wordle 1,000 (party emoji) 4/6"
SHARE = re.compile(r"\bWordle\s+#?(\d{1,3}(?:[.,\u00a0\u202f ]?\d{3})*)\b[^\w\n]{1,8}([1-6Xx])/6")
# "(crown) 3/6: <@123> @Some Name"
SUMMARY_LINE = re.compile(r"^[^\w\n]*([1-6Xx])/6\s*:\s*(.+)$", re.M)
MENTION = re.compile(r"<@!?(\d+)>")


class Stop(Exception):
    """A problem the person can fix; shown without a traceback."""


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
        raise Stop("Discord is not answering right now. Progress is saved, so just run this again.")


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
        # The Wordle app posts just after midnight about the day that ended. Going back 12 hours
        # lands in that day even if the server's midnight is not this computer's midnight.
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
    for number, score in SHARE.findall(text):
        puzzle = int(re.sub(r"\D", "", number))
        # Skip archive games: the puzzle must be about as old as the message.
        if abs(puzzle - puzzle_for(posted.date())) > 2:
            late = True
            continue
        results.append([puzzle, message["author"]["id"], 7 if score in "Xx" else int(score)])
    if results:
        return "share", results
    return ("late" if late else None), []


# ---------- Setup and scanning ----------

def load(path, default):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1), "utf-8")
    temporary.replace(path)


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
                   f"{app['id']}&scope=bot&permissions={READ_PERMISSIONS}\nThen run this again.")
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


def remember(data, user, nick=None):
    names = data["people"].setdefault(user["id"], {})
    for key, value in (("username", user.get("username")),
                       ("global", user.get("global_name")), ("nick", nick)):
        if value:
            names[key] = value


def start_of(config):
    """The oldest message id worth reading, from the start_date setting."""
    try:
        day = dt.date.fromisoformat(config["start_date"])
    except (TypeError, ValueError):
        raise Stop('In config.json, write start_date like "2025-01-31".')
    return snowflake(dt.datetime.combine(day, dt.time(), dt.timezone.utc))


def scan(discord, config, channel_names, data):
    start = start_of(config)
    for channel in config["channel_ids"]:
        name = "#" + channel_names.get(channel, channel)
        # Carry on from last time, or jump ahead if the start date is later than that.
        after, read, found = str(max(int(data["read_up_to"].get(channel, 0)), start)), 0, 0
        while True:
            try:
                page = discord.get(f"/channels/{channel}/messages?limit=100&after={after}")
            except urllib.error.HTTPError as error:
                if error.code in (403, 404):
                    raise Stop(f"The bot can't read {name}. In that channel's permissions, give "
                               "it 'View Channel' and 'Read Message History', then run this again.")
                raise
            if not page:
                break
            for message in page:
                kind, results = parse(message)
                if results:
                    found += 1
                    data["messages"][message["id"]] = {"kind": kind, "results": results}
                    if kind == "share":
                        remember(data, message["author"])
                    for user in message.get("mentions") or []:
                        remember(data, user)
                elif kind:
                    data["skipped"][message["id"]] = {
                        "why": kind, "channel": name, "text": message_text(message)[:400]}
            after = max((m["id"] for m in page), key=int)
            read += len(page)
            data["read_up_to"][channel] = after
            if read % 2000 < 100:
                save(DATA_FILE, data)
            print(f"\r{name}: {read:,} new messages read, up to "
                  f"{sent_at(after):%b %Y}, {found:,} with Wordle results", end="", flush=True)
        save(DATA_FILE, data)
        print(f"\r{name}: {read:,} new messages read, {found:,} with Wordle results" + " " * 24)

    ids = {r[1] for m in data["messages"].values() for r in m["results"] if r[1][0] != "@"}
    for user_id in sorted(ids):
        try:
            member = discord.get(f"/guilds/{config['server_id']}/members/{user_id}")
            remember(data, member["user"], member.get("nick"))
        except urllib.error.HTTPError as error:
            if error.code not in (403, 404):     # 404: they left the server
                raise
            if user_id not in data["people"]:
                try:
                    remember(data, discord.get(f"/users/{user_id}"))
                except urllib.error.HTTPError:
                    pass
    save(DATA_FILE, data)


# ---------- Tallying ----------

def tally(data, config):
    """Merge duplicate posts and work out who won each day."""
    people = data["people"]

    def shown(user_id):
        names = people.get(user_id, {})
        return names.get("nick") or names.get("global") or names.get("username") or user_id

    owners = defaultdict(set)
    for user_id, names in people.items():
        for name in names.values():
            owners[name.casefold()].add(user_id)
    aliases = {k.casefold(): v for k, v in config["same_person"].items()}
    display_count = defaultdict(set)
    for user_id in people:
        display_count[shown(user_id)].add(user_id)

    def player_name(player):
        if player[0] == "@":
            match = owners.get(player[1:].casefold(), ())
            if len(match) != 1:
                return aliases.get(player[1:].casefold(), player[1:])
            player = next(iter(match))
        name = shown(player)
        if name.casefold() in aliases:
            return aliases[name.casefold()]
        if len(display_count[name]) > 1:
            name = f"{name} ({people[player].get('username', player)})"
        return name

    days, summaries = defaultdict(dict), defaultdict(int)
    # Shares come last so a person's own post beats the app's summary of the same game.
    for _, message in sorted(data["messages"].items(),
                             key=lambda item: (item[1]["kind"] == "share", -int(item[0]))):
        if message["kind"] == "summary":
            summaries[message["results"][0][0]] += 1
        for puzzle, player, guesses in message["results"]:
            days[puzzle][player_name(player)] = guesses

    games = []
    for puzzle in sorted(days):
        scores = days[puzzle]
        best = min(scores.values())
        contested = len(scores) >= config["min_players_for_a_win"]
        winners = sorted(p for p, g in scores.items() if g == best and best < 7 and contested)
        games.append({"puzzle": puzzle, "date": day_of(puzzle).isoformat(),
                      "scores": scores, "winners": winners})
    clashes = [puzzle for puzzle, count in summaries.items() if count > 1]
    return games, clashes


def standings(games):
    table = {}
    for game in games:
        for player, guesses in game["scores"].items():
            row = table.setdefault(player, {"wins": 0, "solved": 0, "played": 0, "guesses": 0})
            row["played"] += 1
            row["solved"] += guesses < 7
            row["guesses"] += guesses if guesses < 7 else 0
            row["wins"] += player in game["winners"]
    return sorted(table.items(), key=lambda r: (-r[1]["wins"], -r[1]["solved"], r[0].casefold()))


def write_outputs(games, stem, demo=False):
    with open(HERE / f"{stem}.csv", "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["date", "puzzle", "player", "guesses", "won_the_day"])
        for game in games:
            for player, guesses in sorted(game["scores"].items(), key=lambda s: s[1]):
                writer.writerow([game["date"], game["puzzle"], player,
                                 "X" if guesses == 7 else guesses,
                                 "yes" if player in game["winners"] else ""])
    payload = json.dumps({"games": games, "demo": demo}, ensure_ascii=False).replace("<", "\\u003c")
    page = (HERE / "animation_template.html").read_text("utf-8").replace("/*DATA*/null", payload)
    target = HERE / f"{stem}.html"
    target.write_text(page, "utf-8")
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


def main():
    parser = argparse.ArgumentParser(description="Count Wordle wins from a Discord server.")
    parser.add_argument("--full", action="store_true", help="scan every message again")
    parser.add_argument("--offline", action="store_true", help="rebuild from saved results")
    parser.add_argument("--demo", action="store_true", help="sample animation, made-up players")
    parser.add_argument("--no-open", action="store_true", help="don't open the animation")
    args = parser.parse_args()

    if args.demo:
        page = write_outputs(demo_games(), "demo", demo=True)
    else:
        config = {**DEFAULT_CONFIG, **load(CONFIG_FILE, {})}
        data = {"read_up_to": {}, "messages": {}, "people": {}, "skipped": {}}
        if not args.full:
            data.update(load(DATA_FILE, {}))
        if not args.offline:
            discord, channel_names = connect(config)
            scan(discord, config, channel_names, data)
        games, clashes = tally(data, config)
        if not games:
            raise Stop("No Wordle results found. Check the channels in config.json, or delete that "
                       "file to choose again.")
        page = write_outputs(games, "wordle_wins")
        print(f"\n{len(games):,} days of Wordle, {games[0]['date']} to {games[-1]['date']}")
        print(f"{'':24}{'wins':>6}{'solved':>8}{'played':>8}{'average':>9}")
        for player, row in standings(games):
            average = f"{row['guesses'] / row['solved']:.2f}" if row["solved"] else "-"
            print(f"{player[:23]:24}{row['wins']:>6}{row['solved']:>8}{row['played']:>8}{average:>9}")
        late = sum(s["why"] == "late" for s in data["skipped"].values())
        unread = len(data["skipped"]) - late
        if late:
            print(f"\nLeft out {late} shares of puzzles that weren't from that day.")
        if unread:
            print(f"\n{unread} bot messages had scores in a layout this doesn't know. "
                  "They are under 'skipped' in data.json.")
        if clashes:
            print(f"\n{len(clashes)} days had more than one app summary, so their dates may be off "
                  "by one: " + ", ".join(day_of(p).isoformat() for p in sorted(clashes)[:10]))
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
