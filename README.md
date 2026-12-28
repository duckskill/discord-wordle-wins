# Discord Wordle Wins

Find out who is actually the best at Wordle in your Discord server. This reads the scores people
posted, counts who won each day, and makes an animated bar race you can save as a video.

It understands scores shared as text (`Wordle 1,234 3/6`) and the daily results posted by
Discord's Wordle app. The bot only reads messages. It never posts.

**Status:** new. It has been tested on made-up messages, but not yet checked against real posts from
Discord's Wordle app, so counts may be off until that is done.

To see the animation with made-up players, download `demo.html` and open it.

## Setup

You need Python 3.9 or newer. There is nothing else to install.

1. Create an application in the [Discord developer portal](https://discord.com/developers/applications).
2. On its **Bot** page, turn on **Message Content Intent** and save.
3. Press **Reset Token** and copy the token. Treat it like a password.
4. Run `python wordle.py`, or double-click `Update Wordle.bat` on Windows, and paste the token.
5. Someone with **Manage Server** opens the invite link it prints. The bot asks only to view
   channels and read message history.
6. Run it again and pick the channels to read.

The first scan of a busy channel can take a while. If it stops, run it again and it carries on.
After that, each run reads only new messages.

## Commands

| Command | What it does |
|---|---|
| `python wordle.py` | Read new messages, then rebuild the results and animation |
| `python wordle.py --full` | Scan every message again |
| `python wordle.py --offline` | Rebuild from saved results |
| `python wordle.py --demo` | Build the sample animation |

Results go to `wordle_wins.html` and `wordle_wins.csv`.

## How wins are counted

The fewest guesses each day wins, and ties all count. A game that appears in both a person's post
and the app's daily summary counts once. Old puzzles from the archive are left out.

## Settings

`config.json` is created on the first run.

- `start_date`: skips messages before this day, for example `"2025-01-01"`. If you later change it to
  an earlier day, run `python wordle.py --full`.
- `min_players_for_a_win`: set to 2 to ignore days when only one person played.
- `same_person`: joins two names, for example `{"Old Name": "New Name"}`.

## Privacy

Your token, settings and results stay in this folder, and `.gitignore` keeps them out of git.
Ask your server before publishing anyone's scores.

Not affiliated with Discord or The New York Times.

## License

[MIT](LICENSE)
