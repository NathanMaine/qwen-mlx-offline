#!/usr/bin/env python3
"""Run the repo's commands for real in a throwaway HOME and record them.

  python3 scripts/demo/run_demo_capture.py [--venv DIR] [--model DIR] [--out docs/demo]

Every command shown in the screenshots, GIFs and video is executed against a
real mlx_vlm.server on 127.0.0.1, using a small stand-in model (Qwen3-0.6B,
4-bit, about 335 MB). It is not Qwen4. The captured output is then replayed in
showcase.html and recorded with headless Chromium, so the typing speed is not
the model's speed.

Needs: Apple Silicon, a venv with mlx-vlm (install.sh makes one), ffmpeg, and
`pip install playwright pillow && playwright install chromium`.

Nothing is read from your HOME, settings or running servers. The temporary
folder and every process started here are removed on exit.
"""
import argparse
import html
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import leak_scan  # noqa: E402

STAND_IN = "Qwen3-0.6B-4bit"
STAND_IN_REPO = "mlx-community/Qwen3-0.6B-4bit"
STAND_IN_REVISION = "73e3e38d981303bc594367cd910ea6eb48349da8"
VIEW = {"width": 1280, "height": 720}
GIF_LIMIT = 8 * 1024 * 1024
VIDEO_LIMIT = 10 * 1024 * 1024

ERROR_LOG = """\
2026-12-01T09:14:02Z api.acme.example worker[214]: start job=sync-reports user=alex.rivera@acme.example
2026-12-01T09:14:03Z api.acme.example worker[214]: ERROR connect to db.acme.example port 5432 refused
2026-12-01T09:14:03Z api.acme.example worker[214]: retry 1 of 3 in 5s
"""


# --- output transforms (tested in tests/test_demo_runner.py) -----------------

def path_rules(tmp, real_tmp, repo):
    """(found, shown) pairs, longest first so a short path never eats a long one."""
    rules = [(repo, "/workspace/qwen-mlx-offline")]
    for root in {tmp, real_tmp}:
        rules += [(f"{root}/home", "~"), (f"{root}/workspace", "/workspace"), (root, "/tmp/demo")]
    return sorted(rules, key=lambda r: len(r[0]), reverse=True)


def sanitize(text, rules):
    for found, shown in rules:
        text = text.replace(found, shown)
    return text


ANSI_CLASSES = {"1": "bold", "2": "dim", "31": "red", "32": "green", "33": "yellow", "36": "cyan"}
ESCAPE = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])")


def ansi_lines(text):
    """One HTML string per line. Spans are closed and reopened across lines."""
    lines, line, active = [], [], []

    def emit(chunk):
        for i, part in enumerate(chunk.split("\n")):
            if i:
                lines.append("".join(line))
                line.clear()
            if part:
                escaped = html.escape(part, quote=False)
                line.append(f'<span class="{" ".join(active)}">{escaped}</span>' if active else escaped)

    pos = 0
    for match in ESCAPE.finditer(text):
        emit(text[pos:match.start()])
        pos = match.end()
        if match.group(2) == "m":
            for code in match.group(1).split(";"):
                if code in ("", "0"):
                    active.clear()
                elif code in ANSI_CLASSES:
                    active.append(ANSI_CLASSES[code])
    emit(text[pos:])
    lines.append("".join(line))
    return lines


def trim(text, head, tail):
    lines = text.split("\n")
    if len(lines) <= head + tail + 1:
        return text
    omitted = len(lines) - head - tail
    return "\n".join(lines[:head] + [f"[... {omitted} lines omitted from this view ...]"] + lines[-tail:])


# --- the storyboard ----------------------------------------------------------

def step(cmd, expect, code=0, env=None, head=16, tail=8, answer=False, check=None):
    """One command and what its output must show, or the run fails.

    answer: `expect` must be in the answer, after the model's reasoning.
    check: a further test of the whole output.
    """
    return {"cmd": cmd, "expect": (expect,) if isinstance(expect, str) else expect, "code": code,
            "env": env or {}, "head": head, "tail": tail, "answer": answer, "check": check}


