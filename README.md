# Discord Wordle Wins

Find out who is actually the best at Wordle in your Discord server. This reads the scores people
posted, keeps monthly and all-time leaderboards, and makes an animated race with everyone's
profile pictures that you can save as a video.

It understands scores shared as text (`Wordle 1,234 3/6`) and the daily results posted by
Discord's Wordle app.

- `wordle.py` reads the scores and builds the animation. It never posts.
- `bot.py` is optional. While it runs, it answers `/leaderboard` and `/alltime` in Discord with the
  leaderboard and the animation, and posts the winner after each month ends.

**Status:** checked against one server's real results. The Wordle app's daily posts are read as covering
the day before they appear, so a day can occasionally be off by one. People's own posts are used to
correct that.

To see the animation with made-up players, download `demo.html` and open it.

## Setup

You need Python 3.9 or newer. Only the bot and its videos need anything else.

1. Create an application in the [Discord developer portal](https://discord.com/developers/applications).
2. On its **Bot** page, turn on **Message Content Intent** and save.
3. Press **Reset Token** and copy the token. Treat it like a password.
4. Run `python wordle.py`, or double-click `Update Wordle.bat` on Windows, and paste the token.
5. Someone with **Manage Server** opens the invite link it prints. The bot asks only to view
   channels, read message history, send messages and attach files.
6. Run it again and pick the channels to read.

The first scan of a busy channel can take a while. If it stops, run it again and it carries on.
After that, each run reads only new messages.

## Commands

| Command | What it does |
|---|---|
| `python wordle.py` | Read new messages, then rebuild the results and animation |
| `python wordle.py --days` | Also list which day each app summary was counted for |
| `python wordle.py --full` | Scan every message again |
| `python wordle.py --offline` | Rebuild from saved results |
| `python wordle.py --demo` | Build the sample animation |

Results go to `wordle_wins.html` and `wordle_wins.csv`.

## The bot

Finish the setup above first. Then double-click `Start Wordle Bot.bat` on Windows, or run:

    python -m pip install -r requirements.txt
    python bot.py

The commands only answer while the bot is running. On Windows, `Run Bot in Background.bat` runs it
without a window and starts it whenever you sign in. `Stop Bot.bat` turns that off, and
`bot_log.txt` shows what it has been doing.

| Command | Answer |
|---|---|
| `/leaderboard` | This month's championship and weekly winners, or an earlier month you pick |
| `/week` | Wordle points this week so far, or in an earlier week you pick |
| `/alltime` | Wordle points since the start, with weeks and months won |
| `/rules` | How scores, weeks and months are decided |

`/leaderboard` and `/alltime` show the full leaderboard, and soon after add a video of the race. At noon on the
Monday after a month's last Sunday, the bot posts both for that month's winner. It waits up to a day
longer if Sunday's results are late. If your computer is off then, it posts when the bot next starts.
The post goes to the first chosen channel with "wordle" in its name. To change that, set
`monthly_channel_id` in `config.json`. The bot needs **Send Messages** and **Attach Files** there.

The videos are made on your computer with Edge or Chrome, without opening a window. To make them
yourself, run `python render.py`.

## Scoring

| Solved in | 1 | 2 | 3 | 4 | 5 | 6 | Missed |
|---|---|---|---|---|---|---|---|
| Points | 6 | 5 | 4 | 3 | 2 | 1 | 0 |

**Weeks** run Monday to Sunday, and the most Wordle points wins the week.

**Months** are a championship scored like Formula 1. Each finished week gives its top ten 25, 18, 15,
12, 10, 8, 6, 4, 2 and 1 points, and the most of those wins the month. A week counts for the month its
Sunday is in. Players tied in a week each get the points for the place they share. If a month is
tied, whoever won more weeks takes it, and otherwise it's shared.

**All time** adds up Wordle points, and shows weeks and months won.

A game that appears in both a person's post and the app's daily summary counts once, with the app's
score. Old puzzles from
the archive are left out.

**Which day a score counts for:** a person's own post has the puzzle number in it, so that decides,
whatever time or time zone they posted from. It counts until noon the next day. The app's daily summaries have no number. Their day comes
from the group's streak, the summaries before and after, scores people also posted themselves, and the
time. If those don't settle it, the program says the day is a best guess.

## Settings

`config.json` is created on the first run.

- `start_date`: skips messages before this day, for example `"2025-01-01"`. If you later change it to
  an earlier day, run `python wordle.py --full`.
- `min_players_for_a_win`: for days won, set to 2 to ignore days when only one person played.
- `week_points`: what each place in a week is worth in the month, best first.
- `monthly_posts`: `false` stops the bot posting monthly winners by itself.
- `weekly_posts`: `true` makes the bot also post each week's winner, at noon on Monday. A month's last
  week is part of the monthly post.
- `daily_posts`: `true` makes the bot post the week's standings every day, within 10 minutes of the Wordle
  app's daily results.
- `same_person`: joins two names, for example `{"Old Name": "New Name"}`.

## Privacy

Your token, settings, results and downloaded profile pictures stay in this folder, and `.gitignore` keeps them out of git.
Ask your server before publishing anyone's scores.

Not affiliated with Discord or The New York Times.

## License

[MIT](LICENSE)
