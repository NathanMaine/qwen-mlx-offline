"""Drive the real shell scripts against a stub server.

    python3 -m unittest discover -s tests

macOS only, standard library only. Each test gets its own HOME and port, and the
scripts run under stock /bin/bash because that is where they used to break.
"""
import argparse
import contextlib
import io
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
import unittest
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BIN = REPO / "bin"
STUB = Path(__file__).resolve().parent / "stub_mlx_server.py"
QWEN4 = "Qwen4-35B-A3B"
QWEN38 = "Qwen3.8-27B"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def executable(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@unittest.skipUnless(sys.platform == "darwin", "the scripts are macOS only")
class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qwen-test-")).resolve()
        self.home = self.tmp / "home"
        self.models = self.home / "models"
        self.port = free_port()
        self.log = self.tmp / "stub.jsonl"
        self.children = []

        venv = self.home / ".venvs" / "mlx" / "bin"
        # The scripts recognise a model server by its command line, so the stub
        # runs under the real server's name.
        self.server_script = self.tmp / "fake" / "mlx_vlm.server"
        self.server_script.parent.mkdir(parents=True)
        self.server_script.symlink_to(STUB)
        executable(venv / "mlx_vlm.server",
                   f'#!/bin/sh\nexec "{sys.executable}" "{self.server_script}" "$@"\n')
        self.fake_runtime(works=True)

        # Fixed hardware facts, so results do not depend on the machine.
        stubs = self.tmp / "stubs"
        executable(stubs / "sysctl", """#!/bin/sh
case "$2" in
  machdep.cpu.brand_string) echo "Apple M5 Max" ;;
  hw.memsize) echo 137438953472 ;;
  sysctl.proc_translated) echo 0 ;;
esac
""")
        executable(stubs / "sw_vers", """#!/bin/sh
case "$1" in -productVersion) echo 26.6.1 ;; -buildVersion) echo 25G76 ;; esac
""")
        # No test may reach the network, or see (let alone kill) a real server.
        executable(stubs / "curl", """#!/bin/sh
case "$*" in *huggingface.co*) exit 7 ;; esac
exec /usr/bin/curl "$@"
""")
        executable(stubs / "pgrep", """#!/bin/sh
[ -n "$STUB_PGREP" ] && echo "$STUB_PGREP" || exit 1
""")
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{stubs}:{BIN}:/usr/bin:/bin:/usr/sbin:/sbin",
            "QWEN_PORT": str(self.port),
            "STUB_LOG": str(self.log),
        }

    def tearDown(self):
        pids = [e["launch"]["pid"] for e in self.entries() if "launch" in e]
        pids += [p.pid for p in self.children]
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        for p in self.children:
            p.wait()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_runtime(self, works, version="9.9.9"):
        """A venv python whose mlx packages import, or do not."""
        site = self.tmp / f"site_{works}_{version}"
        for mod, dist in (("mlx", "mlx"), ("mlx_vlm", "mlx-vlm")):
            (site / mod).mkdir(parents=True, exist_ok=True)
            # Like the real mlx: no __version__ on the top-level package.
            (site / mod / "__init__.py").write_text(
                "" if works else "raise ImportError('broken install')\n")
            info = site / f"{mod}-{version}.dist-info"
            info.mkdir(exist_ok=True)
            (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n")
        executable(self.home / ".venvs" / "mlx" / "bin" / "python",
                   f'#!/bin/sh\nPYTHONPATH="{site}" exec "{sys.executable}" "$@"\n')

    def model(self, name):
        path = self.models / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "config.json").write_text("{}")
        return str(path)

    def serve(self, model, script=None, **env):
        """Start the stub directly, as if someone had already launched a server."""
        self.children.append(subprocess.Popen(
            [sys.executable, str(script or self.server_script),
             "--model", model, "--port", str(self.port)],
            env={**self.env, **env}, stdin=subprocess.DEVNULL))
        for _ in range(100):
            if self.health() is not None:
                return
            time.sleep(0.05)
        self.fail("stub server did not come up")

    def health(self):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=1) as r:
                return json.load(r)
        except OSError:
            return None

    def run_script(self, *cmd, env=None, timeout=60):
        return subprocess.run(list(cmd), env={**self.env, **(env or {})}, timeout=timeout,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def start_in_background(self, quant, **env):
        """Run `qwen-serve start` without waiting; return once the server process exists."""
        self.children.append(subprocess.Popen(
            ["qwen-serve", "start", quant], env={**self.env, **env}, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        for _ in range(100):
            if self.launches():
                return
            time.sleep(0.05)
        self.fail("the server was never launched")

    def entries(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def requests(self):
        return [e["request"] for e in self.entries() if "request" in e]

    def launches(self):
        return [e["launch"] for e in self.entries() if "launch" in e]


class TestQq(Sandbox):
    def test_uses_whatever_model_is_loaded(self):
        loaded = self.model(f"{QWEN4}-4bit")
        self.serve(loaded)
        r = self.run_script("qq", "hello")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.requests()[-1]["model"], loaded)

    def test_server_error_is_one_line_not_a_traceback(self):
        self.serve(self.model(f"{QWEN4}-4bit"), STUB_REJECT="1")
        r = self.run_script("qq", "hello")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("422", r.stderr)

    def test_qwen4_accepts_high_and_refuses_medium(self):
        self.serve(self.model(f"{QWEN4}-4bit"))
        ok = self.run_script("qq", "--think", "--effort", "high", "hello")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(self.requests()[-1]["chat_template_kwargs"]["reasoning_effort"], "high")
        sent = len(self.requests())
        bad = self.run_script("qq", "--think", "--effort", "medium", "hello")
        self.assertEqual(bad.returncode, 2, bad.stderr)
        self.assertEqual(len(self.requests()), sent, "a rejected effort must not be sent")

    def test_qwen38_still_accepts_medium(self):
        self.serve(self.model(f"{QWEN38}-4bit"))
        r = self.run_script("qq", "--think", "--effort", "medium", "hello")
        self.assertEqual(r.returncode, 0, r.stderr)


    def test_starts_the_server_when_none_is_running(self):
        model = self.model(f"{QWEN4}-4bit")
        r = self.run_script("qq", "hi")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.requests()[-1]["model"], model)

    def test_a_failure_mid_stream_is_not_success(self):
        self.serve(self.model(f"{QWEN4}-4bit"), STUB_STREAM_ERROR="1")
        r = self.run_script("qq", "hi")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("out of memory", r.stderr)

    def ask(self, *args, **stub):
        self.serve(self.model(f"{QWEN4}-4bit"), **stub)
        return self.run_script("qq", *args)

    def test_reasoning_that_uses_the_whole_budget_is_not_success(self):
        r = self.ask("--think", "hi", STUB_STREAM="reasoning_only")
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("-m", r.stderr)

    def test_a_cut_off_answer_says_so(self):
        r = self.ask("hi", STUB_STREAM="cut")
        self.assertEqual(r.returncode, 0, r.stderr)  # asking for a short reply is legitimate
        self.assertIn("cut off", r.stderr)
        self.assertEqual(r.stdout, "OFFLINE\n")

    def test_a_dropped_connection_is_not_success(self):
        r = self.ask("hi", STUB_STREAM="dropped")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("before the answer finished", r.stderr)

    def test_a_complete_answer_prints_no_warning(self):
        r = self.ask("hi")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "OFFLINE OK\n", ""))

    def test_effort_without_think_is_not_ignored_silently(self):
        r = self.ask("--effort", "xhigh", "hi")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--think", r.stderr)

    def test_interactive_chat_survives_a_failed_answer(self):
        self.serve(self.model(f"{QWEN4}-4bit"), STUB_STREAM_ERROR="1")
        r = subprocess.run(["qq", "-i"], env=self.env, input="one\ntwo\nexit\n",
                           capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0, "piped turns failed, so the script must know")
        self.assertEqual(r.stderr.count("out of memory"), 2)
        self.assertEqual(len(self.requests()[-1]["messages"]), 1, "a failed turn is not kept")

    def test_waits_for_a_load_in_progress_instead_of_restarting_it(self):
        self.model(f"{QWEN4}-4bit")
        loading = self.model(f"{QWEN4}-8bit")
        self.serve(loading, STUB_LOAD_DELAY="3")
        r = self.run_script("qq", "hi")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(self.requests()[-1]["model"], loading)


    def test_waits_for_a_load_even_when_its_own_default_is_not_downloaded(self):
        loading = self.model(f"{QWEN4}-8bit")
        self.serve(loading, STUB_LOAD_DELAY="3")
        r = self.run_script("qq", "hi")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.requests()[-1]["model"], loading)