def problem(s, code, out):
    """Why a captured result cannot be shown, or None."""
    if code != s["code"]:
        return f"exit {code}, wanted {s['code']}"
    plain = ESCAPE.sub("", out)
    views = [out, trim(out, s["head"], s["tail"])]  # all of it, and what will be shown
    if s["answer"]:
        # Reasoning is dimmed and ends with a reset. Without one there was no
        # reasoning; with one, only what follows it is the answer.
        reset = "\x1b[0m"
        views = [v.rsplit(reset, 1)[1] if reset in v else "" for v in views]
    for want in s["expect"]:
        if any(want not in ESCAPE.sub("", v) for v in views):
            return f"{want!r} is not in what would be shown"
    if s["check"] and not s["check"](plain):
        return "the output check failed"
    return None


def storyboard(port, busy_port):
    model = f"~/models/{STAND_IN}"
    return [
        {"id": "startup", "title": "Start the server once", "state": "serving",
         "note": "The model loads a single time and stays resident, listening on 127.0.0.1 only.",
         "steps": [
             step(f"export QWEN_PORT={port} QWEN_MODEL={model}", ""),
             step("qwen-serve start", "ready on"),
             step("qwen-serve status", "serving on"),
             step('curl -s "http://127.0.0.1:$QWEN_PORT/health" | python3 -m json.tool | head -n 6',
                  "loaded_model"),
         ]},
        {"id": "ask", "title": "Ask from the terminal", "state": "serving",
         "note": "qq streams the answer to stdout. It exits non-zero if no answer arrived.",
         "steps": [
             step('qq "What is the capital of France? Answer in one short sentence."', "Paris"),
             step('qq "What color is a clear daytime sky? Answer in one word."', "Blue"),
             step('qq "Write a git commit message for: fix typo in README. Reply with the message only."',
                  "typo"),
         ]},
        {"id": "pipe", "title": "Pipe a file into a question", "state": "serving",
         "note": "stdin is appended to the prompt. The log is synthetic and never leaves the machine.",
         "steps": [
             step("cat error.log", "5432"),
             step('qq "Which port was refused? Answer with the number only." < error.log', "5432"),
         ]},
        {"id": "reasoning", "title": "Control reasoning", "state": "serving",
         "note": "qwen-think sets Qwen Code's local providers. qq has its own --think flag.",
         "steps": [
             step("qwen-think status", "reasoning: OFF"),
             step("qwen-think low", "reasoning ON"),
             step('qq --think "What is 6 times 7? Reply with the number only."', "42", head=8, tail=6,
                  answer=True),
         ]},
        {"id": "offline", "title": "Check the offline claim", "state": "serving",
         "note": "A pass needs a 200 reply from a server started with the Hugging Face Hub disabled.",
         "steps": [
             step("qwen-offline-check 4", "OFFLINE CHECK PASSED"),
         ]},
        {"id": "guardrails", "title": "Failures are loud and safe", "state": "serving",
         "note": "Bad requests leave the running model alone. A program that is not a model server keeps its port.",
         "steps": [
             step('qq -m 4 "Count from one to thirty."', "cut off at 4 tokens"),
             step("QWEN_MODEL= qwen-serve start 8", "model not found", code=1),
             step("qwen-serve status", "serving on"),
             step(f"QWEN_PORT={busy_port} qwen-serve start", "in use by another program", code=1),
             step("qwen-think medium", "does not accept effort", code=2),
             step("HOME=~/cloud-only qwen-think off", "nothing was changed", code=1),
             step("qwen-preflight 4", ("missing ~/models/Qwen4-35B-A3B-4bit", "preflight FAILED"), code=1,
                  check=lambda out: out.count("\u2717") == 1),
         ]},
        {"id": "verify", "title": "Run the tests, then shut down", "state": "stopped",
         "note": "The test suite uses a stub server, so it runs without any model.",
         "steps": [
             step("(cd qwen-mlx-offline && python3 -m unittest discover -s tests 2>&1 | tail -n 4)",
                  "OK", env={"__python__": "1"}, check=lambda out: out.rstrip().endswith("\nOK")),
             step("qwen-serve stop", "stopped"),
             step("qwen-serve status", "not running", code=1),
         ]},
    ]


# --- running it --------------------------------------------------------------

def free_port(taken=()):
    for port in range(45000, 60000):
        port = 45000 + (port - 45000 + os.getpid()) % 15000
        if port in taken:
            continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    sys.exit("demo: no free port between 45000 and 59999")


