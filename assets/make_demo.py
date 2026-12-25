"""Regenerate assets/demo.gif (+ demo.png) from a real scan.

Builds four fixture repos in a temp dir (unpushed+dirty, detached,
never-pushed+stash, clean), runs git-garden on them, and renders the
actual output as a terminal GIF. Requires Pillow (dev only).

    python assets/make_demo.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from git_garden.cli import render_table, sort_statuses  # noqa: E402
from git_garden.core import scan  # noqa: E402

DAY = 86400


def git(repo: Path, *args: str, days_ago: int = 0) -> None:
    env = {**os.environ}
    if days_ago:
        stamp = f"{int(time.time()) - days_ago * DAY} +0000"
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = stamp
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, env=env)


def make(root: Path, name: str, *, days_ago: int, upstream: bool = True) -> Path:
    repo = root / name
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    git(repo, "config", "user.email", "demo@example.com")
    git(repo, "config", "user.name", "Demo")
    (repo / "README.md").write_text("hi\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "init", days_ago=days_ago)
    if upstream:
        bare = root / f".{name}-remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)],
                       check=True)
        git(repo, "remote", "add", "origin", str(bare))
        git(repo, "push", "-q", "-u", "origin", "main")
    return repo


def fixture_output(root: Path) -> list[str]:
    api = make(root, "api-server", days_ago=3)
    (api / "app.py").write_text("print('v2')\n")
    git(api, "add", ".")
    git(api, "commit", "-qm", "v2", days_ago=3)          # unpushed
    (api / "README.md").write_text("changed\n")          # modified
    (api / "scratch.txt").write_text("todo\n")           # untracked

    exp = make(root, "experiments", days_ago=7)
    git(exp, "checkout", "-q", "--detach", "HEAD")       # detached

    blog = make(root, "old-blog", days_ago=240, upstream=False)
    (blog / "README.md").write_text("draft\n")
    git(blog, "stash", "-q")                             # stash, no upstream

    make(root, "notes", days_ago=0)                      # clean

    statuses = sort_statuses(scan([root]), "attention")
    # remotes are hidden dot-dirs in the fixture; drop them from the demo
    statuses = [s for s in statuses if not s.name.startswith(".")]
    return render_table(statuses, total=len(statuses)).splitlines()


def render(lines: list[str], out_dir: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    W, H = 1240, 430
    bg, panel = (13, 17, 23), (22, 27, 34)
    fg, dim, yellow, green, accent = (
        (230, 237, 243), (139, 148, 158), (210, 153, 34),
        (63, 185, 80), (88, 166, 255))
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
    bold_path = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
    try:
        font = ImageFont.truetype(font_path, 21)
        bold = ImageFont.truetype(bold_path, 21)
        title_font = ImageFont.truetype(bold_path, 17)
    except OSError:
        font = bold = title_font = ImageFont.load_default()

    command = "$ git-garden ~/code"
    frames: list[Image.Image] = []

    def frame(typed: int, shown: int, cursor: bool = True) -> Image.Image:
        img = Image.new("RGB", (W, H), bg)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([18, 18, W - 18, H - 18], 14, fill=panel,
                            outline=(48, 54, 61), width=2)
        for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            d.ellipse([42 + i * 30, 40, 58 + i * 30, 56], fill=c)
        d.text((W // 2 - 60, 38), "git-garden", font=title_font, fill=dim)
        y = 92
        d.text((44, y), command[:typed], font=bold, fill=accent)
        if cursor:
            x = 44 + d.textlength(command[:typed], font=bold)
            d.rectangle([x + 3, y + 3, x + 15, y + 25], fill=fg)
        y += 52
        for line in lines[:shown]:
            color = fg
            if line.startswith("!"):
                color = yellow
            elif line.startswith("ok"):
                color = green
            elif "need attention" in line or "needs attention" in line:
                color = dim
            d.text((44, y), line, font=font, fill=color)
            y += 38
        return img

    for typed in range(0, len(command) + 1, 2):      # typing
        frames.append(frame(typed, 0))
    frames.append(frame(len(command), 0))
    for shown in range(1, len(lines) + 1):           # output reveals
        frames.append(frame(len(command), shown, cursor=False))
    hold = frame(len(command), len(lines), cursor=False)
    frames.extend([hold] * 14)                       # hold final frame

    durations = [70] * (len(frames) - 14) + [160] * 14
    frames[0].save(out_dir / "demo.gif", save_all=True,
                   append_images=frames[1:], duration=durations, loop=0,
                   optimize=True)
    hold.save(out_dir / "demo.png")
    print(f"wrote {out_dir/'demo.gif'} ({len(frames)} frames) and demo.png")
    print("\n".join(lines))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        render(fixture_output(Path(tmp)), Path(__file__).parent)