class TestLocalAgent(Sandbox):
    def test_each_launcher_passes_its_own_quant(self):
        executable(self.tmp / "stubs" / "qwen", '#!/bin/sh\necho "agent $@"\n')
        for quant in ("4", "8"):
            model = self.model(f"{QWEN4}-{quant}bit")
            r = self.run_script(f"qwen-local-{quant}")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(f"agent -m {model}", r.stdout)


class TestBanners(Sandbox):
    """A banner says where code goes; Qwen Code's own settings decide it."""

    def providers(self, *pairs):
        cfg = self.home / ".qwen" / "settings.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"modelProviders": {"openai": [
            {"id": model, "baseUrl": url} for model, url in pairs]}}))

    def launch(self, script, **env):
        executable(self.tmp / "stubs" / "qwen", '#!/bin/sh\necho launched\n')
        r = self.run_script(script, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("launched", r.stdout)  # a warning never blocks the launch
        return r

    def test_local_warns_when_no_provider_backs_the_banner(self):
        self.model(f"{QWEN4}-4bit")
        self.assertIn("warning", self.launch("qwen-local-4").stderr)  # no settings at all
        # What someone has after setting up 3.8 and then pulling the Qwen4 default.
        self.providers((self.model(f"{QWEN38}-4bit"), f"http://127.0.0.1:{self.port}/v1"))
        self.assertIn("warning", self.launch("qwen-local-4").stderr)

    def test_local_is_quiet_when_the_provider_matches(self):
        model = self.model(f"{QWEN4}-4bit")
        self.providers((model, f"http://localhost:{self.port}/v1"))
        self.assertNotIn("warning", self.launch("qwen-local-4").stderr)

    def test_local_warns_when_the_provider_points_elsewhere(self):
        model = self.model(f"{QWEN4}-8bit")
        self.providers((model, "https://example.invalid/v1"))
        self.assertIn("warning", self.launch("qwen-local-8").stderr)

    def test_spark_checks_the_address_it_prints(self):
        self.serve(self.model("anything"))
        env = {"QWEN_SPARK_HOST": "127.0.0.1", "QWEN_SPARK_PORT": str(self.port)}
        self.providers(("qwen4-35b-a3b-fp8", "http://some-other-box:8000/v1"))
        self.assertIn("warning", self.launch("qwen-spark", **env).stderr)
        self.providers(("qwen4-35b-a3b-fp8", f"http://127.0.0.1:{self.port}/v1"))
        self.assertNotIn("warning", self.launch("qwen-spark", **env).stderr)


class TestProcessSafety(Sandbox):
    """What start and stop are allowed to kill."""

    def unrelated_app(self):
        # Also answers 200 on /health, like plenty of web apps on port 8080.
        self.serve("x", script=STUB)
        return self.children[-1]

    def test_start_leaves_an_unrelated_app_alone(self):
        app = self.unrelated_app()
        self.model(f"{QWEN4}-4bit")
        r = self.run_script("qwen-serve", "start", "4")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("in use", r.stderr)
        self.assertIsNone(app.poll(), "the other app was killed")

    def test_stop_leaves_an_unrelated_app_alone(self):
        app = self.unrelated_app()
        self.run_script("qwen-serve", "stop")
        self.run_script("qwen-stop", env={"STUB_PGREP": str(app.pid)})
        self.assertIsNone(app.poll(), "the other app was killed")

    def test_qwen_stop_still_stops_the_server(self):
        self.serve(self.model(f"{QWEN4}-4bit"))
        r = self.run_script("qwen-stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNotNone(self.children[-1].wait(timeout=10))

    def test_stop_reaches_a_server_that_is_not_listening_yet(self):
        self.model(f"{QWEN4}-4bit")
        self.start_in_background("4", STUB_LISTEN_DELAY="20")
        r = self.run_script("qwen-serve", "stop")
        self.assertIn("stopped", r.stdout)
        with self.assertRaises(ProcessLookupError):
            for _ in range(100):
                os.kill(self.launches()[0]["pid"], 0)
                time.sleep(0.1)


    def test_another_program_on_ipv6_loopback_does_not_block_us(self):
        self.model(f"{QWEN4}-4bit")
        self.run_script("qwen-serve", "start", "4")
        other = subprocess.Popen([sys.executable, "-c", (
            "import socket,time; s=socket.socket(socket.AF_INET6); "
            f"s.bind(('::1',{self.port})); s.listen(); print('up',flush=True); time.sleep(60)")],
            stdout=subprocess.PIPE, text=True)
        self.children.append(other)
        self.assertEqual(other.stdout.readline().strip(), "up")
        self.assertIn(f"{QWEN4}-4bit", self.run_script("qwen-serve", "status").stdout)
        r = self.run_script("qwen-serve", "start", "4")
        self.assertIn("already serving", r.stdout, r.stderr)
        other.stdout.close()

    def test_a_server_that_stopped_answering_is_not_called_loading(self):
        self.serve(self.model(f"{QWEN4}-4bit"))
        os.kill(self.children[-1].pid, signal.SIGSTOP)
        r = self.run_script("qwen-serve", "start", "4")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("qwen-serve stop", r.stderr)
        self.assertIsNone(self.children[-1].poll(), "it may only be busy; do not kill it unasked")


class TestServe(Sandbox):
    def test_starts_without_a_drafter(self):
        r = self.run_script("qwen-serve", "start", "4", env={"QWEN_MODEL": self.model("plain")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("--draft-model", self.launches()[-1]["argv"])

    def test_starts_with_kv_guard_disabled(self):
        env = {"QWEN_MODEL": self.model("plain"), "QWEN_NO_KV_GUARD": "1", "QWEN_NO_MTP": "1"}
        r = self.run_script("qwen-serve", "start", "4", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("--kv-bits", self.launches()[-1]["argv"])

    def test_returns_only_once_the_model_is_loaded(self):
        env = {"QWEN_MODEL": self.model("slow"), "STUB_LOAD_DELAY": "3"}
        r = self.run_script("qwen-serve", "start", "4", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.health()["model_ready"])

    def test_second_start_keeps_the_loaded_server(self):
        self.model(f"{QWEN4}-4bit")
        self.run_script("qwen-serve", "start", "4")
        r = self.run_script("qwen-serve", "start", "4")
        self.assertIn("already serving", r.stdout)
        self.assertEqual(len(self.launches()), 1)
        status = self.run_script("qwen-serve", "status")
        self.assertIn(f"{QWEN4}-4bit", status.stdout)

    def test_server_is_started_offline(self):
        self.model(f"{QWEN4}-4bit")
        self.run_script("qwen-serve", "start", "4")
        self.assertEqual(self.launches()[-1]["HF_HUB_OFFLINE"], "1")

    def test_default_generation_is_qwen4(self):
        expected = self.model(f"{QWEN4}-4bit")
        r = self.run_script("qwen-serve", "start", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.launches()[-1]["model"], expected)

    def test_qwen38_still_selectable_with_its_drafter(self):
        expected = self.model(f"{QWEN38}-4bit")
        draft = self.model(f"{QWEN38}-MTP-4bit")
        r = self.run_script("qwen-serve", "start", "4", env={"QWEN_GEN": "3.8"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        launch = self.launches()[-1]
        self.assertEqual(launch["model"], expected)
        self.assertIn(draft, launch["argv"])

    def test_qwen4_without_a_quant_loads_the_4bit(self):
        # The Qwen4 8-bit is 60 GB. A bare start (which is what qq does) must not pick it.
        expected = self.model(f"{QWEN4}-4bit")
        self.model(f"{QWEN4}-8bit")
        r = self.run_script("qwen-serve", "start")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.launches()[-1]["model"], expected)

    def test_qwen38_without_a_quant_still_loads_the_8bit(self):
        self.model(f"{QWEN38}-4bit")
        expected = self.model(f"{QWEN38}-8bit")
        r = self.run_script("qwen-serve", "start", env={"QWEN_GEN": "3.8"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.launches()[-1]["model"], expected)

    def test_checks_default_to_the_same_quant_as_serve(self):
        self.model(f"{QWEN4}-4bit")
        self.run_script("qwen-serve", "start")
        for script in ("qwen-preflight", "qwen-offline-check"):
            r = self.run_script(script)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_second_start_while_loading_does_not_launch_again(self):
        self.model(f"{QWEN4}-4bit")
        self.start_in_background("4", STUB_LOAD_DELAY="3")
        time.sleep(1)
        r = self.run_script("qwen-serve", "start", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.launches()), 1)

    def test_second_start_before_the_port_opens_does_not_launch_again(self):
        self.model(f"{QWEN4}-4bit")
        self.start_in_background("4", STUB_LISTEN_DELAY="3")
        r = self.run_script("qwen-serve", "start", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.launches()), 1)

    def test_missing_weights_do_not_unload_the_working_model(self):
        self.model(f"{QWEN4}-4bit")
        self.run_script("qwen-serve", "start", "4")
        r = self.run_script("qwen-serve", "start", "8")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("model not found", r.stderr)
        self.assertIsNotNone(self.health(), "the 4-bit server was stopped")

    def test_the_load_timeout_is_wall_clock_time(self):
        self.model(f"{QWEN4}-4bit")
        began = time.monotonic()
        r = self.run_script("qwen-serve", "start", "4", env={
            "STUB_LOAD_DELAY": "90", "STUB_HEALTH_DELAY": "2", "QWEN_LOAD_TIMEOUT": "4"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("timed out", r.stderr)
        self.assertLess(time.monotonic() - began, 16)

    def test_a_failed_load_is_reported(self):
        self.model(f"{QWEN4}-4bit")
        r = self.run_script("qwen-serve", "start", "4", env={"STUB_FAIL_LOAD": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("failed to load", r.stderr)

    def test_unknown_generation_is_refused(self):
        r = self.run_script("qwen-serve", "start", "4", env={"QWEN_GEN": "5"})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("QWEN_GEN", r.stderr)

    def test_works_when_installed_as_a_symlink(self):
        link = self.tmp / "linkbin" / "qwen-serve"
        link.parent.mkdir()
        link.symlink_to(BIN / "qwen-serve")
        self.model(f"{QWEN4}-4bit")
        r = self.run_script(str(link), "start", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestOfflineCheck(Sandbox):
    def test_passes_against_a_server_started_offline(self):
        self.model(f"{QWEN4}-4bit")
        self.run_script("qwen-serve", "start", "4")
        r = self.run_script("qwen-offline-check", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_rejected_request_is_not_a_pass(self):
        loaded = self.model(f"{QWEN4}-4bit")
        self.serve(loaded, STUB_REJECT="1", HF_HUB_OFFLINE="1")
        r = self.run_script("qwen-offline-check", "4")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("generated", r.stdout)

    def test_a_server_that_can_reach_the_hub_fails(self):
        self.serve(self.model(f"{QWEN4}-4bit"))
        r = self.run_script("qwen-offline-check", "4")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not started offline", r.stdout)

    def test_the_wrong_loaded_model_fails(self):
        self.model(f"{QWEN4}-4bit")
        self.serve(self.model(f"{QWEN4}-8bit"), HF_HUB_OFFLINE="1")
        r = self.run_script("qwen-offline-check", "4")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("server holds", r.stdout)


class TestPreflight(Sandbox):
    def test_passes_with_a_working_runtime(self):
        self.model(f"{QWEN4}-4bit")
        r = self.run_script("qwen-preflight", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("mlx 9.9.9", r.stdout)

    def test_qwen4_needs_a_runtime_that_has_it(self):
        # What a user gets after `git pull` without re-running install.sh.
        self.model(f"{QWEN4}-4bit")
        self.fake_runtime(works=True, version="0.6.14")
        r = self.run_script("qwen-preflight", "4")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("install.sh", r.stdout)

    def test_fails_when_the_runtime_cannot_import(self):
        self.model(f"{QWEN4}-4bit")
        self.fake_runtime(works=False)
        r = self.run_script("qwen-preflight", "4")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("FAILED", r.stdout)


class TestBench(Sandbox):
    def test_benchmarks_the_loaded_model_on_the_configured_port(self):
        loaded = self.model(f"{QWEN4}-4bit")
        self.serve(loaded)
        r = self.run_script("qwen-bench", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual({q["model"] for q in self.requests()}, {loaded})


class TestProxy(Sandbox):
    """A local prompt must not travel through a proxy from the user's environment."""

    def proxied(self):
        # A port nothing listens on: anything sent to the proxy fails.
        url = f"http://127.0.0.1:{free_port()}"
        return {"http_proxy": url, "HTTP_PROXY": url, "all_proxy": url}

    def test_qq_talks_to_the_server_directly(self):
        self.serve(self.model(f"{QWEN4}-4bit"))
        r = self.run_script("qq", "hello", env=self.proxied())
        self.assertEqual((r.returncode, r.stdout), (0, "OFFLINE OK\n"), r.stderr)

    def test_serve_and_offline_check_talk_to_the_server_directly(self):
        self.model(f"{QWEN4}-4bit")
        env = {**self.proxied(), "QWEN_LOAD_TIMEOUT": "20"}
        started = self.run_script("qwen-serve", "start", "4", env=env)
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        r = self.run_script("qwen-offline-check", "4", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_bench_talks_to_the_server_directly(self):
        self.serve(self.model(f"{QWEN4}-4bit"))
        r = self.run_script("qwen-bench", "--json", env=self.proxied())
        self.assertEqual(r.returncode, 0, r.stderr)


class TestThink(Sandbox):
    def settings(self):
        cfg = self.home / ".qwen" / "settings.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"modelProviders": {"openai": [
            {"name": "local", "baseUrl": "http://127.0.0.1:8080/v1"}]}}))
        return cfg

    def kwargs(self, cfg):
        provider = json.loads(cfg.read_text())["modelProviders"]["openai"][0]
        return provider.get("generationConfig", {}).get("extra_body", {}).get("chat_template_kwargs")

    def config(self, text):
        cfg = self.home / ".qwen" / "settings.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(text)
        return cfg

    def assert_plain_failure(self, r, expected):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(expected, r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_no_local_provider_is_not_success(self):
        text = json.dumps({"modelProviders": {"openai": [
            {"name": "cloud", "baseUrl": "https://example.invalid/v1"}]}})
        cfg = self.config(text)
        for mode in ("off", "on", "status"):
            self.assert_plain_failure(self.run_script("qwen-think", mode), "no local provider")
        self.assertEqual(cfg.read_text(), text, "nothing to change, so nothing written")

    def test_a_missing_or_broken_settings_file_is_explained(self):
        self.assert_plain_failure(self.run_script("qwen-think", "off"), "settings.json")
        self.config("{not json")
        self.assert_plain_failure(self.run_script("qwen-think", "off"), "settings.json")
        self.config('{"theme": "dark"}')
        self.assert_plain_failure(self.run_script("qwen-think", "off"), "no local provider")

    def test_localhost_counts_as_local(self):
        cfg = self.config(json.dumps({"modelProviders": {"openai": [
            {"name": "local", "baseUrl": "http://localhost:8080/v1"}]}}))
        r = self.run_script("qwen-think", "off")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.kwargs(cfg), {"enable_thinking": False})

    def test_a_host_that_only_looks_local_is_left_alone(self):
        for url in ("https://localhost.gateway.example.com/v1", "https://api.example.com/v1?via=localhost",
                    "http://127.0.0.10:8080/v1"):
            text = json.dumps({"modelProviders": {"openai": [{"name": "far", "baseUrl": url}]}})
            cfg = self.config(text)
            self.assert_plain_failure(self.run_script("qwen-think", "off"), "no local provider")
            self.assertEqual(cfg.read_text(), text, url)

    def test_a_read_only_settings_file_is_left_alone(self):
        cfg = self.settings()
        before = cfg.read_text()
        cfg.chmod(0o400)
        self.assert_plain_failure(self.run_script("qwen-think", "off"), "read-only")
        self.assertEqual(cfg.read_text(), before)
        self.assertEqual(self.run_script("qwen-think", "status").returncode, 0)

    def test_rewriting_keeps_the_link_and_permissions(self):
        real = self.tmp / "dotfiles-settings.json"
        cfg = self.settings()
        real.write_text(cfg.read_text())
        real.chmod(0o600)
        cfg.unlink()
        cfg.symlink_to(real)
        inode = real.stat().st_ino
        r = self.run_script("qwen-think", "low")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(cfg.is_symlink())
        self.assertEqual(real.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(real.stat().st_ino, inode, "replaced whole, not truncated in place")
        self.assertEqual(self.kwargs(cfg)["reasoning_effort"], "low")

    def test_qwen4_levels(self):
        cfg = self.settings()
        self.assertEqual(self.run_script("qwen-think", "high").returncode, 0)
        self.assertEqual(self.kwargs(cfg)["reasoning_effort"], "high")
        self.assertEqual(self.run_script("qwen-think", "medium").returncode, 2)
        self.assertEqual(self.kwargs(cfg)["reasoning_effort"], "high")

    def test_qwen38_levels(self):
        cfg = self.settings()
        r = self.run_script("qwen-think", "medium", env={"QWEN_GEN": "3.8"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.kwargs(cfg)["reasoning_effort"], "medium")


class TestSpark(Sandbox):
    def test_default_model_is_the_qwen4_id(self):
        seen = self.tmp / "qwen-args"
        executable(self.tmp / "stubs" / "qwen", f'#!/bin/sh\necho "$@" > "{seen}"\n')
        self.serve(self.model("anything"))
        r = self.run_script("qwen-spark", env={"QWEN_SPARK_HOST": "127.0.0.1",
                                               "QWEN_SPARK_PORT": str(self.port)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(seen.read_text().strip(), "-m qwen4-35b-a3b-fp8")


class TestInstall(Sandbox):
    def run_install(self, python_is_new=True, **env):
        self.pip_log = self.tmp / "pip.log"
        self.venv, self.out = self.tmp / "venv", self.tmp / "out"
        executable(self.tmp / "stubs" / "uname",
                   '#!/bin/sh\ncase "$1" in -s) echo Darwin ;; -m) echo arm64 ;; esac\n')
        executable(self.tmp / "stubs" / "python3", f"""#!/bin/sh
[ "$1" = -V ] && {{ echo "Python {'3.12.8' if python_is_new else '3.9.6'}"; exit 0; }}
[ "$1" = -c ] && exit {0 if python_is_new else 1}
mkdir -p "$3/bin"
printf '#!/bin/sh\\necho "$@" >> "{self.pip_log}"\\n' > "$3/bin/python"
printf '#!/bin/sh\\n' > "$3/bin/hf"
printf '#!/bin/sh\\n' > "$3/bin/mlx_vlm.server"
chmod +x "$3"/bin/*
""")
        return self.run_script("/bin/bash", str(REPO / "install.sh"), env={
            "QWEN_VENV": str(self.venv), "QWEN_BIN_DIR": str(self.out), **env})

    def install(self, **env):
        r = self.run_install(**env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout, self.pip_log.read_text()

    def test_hf_is_on_path_for_the_next_step(self):
        self.install()
        self.assertEqual((self.out / "hf").resolve(), self.venv / "bin" / "hf")

    def test_an_hf_you_already_have_is_left_in_charge(self):
        executable(self.tmp / "stubs" / "hf", "#!/bin/sh\n")
        self.install()
        self.assertFalse((self.out / "hf").exists())

    def test_old_python_is_named_before_anything_is_created(self):
        r = self.run_install(python_is_new=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("3.10", r.stderr)
        self.assertIn("3.9.6", r.stderr)
        self.assertFalse(self.venv.exists())

    def test_your_own_files_are_not_replaced(self):
        out = self.tmp / "out"
        executable(out / "qq", "my own script\n")
        executable(self.tmp / "dotfiles" / "vram", "also mine\n")
        (out / "vram").symlink_to(self.tmp / "dotfiles" / "vram")
        printed, _ = self.install()
        self.assertEqual((out / "qq").read_text(), "my own script\n")
        self.assertEqual((out / "vram").read_text(), "also mine\n")
        self.assertIn(str(out / "qq"), printed)
        self.assertIn(str(out / "vram"), printed)
        self.assertEqual((out / "qwen-serve").resolve(), BIN / "qwen-serve")

    def test_your_own_runtime_links_are_not_replaced(self):
        out = self.tmp / "out"
        out.mkdir()
        mine = self.tmp / "other-env" / "bin" / "mlx_vlm.server"  # e.g. a pipx install
        executable(mine, "other\n")
        (out / "mlx_vlm.server").symlink_to(mine)
        printed, _ = self.install()
        self.assertEqual((out / "mlx_vlm.server").resolve(), mine)
        self.assertIn(str(out / "mlx_vlm.server"), printed)

    def test_runtime_links_from_an_earlier_install_are_updated(self):
        out = self.tmp / "out"
        out.mkdir()
        # The default venv, then an install into a different one, then a third.
        (out / "mlx_vlm.server").symlink_to(self.home / ".venvs" / "mlx" / "bin" / "mlx_vlm.server")
        self.install()
        self.assertEqual((out / "mlx_vlm.server").resolve(), self.venv / "bin" / "mlx_vlm.server")
        first = self.venv
        self.install(QWEN_VENV=str(self.tmp / "venv2"))
        self.assertNotEqual(first, self.tmp / "venv2")
        self.assertEqual((out / "mlx_vlm.server").resolve(),
                         self.tmp / "venv2" / "bin" / "mlx_vlm.server")

    def test_links_from_an_earlier_clone_are_updated(self):
        old = self.tmp / "old-clone" / "bin"
        for name in ("qq", "qwen-serve", "qwen-preflight"):
            executable(old / name, "old\n")
        (self.tmp / "out").mkdir()
        (self.tmp / "out" / "qq").symlink_to(old / "qq")
        self.install()
        self.assertEqual((self.tmp / "out" / "qq").resolve(), BIN / "qq")

    def test_qwen4_install_pins_the_runtime(self):
        out, pip = self.install()
        self.assertIn("mlx-vlm==0.8.6", pip)
        self.assertIn("mlx-community/Qwen4-35B-A3B-4bit", out)

    def test_qwen38_install_keeps_the_measured_runtime(self):
        out, pip = self.install(QWEN_GEN="3.8")
        self.assertIn("mlx-vlm==0.6.14", pip)
        self.assertIn("jinja2", pip, "0.6.14 does not pull it in, and chat fails without it")
        self.assertIn("mlx-community/Qwen3.8-27B-4bit", out)


class TestSparkBench(Sandbox):
    """The published Spark numbers depend on contention being detected."""

    def classify(self, before, after):
        sys.path.insert(0, str(REPO / "scripts"))
        import spark_bench
        snapshots = iter([before, after])
        real = spark_bench.metrics, spark_bench.chat, spark_bench.time.sleep
        spark_bench.metrics = lambda base: next(snapshots)
        spark_bench.chat = lambda *a: {"prompt_tokens": 2000, "completion_tokens": 100}
        spark_bench.time.sleep = lambda s: None
        try:
            return spark_bench.measured("u", "m", "p", 1, {})["clean"]
        finally:
            spark_bench.metrics, spark_bench.chat, spark_bench.time.sleep = real

    def test_only_our_tokens_is_clean(self):
        self.assertTrue(self.classify(
            {"num_requests_running": 0, "prompt_tokens_total": 10, "generation_tokens_total": 5},
            {"num_requests_running": 0, "prompt_tokens_total": 2010, "generation_tokens_total": 105}))

    def test_someone_elses_prompt_is_contended(self):
        self.assertFalse(self.classify(
            {"num_requests_running": 0, "prompt_tokens_total": 10, "generation_tokens_total": 5},
            {"num_requests_running": 0, "prompt_tokens_total": 9010, "generation_tokens_total": 105}))

    def test_no_metrics_is_unknown_not_clean(self):
        self.assertIsNone(self.classify({}, {}))

    def test_missing_token_counters_are_unknown_not_clean(self):
        self.assertIsNone(self.classify({"num_requests_running": 0}, {"num_requests_running": 0}))

    def test_someone_elses_output_is_contended(self):
        self.assertFalse(self.classify(
            {"num_requests_running": 0, "prompt_tokens_total": 10, "generation_tokens_total": 5},
            {"num_requests_running": 0, "prompt_tokens_total": 2010, "generation_tokens_total": 900}))

    def test_a_server_already_busy_is_contended(self):
        self.assertFalse(self.classify(
            {"num_requests_running": 1, "prompt_tokens_total": 10, "generation_tokens_total": 5},
            {"num_requests_running": 0, "prompt_tokens_total": 2010, "generation_tokens_total": 105}))

    def bench(self, command, snapshots, reply=None, **options):
        """Run one subcommand against fake counters and a fake server; return its output."""
        sys.path.insert(0, str(REPO / "scripts"))
        import spark_bench
        calls = []

        def chat(*a):
            calls.append(a)
            return {"prompt_tokens": 2000, "completion_tokens": 100, "span": 2.0, "ttft": 0.5,
                    "total": 2.5, "finish": "stop", "content": reply or "x"}

        real = spark_bench.metrics, spark_bench.chat, spark_bench.time.sleep
        spark_bench.metrics = lambda base, s=iter(snapshots): next(s, {})
        spark_bench.chat = chat
        spark_bench.time.sleep = lambda s: None
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                getattr(spark_bench, command)(argparse.Namespace(base_url="u", model="m", **options))
        finally:
            spark_bench.metrics, spark_bench.chat, spark_bench.time.sleep = real
        return out.getvalue(), calls

    def test_concurrency_without_metrics_is_not_called_clean(self):
        out, _ = self.bench("cmd_concurrency", [], levels=[1], runs=1, tg=100)
        self.assertIn("unknown", out)
        self.assertNotIn("clean", out)

    def test_concurrency_notices_a_foreign_prompt(self):
        out, _ = self.bench("cmd_concurrency", [
            {"num_requests_running": 0, "prompt_tokens_total": 0, "generation_tokens_total": 0},
            {"num_requests_running": 0, "prompt_tokens_total": 90000, "generation_tokens_total": 100}],
            levels=[1], runs=1, tg=100)
        self.assertIn("contended", out)

    def test_speed_without_metrics_stops_at_the_runs_asked_for(self):
        _, calls = self.bench("cmd_speed", [], prompt_tokens=[64], runs=3, max_attempts=12,
                              backoff=0, tg=100)
        self.assertEqual(len(calls), 3)

    def test_speed_keeps_going_when_metrics_only_drop_out_now_and_then(self):
        def quiet(n):
            return {"num_requests_running": 0, "prompt_tokens_total": 2000 * n,
                    "generation_tokens_total": 100 * n}
        # Three failed reads scattered among good ones.
        snapshots = [{}, {}, quiet(0), quiet(1), {}, {}, quiet(1), quiet(2),
                     {}, {}, quiet(2), quiet(3)]
        _, calls = self.bench("cmd_speed", snapshots, prompt_tokens=[64], runs=3,
                              max_attempts=12, backoff=0, tg=100)
        self.assertEqual(len(calls), 6)

    def test_effort_repeats_and_counts_each_question(self):
        out, calls = self.bench("cmd_effort", [], reply="391", efforts=["none"], max_tokens=10,
                                repeat=5, extra={"temperature": 0.7})
        self.assertEqual(len(calls), 30)
        self.assertIn("| 17 x 23 | 5/5 |", out)
        self.assertEqual(calls[0][4], {"reasoning_effort": "none", "temperature": 0.7})

    def test_the_bats_price_is_not_accepted_as_the_balls(self):
        sys.path.insert(0, str(REPO / "scripts"))
        import spark_bench
        pattern = dict((n, p) for n, _, p in spark_bench.QUESTIONS)["bat and ball"]
        for wrong in ("$1.05", "1.05", "$0.10", "$0.50", "15 cents"):
            self.assertIsNone(re.search(pattern, wrong), wrong)
        for right in ("$0.05", "0.05", "$.05", "5 cents", "five cents", "5¢", "The ball costs $0.05."):
            self.assertIsNotNone(re.search(pattern, right), right)


if __name__ == "__main__":
    unittest.main()