def provider(base_url, model_id, name):
    return {"modelProviders": {"openai": [{"id": model_id, "name": name, "baseUrl": base_url}]}}


def build_sandbox(tmp, venv, model, port):
    """A HOME that holds only what the demo needs, all of it made up or public."""
    home, work = tmp / "home", tmp / "workspace"
    for d in (home / "models", home / ".venvs", home / ".qwen", home / "cloud-only" / ".qwen",
              work, tmp / "empty"):
        d.mkdir(parents=True)
    (home / ".venvs" / "mlx").symlink_to(venv)
    target = home / "models" / STAND_IN
    if model:
        target.symlink_to(model)
    else:
        print(f"demo: downloading {STAND_IN_REPO} (about 335 MB)")
        subprocess.run([str(venv / "bin" / "hf"), "download", STAND_IN_REPO,
                        "--revision", STAND_IN_REVISION, "--local-dir", str(target)],
                       check=True, timeout=900, stdout=subprocess.DEVNULL,
                       env={**base_env(home), "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1"})
    (work / "error.log").write_text(ERROR_LOG)
    (work / "qwen-mlx-offline").symlink_to(REPO)
    local = provider(f"http://127.0.0.1:{port}/v1", str(target), "Local Qwen (demo)")
    cloud = provider("https://api.acme.example/v1", "acme-cloud", "Cloud model (demo)")
    (home / ".qwen" / "settings.json").write_text(json.dumps(local, indent=2))
    (home / "cloud-only" / ".qwen" / "settings.json").write_text(json.dumps(cloud, indent=2))
    return home, work


def base_env(home):
    return {"HOME": str(home), "PATH": f"{REPO / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin",
            "LANG": "en_US.UTF-8", "TMPDIR": str(home.parent), "CI": "1", "NO_UPDATE_NOTIFIER": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}


def run_step(s, env, work, rules):
    if s["cmd"].startswith("export "):
        for pair in s["cmd"].split()[1:]:
            key, _, value = pair.partition("=")
            env[key] = value.replace("~", env["HOME"], 1) if value.startswith("~") else value
        return {"cmd": s["cmd"], "lines": [], "code": 0}
    run_env = {**env, **s["env"]}
    if run_env.pop("__python__", None):
        run_env["PATH"] = f"{Path(sys.executable).parent}:{run_env['PATH']}"
        for key in ("QWEN_PORT", "QWEN_MODEL"):
            run_env.pop(key, None)
    done = subprocess.run(["bash", "-c", "set -o pipefail; " + s["cmd"]], cwd=work, env=run_env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=900)
    out = sanitize(done.stdout.decode("utf-8", "replace"), rules).rstrip("\n")
    # `head` closing the pipe early is not a failure of the command shown.
    code = 0 if done.returncode == 141 else done.returncode
    wrong = problem(s, code, out)
    if wrong:
        raise SystemExit(f"demo: `{s['cmd']}` did not behave as expected: {wrong}\n"
                         f"{ESCAPE.sub('', out)[-2000:]}")
    out = trim(out, s["head"], s["tail"])
    return {"cmd": s["cmd"], "lines": ansi_lines(out) if out else [], "code": code}


