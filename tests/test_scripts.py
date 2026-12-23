"""Drive the real shell scripts against a stub server.

    python3 -m unittest discover -s tests

macOS only, standard library only. Each test gets its own HOME and port, and the
scripts run under stock /bin/bash because that is where they used to break.
"""
import json
import os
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
        executable(venv / "mlx_vlm.server",
                   f'#!/bin/sh\nexec "{sys.executable}" "{STUB}" "$@"\n')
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

    def fake_runtime(self, works):
        """A venv python whose mlx packages import, or do not."""
        site = self.tmp / ("site_ok" if works else "site_broken")
        for mod, dist in (("mlx", "mlx"), ("mlx_vlm", "mlx-vlm")):
            (site / mod).mkdir(parents=True, exist_ok=True)
            # Like the real mlx: no __version__ on the top-level package.
            (site / mod / "__init__.py").write_text(
                "" if works else "raise ImportError('broken install')\n")
            info = site / f"{mod}-9.9.9.dist-info"
            info.mkdir(exist_ok=True)
            (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: 9.9.9\n")
        executable(self.home / ".venvs" / "mlx" / "bin" / "python",
                   f'#!/bin/sh\nPYTHONPATH="{site}" exec "{sys.executable}" "$@"\n')

    def model(self, name):
        path = self.models / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "config.json").write_text("{}")
        return str(path)

    def serve(self, model, **env):
        """Start the stub directly, as if someone had already launched a server."""
        self.children.append(subprocess.Popen(
            [sys.executable, str(STUB), "--model", model, "--port", str(self.port)],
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
    def install(self, **env):
        pip_log = self.tmp / "pip.log"
        executable(self.tmp / "stubs" / "uname",
                   '#!/bin/sh\ncase "$1" in -s) echo Darwin ;; -m) echo arm64 ;; esac\n')
        executable(self.tmp / "stubs" / "python3", f"""#!/bin/sh
mkdir -p "$3/bin"
printf '#!/bin/sh\\necho "$@" >> "{pip_log}"\\n' > "$3/bin/python"
chmod +x "$3/bin/python"
""")
        r = self.run_script("/bin/bash", str(REPO / "install.sh"), env={
            "QWEN_VENV": str(self.tmp / "venv"), "QWEN_BIN_DIR": str(self.tmp / "out"), **env})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout, pip_log.read_text()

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


if __name__ == "__main__":
    unittest.main()
