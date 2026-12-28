"""Turns the animation page into files Discord can show: an MP4 of the race and pictures of the
leaderboard. It uses Edge or Chrome on this computer, without opening a window.

    python render.py                 makes wordle_wins.mp4 and wordle_wins.png from wordle_wins.html
    python render.py demo.html       the same for another page
"""
import base64
import hashlib
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
MADE = HERE / "renders"             # finished videos, so the same race isn't made twice
MOST_BYTES = 9_000_000              # safely under Discord's smallest upload limit


class Failed(Exception):
    """The picture or video couldn't be made."""


@contextmanager
def opened(html):
    """A browser page showing `html`, for anything that wants to draw with it."""
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise Failed("Playwright is missing. Run:  python -m pip install -r requirements.txt")
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as play:
        page_file = Path(folder) / "page.html"
        page_file.write_text(html, "utf-8")
        browser = None
        for channel in ("msedge", "chrome", None):
            try:
                browser = play.chromium.launch(channel=channel)
                break
            except Error:
                continue
        if not browser:
            raise Failed("This needs Microsoft Edge or Google Chrome installed.")
        try:
            page = browser.new_page(locale="en-US", viewport={"width": 1280, "height": 960})
            page.goto(page_file.as_uri() + "#capture")
            yield page
        except Error as problem:
            raise Failed(f"The browser had a problem: {problem}")
        finally:
            browser.close()


@lru_cache(maxsize=8)
def boards(html):
    """The leaderboard as PNG pictures. More than one only for very big servers."""
    with opened(html) as page:
        page.evaluate(RACE)
        return [base64.b64decode(page.evaluate("n => drawBoard(n)", number).split(",", 1)[1])
                for number in range(page.evaluate("boardPages()"))]


# Newer animation pages offer window.race with numbered frames; this gives older ones the same.
RACE = """async () => {
  if (window.race) { await race.ready; return [race.frames, race.fps]; }
  await ready; await document.fonts.ready; playing = false;
  window.race = { draw: i => draw(i / 30) };
  return [Math.floor(TOTAL * 30), 30];
}"""


def video(html):
    """The race as an MP4 small enough to upload. Returns its path."""
    import imageio_ffmpeg
    MADE.mkdir(exist_ok=True)
    target = MADE / (hashlib.sha256(html.encode()).hexdigest()[:24] + ".mp4")
    if target.exists():
        target.touch()
        return target
    with opened(html) as page:
        frames, per_second = page.evaluate(RACE)
        seconds = frames / per_second
        rate = int(min(4_000_000, MOST_BYTES * 8 * 0.9 / seconds))
        # Chats show the first frame before anyone presses play, so start with the podium.
        order = [max(0, frames - 2 * per_second), *range(frames)]
        part = target.with_suffix(".part.mp4")
        with tempfile.TemporaryFile() as errors:
            encoder = subprocess.Popen(
                [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y", "-f", "image2pipe",
                 "-c:v", "mjpeg", "-framerate", str(per_second), "-i", "-",
                 "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                 "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                 "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-maxrate", str(rate),
                 "-bufsize", str(rate * 2), "-movflags", "+faststart", str(part)],
                stdin=subprocess.PIPE, stderr=errors,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                for start in range(0, len(order), 20):
                    for frame in page.evaluate(
                            "order => order.map(i => { race.draw(i); return document"
                            ".getElementById('stage').toDataURL('image/jpeg', 0.93).slice(23); })",
                            order[start:start + 20]):
                        encoder.stdin.write(base64.b64decode(frame))
                encoder.stdin.close()
                code = encoder.wait(120)
            except (OSError, subprocess.TimeoutExpired):
                code = -1
            finally:
                if encoder.poll() is None:
                    encoder.kill()
                    encoder.wait()
            if code:
                errors.seek(0)
                part.unlink(missing_ok=True)
                raise Failed("Couldn't make the video: "
                             + errors.read().decode(errors="replace")[-300:])
    if part.stat().st_size > MOST_BYTES:
        part.unlink()
        raise Failed("The video came out too big for Discord.")
    part.replace(target)
    for old in sorted(MADE.glob("*.mp4"), key=lambda f: f.stat().st_mtime)[:-20]:
        old.unlink(missing_ok=True)
    return target


def main():
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "wordle_wins.html"
    if not source.exists():
        sys.exit("Run wordle.py first, so there is something to show.")
    html = source.read_text("utf-8")
    try:
        for number, picture in enumerate(boards(html), 1):
            name = source.stem + ("" if number == 1 else f"-{number}") + ".png"
            source.with_name(name).write_bytes(picture)
        print("Making the video. This takes about a minute.")
        source.with_suffix(".mp4").write_bytes(video(html).read_bytes())
    except Failed as problem:
        sys.exit(str(problem))
    print(f"Done: {source.with_suffix('.mp4')} and {source.stem}.png")


if __name__ == "__main__":
    main()