def listening(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def exit_on_signals():
    """A closed terminal or a kill must still stop the server and remove the files."""
    for sig in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(sig) != signal.SIG_IGN:  # nohup asked us to carry on
            signal.signal(sig, lambda number, frame: sys.exit(128 + number))


def capture(args, tmp):
    """Run every scene for real. Returns the scenes with their captured output."""
    port = free_port()
    busy_port = free_port(taken=(port,))
    home, work = build_sandbox(tmp, args.venv, args.model, port)
    env = base_env(home)
    rules = path_rules(str(tmp), os.path.realpath(tmp), str(REPO))
    # Something that is not a model server, to show it is refused and left alone.
    other = subprocess.Popen([sys.executable, "-m", "http.server", str(busy_port), "--bind", "127.0.0.1"],
                             cwd=tmp / "empty", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    scenes = []
    try:
        for scene in storyboard(port, busy_port):
            print(f"demo: running scene '{scene['id']}'")
            results = [run_step(s, env, work, rules) for s in scene["steps"]]
            scenes.append({**scene, "steps": results})
        if other.poll() is not None:
            raise SystemExit("demo: the bystander program did not survive; a script signalled it")
    finally:
        other.terminate()
        other.wait(timeout=10)
        # Port-scoped on purpose: qwen-stop would also stop servers that are not ours.
        # Both ports, in case the busy-port step ever started a server after all.
        for p in (port, busy_port):
            subprocess.run([str(REPO / "bin" / "qwen-serve"), "stop"], timeout=60,
                           env={**env, "QWEN_PORT": str(p)}, stdout=subprocess.DEVNULL)
    left = [p for p in (port, busy_port) if listening(p)]
    if left:
        sys.exit(f"demo: something is still listening on port {left}")
    return scenes, port


def transcript(scenes):
    out = [f"Captured by scripts/demo/run_demo_capture.py. Stand-in model: {STAND_IN}, not Qwen4.", ""]
    for scene in scenes:
        out += [f"## {scene['title']}", ""]
        for s in scene["steps"]:
            out.append(f"demo@platform:/workspace$ {s['cmd']}")
            out += [html.unescape(re.sub(r"<[^>]+>", "", line)) for line in s["lines"]]
            if s["code"]:
                out.append(f"[exit {s['code']}]")
        out.append("")
    return "\n".join(out)


def as_text(scenes):
    # ensure_ascii would turn an accented name into escapes the check cannot read.
    return json.dumps(scenes, ensure_ascii=False)


def publish(staging, out):
    """Copy the new media into place. Nothing already in `out` is ever deleted.

    A file this run did not make stops it: a renamed scene would otherwise
    leave an old picture behind, one that this run never checked.
    """
    new = [f.relative_to(staging) for f in sorted(staging.rglob("*")) if f.is_file()]
    stray = [str(f.relative_to(out))
             for folder in sorted({p.parts[0] for p in new if len(p.parts) > 1})
             for f in sorted((out / folder).rglob("*"))
             if f.is_file() and not f.name.startswith(".") and f.relative_to(out) not in new]
    if stray:
        sys.exit(f"demo: {out} holds files this run did not make: {', '.join(stray)}. "
                 "Move or delete them, then re-run")
    for name in new:
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(staging / name, out / name)


def require_clean(blocklist, text, where):
    found = blocklist.find(text)
    if found:
        raise SystemExit(f"demo: {where} contains {', '.join(found)}; nothing was written for it")


# --- recording ---------------------------------------------------------------

def open_page(context, scenes, port, animate):
    data = json.dumps({"scenes": scenes, "port": port, "model": STAND_IN}).replace("</", "<\\/")
    page = context.new_page()
    page.set_content((HERE / "showcase.html").read_text().replace("/*DATA*/null", data))
    page.evaluate("animate => setup(animate)", animate)
    return page


def screenshots(browser, scenes, port, blocklist, folder):
    context = browser.new_context(viewport=VIEW, device_scale_factor=2)
    page = open_page(context, scenes, port, animate=False)
    names = []
    for i, scene in enumerate(scenes):
        page.evaluate("i => showScene(i)", i)
        require_clean(blocklist, page.inner_text("body"), f"screenshot '{scene['id']}'")
        path = folder / f"{i + 1:02d}-{scene['id']}.png"
        page.screenshot(path=str(path), full_page=True)
        strip_png(path)
        names.append(path)
    context.close()
    return names


def record(browser, scenes, port, blocklist, indexes, folder):
    context = browser.new_context(viewport=VIEW, record_video_dir=str(folder), record_video_size=VIEW)
    page = open_page(context, scenes, port, animate=True)
    for i in indexes:
        page.evaluate("i => showScene(i)", i)
        require_clean(blocklist, page.inner_text("body"), f"video frame of '{scenes[i]['id']}'")
        page.wait_for_timeout(900)
    video = page.video
    context.close()
    return Path(video.path())


def strip_png(path):
    from PIL import Image

    with Image.open(path) as image:
        clean = image.convert("RGB")
    clean.save(path, optimize=True)


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
    except ImportError:
        sys.exit("demo: ffmpeg is required (brew install ffmpeg, or pip install imageio-ffmpeg)")
    return imageio_ffmpeg.get_ffmpeg_exe()


def to_mp4(ffmpeg, source, target):
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(source), "-c:v", "libx264", "-crf", "26",
                    "-vf", "fps=25", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
                    "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact",
                    str(target)], check=True, timeout=600)
    if target.stat().st_size >= VIDEO_LIMIT:
        sys.exit(f"demo: {target.name} is {target.stat().st_size} bytes, over the video limit")


