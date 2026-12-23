"""The parts of the demo runner that change captured output before it is shown."""
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "scripts" / "demo"
sys.path.insert(0, str(DEMO))

import run_demo_capture as demo  # noqa: E402


class Sanitize(unittest.TestCase):
    def test_temp_and_repo_paths_are_replaced_in_both_spellings(self):
        tmp = "/scratch/platform-demo-abc"
        rules = demo.path_rules(tmp=tmp, real_tmp="/private" + tmp, repo="/some/parent/qwen-mlx-offline")
        captured = (f"/private{tmp}/ho" f"me/models/m {tmp}/workspace/error.log "
                    "/some/parent/qwen-mlx-offline/bin/qq")
        self.assertEqual(demo.sanitize(captured, rules),
                         "~/models/m /workspace/error.log /workspace/qwen-mlx-offline/bin/qq")


class Ansi(unittest.TestCase):
    def test_html_is_escaped_and_colour_spans_close_on_every_line(self):
        lines = demo.ansi_lines("\x1b[2m<a> one\ntwo\x1b[0m & three")
        self.assertEqual(lines, ['<span class="dim">&lt;a&gt; one</span>',
                                 '<span class="dim">two</span> &amp; three'])

    def test_unknown_escape_codes_are_dropped(self):
        self.assertEqual(demo.ansi_lines("\x1b[?25lhi\x1b[K"), ["hi"])


class Trim(unittest.TestCase):
    def test_short_output_is_untouched(self):
        self.assertEqual(demo.trim("a\nb\nc", head=2, tail=2), "a\nb\nc")

    def test_long_output_says_how_many_lines_were_left_out(self):
        text = "\n".join(str(i) for i in range(10))
        self.assertEqual(demo.trim(text, head=2, tail=2),
                         "0\n1\n[... 6 lines omitted from this view ...]\n8\n9")


def reply(text, **step):
    """Why `text` could not be shown for a step, or None."""
    return demo.problem(demo.step("cmd", **step), step.get("code", 0), text)


class Verdict(unittest.TestCase):
    def test_a_number_in_the_reasoning_is_not_the_answer(self):
        think = "\x1b[2m[thinking] it is 42\x1b[0m\n\n"
        self.assertIsNone(reply(think + "42", expect="42", answer=True))
        self.assertIsNotNone(reply(think + "41", expect="42", answer=True))

    def test_an_answer_step_needs_reasoning_and_a_visible_answer(self):
        self.assertIsNotNone(reply("42", expect="42", answer=True))
        hidden = "\x1b[2m42\x1b[0m\n" + "\n".join(["a"] * 5 + ["42"] + ["b"] * 5)
        self.assertIsNotNone(reply(hidden, expect="42", answer=True, head=1, tail=2))

    def test_proof_that_would_be_trimmed_away_does_not_count(self):
        text = "\n".join(["a"] * 5 + ["PASSED"] + ["b"] * 5)
        self.assertIsNotNone(reply(text, expect="PASSED", head=2, tail=2))

    def test_every_expected_line_and_extra_check_must_hold(self):
        self.assertIsNotNone(reply("one", expect=("one", "two")))
        self.assertIsNotNone(reply("OK (skipped=3)", expect="OK", check=lambda o: o.endswith("\nOK")))
        self.assertIsNotNone(demo.problem(demo.step("cmd", "x", code=1), 0, "x"))


class Safety(unittest.TestCase):
    def test_publishing_stops_at_a_file_it_did_not_make_and_keeps_it(self):
        with tempfile.TemporaryDirectory() as name:
            staging, out = Path(name, "staging"), Path(name, "out")
            (staging / "videos").mkdir(parents=True)
            (staging / "videos" / "01.mp4").write_bytes(b"new")
            (out / "videos").mkdir(parents=True)
            (out / "videos" / "holiday.mp4").write_bytes(b"mine")
            with self.assertRaises(SystemExit) as stopped:
                demo.publish(staging, out)
            self.assertIn("holiday.mp4", str(stopped.exception))
            self.assertEqual((out / "videos" / "holiday.mp4").read_bytes(), b"mine")
            self.assertFalse((out / "videos" / "01.mp4").exists())
            (out / "videos" / "holiday.mp4").unlink()
            (out / "videos" / ".DS_Store").write_bytes(b"finder")
            demo.publish(staging, out)
            self.assertEqual((out / "videos" / "01.mp4").read_bytes(), b"new")

    def test_terminate_and_hangup_still_run_the_cleanup(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1])\n"
                "import run_demo_capture as demo\n"
                "demo.exit_on_signals()\n"
                "try:\n    print('ready', flush=True); time.sleep(30)\n"
                "finally:\n    print('cleaned', flush=True)\n")
        for sig in (signal.SIGTERM, signal.SIGHUP):
            p = subprocess.Popen([sys.executable, "-B", "-c", code, str(DEMO)],
                                 stdout=subprocess.PIPE, text=True)
            self.assertEqual(p.stdout.readline().strip(), "ready")
            p.send_signal(sig)
            self.assertIn("cleaned", p.communicate(timeout=10)[0], sig)

    def test_a_signal_the_caller_ignores_stays_ignored(self):
        before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
        try:
            signal.signal(signal.SIGHUP, signal.SIG_IGN)  # as under nohup
            demo.exit_on_signals()
            self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        finally:
            for number, handler in before.items():
                signal.signal(number, handler)

    def test_a_name_with_accents_is_not_hidden_from_the_check(self):
        blocklist = demo.leak_scan.Blocklist({"git-name": ["Zo\u00eb Zimmer"]})
        with self.assertRaises(SystemExit):
            demo.require_clean(blocklist, demo.as_text([{"lines": ["by Zo\u00eb Zimmer"]}]), "x")


if __name__ == "__main__":
    unittest.main()