def to_gif(ffmpeg, source, target):
    """Two-pass palette. Steps the frame rate, then the width, down until it fits."""
    for fps, width in ((12, 960), (10, 960), (8, 960), (8, 800), (6, 720)):
        graph = (f"fps={fps},scale={width}:-2:flags=lanczos,split[s0][s1];[s0]palettegen=stats_mode=diff[p];"
                 "[s1][p]paletteuse=dither=bayer:bayer_scale=5")
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(source), "-vf", graph, "-loop", "0",
                        "-map_metadata", "-1", str(target)], check=True, timeout=600)
        if target.stat().st_size < GIF_LIMIT:
            return
    sys.exit(f"demo: {target.name} will not fit under {GIF_LIMIT} bytes")


def render(scenes, port, blocklist, out, tmp, ffmpeg):
    from playwright.sync_api import sync_playwright

    staging = tmp / "media"
    shots, gifs, videos, raw = (staging / n for n in ("screenshots", "gifs", "videos", "raw"))
    for d in (shots, gifs, videos, raw):
        d.mkdir(parents=True)
    ids = [s["id"] for s in scenes]
    clips = {"01-hero-walkthrough": range(len(scenes)),
             "02-offline-check": [ids.index("offline")],
             "03-guardrails": [ids.index("guardrails")]}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            screenshots(browser, scenes, port, blocklist, shots)
            for name, indexes in clips.items():
                print(f"demo: recording {name}")
                webm = record(browser, scenes, port, blocklist, indexes, raw)
                mp4 = videos / f"{name}.mp4"
                to_mp4(ffmpeg, webm, mp4)
                to_gif(ffmpeg, mp4, gifs / f"{name}.gif")
        finally:
            browser.close()
    # The feature clips are GIFs only; one full video is enough.
    for extra in ("02-offline-check", "03-guardrails"):
        (videos / f"{extra}.mp4").unlink()
    text = transcript(scenes)
    require_clean(blocklist, text, "the transcript")
    (staging / "transcript.txt").write_text(text)
    shutil.rmtree(raw)  # our own recordings, inside the temporary folder
    # Only now touch the published media, so a failed run keeps the old set.
    publish(staging, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--venv", type=Path,
                        default=Path(os.environ.get("QWEN_VENV", "~/.venvs/mlx")))
    parser.add_argument("--model", type=Path, help=f"a local copy of {STAND_IN_REPO}; downloaded if omitted")
    parser.add_argument("--out", type=Path, default=REPO / "docs" / "demo")
    args = parser.parse_args()
    args.venv = args.venv.expanduser().resolve()
    if not (args.venv / "bin" / "mlx_vlm.server").is_file():
        sys.exit(f"demo: no mlx_vlm.server in {args.venv}. Run install.sh or pass --venv")
    if args.model:
        args.model = args.model.expanduser().resolve()
        if not (args.model / "config.json").is_file():
            sys.exit(f"demo: no model at {args.model}")
    try:
        import PIL  # noqa: F401
        import playwright  # noqa: F401
    except ImportError:
        sys.exit("demo: pip install playwright pillow && playwright install chromium")
    ffmpeg = find_ffmpeg()
    blocklist = leak_scan.Blocklist.from_machine()
    started = time.monotonic()
    exit_on_signals()
    with tempfile.TemporaryDirectory(prefix="platform-demo-") as name:
        tmp = Path(name)
        scenes, port = capture(args, tmp)
        require_clean(blocklist, as_text(scenes), "the captured output")
        render(scenes, port, blocklist, args.out.resolve(), tmp, ffmpeg)
    for f in sorted(args.out.rglob("*")):
        if f.is_file():
            print(f"demo: {f.stat().st_size:>9,} bytes  {f.relative_to(args.out)}")
    print(f"demo: done in {time.monotonic() - started:.0f} s; temporary files and processes removed")


if __name__ == "__main__":
    main()
