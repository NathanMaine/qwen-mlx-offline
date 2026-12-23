# Demo and review pass (2026-12-23)

An independent review of the demo tooling and README found these. Fixed, each with a failing test first:

- `qq`, `qwen-serve`, `qwen-offline-check` and `qwen-bench` sent requests for `127.0.0.1` to an
  `http_proxy` from the environment, prompt included.
- `qwen-think` treated any address containing `localhost` or `127.0.0.1` as local.
- In the new demo tooling: the scan missed several token formats and skipped most checks for a file
  with one stray byte, `--out` could delete a folder it had not made, and a killed run left its server
  running.

Still open:

- `qwen_is_server_pid` goes by the command line, so a command that only names `mlx_vlm.server` (for
  example `tail -f` on that file) counts as a server. `qwen-stop` would stop it.
- `qwen-serve` checks only that the model folder exists, so a half-finished download unloads the
  working model before it fails.

# Audit and plan, second run (2026-12-23)

Audited at `main` commit `56310b9`, on branch `audit-run-2`. The first run's record is below, unchanged.

## 1. Platform intent and definition of good completion

As in the first run: a Mac user clones, installs, downloads weights, and gets a local model they can
script, use as a coding agent, and prove works offline. This run sharpens four criteria.

| Dimension | Falsifiable criterion |
|---|---|
| Core outcome | The README quickstart works on a Mac that has only what the README says it needs. Exit 0 from `qq` means a complete answer was printed |
| Failure semantics | A command that changed nothing does not report success. A cut-off or empty answer says so. Installing never destroys a file it did not create |
| Data and boundaries | A banner that says where code goes is backed by a check, or says it was not checked |
| Operational verification | Each of the above has a test that fails without it |

## 2. Baseline health (`main`)

| Check | Result |
|---|---|
| `python3 -m unittest discover -s tests` | 57 pass, 0 fail |
| `/bin/bash -n` on 19 shell files | 0 errors |
| `ruff check` | 4 style findings |
| Type checker, CI, `shellcheck` | not configured or not installed |

## 3. Findings

Line numbers refer to `56310b9`.

| ID | Sev | Status | Category | Location | Gap / failure mode | Proposed fix | Verification |
|---|---|---|---|---|---|---|---|
| G1 | P1 | COMPLETED | Silent failure | `bin/qq:58-108`, `bin/qq:117` | Exit 0 with a blank line when reasoning uses the whole token budget; a cut-off answer or a dropped connection looks complete; `--effort` without `--think` is ignored silently | Report each on stderr; non-zero when there is no complete answer | `TestQq` (6 new tests); live on 0.8.6 and 0.6.14 |
| G2 | P1 | COMPLETED | Completion blocker | `install.sh:50-57` | The README's next step is `hf download`, but `hf` is installed only inside the venv (was F13). With the stock macOS Python 3.9.6 the install ends in `No matching distribution found for mlx-vlm==0.8.6`, never naming Python | Link `hf` if none is on PATH; check for Python 3.10+ first | `TestInstall` hf and Python tests; real installs into a scratch HOME with stock and 3.12 Python |
| G3 | P1 | COMPLETED | Data loss | `install.sh:55-62` | `ln -sf` replaces whatever is already at `~/.local/bin/qq`, `vram` and the rest, including a user's own file | Replace only links an earlier install made | `TestInstall.test_your_own_files_are_not_replaced`, `test_links_from_an_earlier_clone_are_updated`; real install |
| G4 | P1 | COMPLETED | Silent no-op | `bin/qwen-think:24-57` | With no matching provider it prints "on 0 local provider(s)", asks for a restart and exits 0 (`on` then raises `NameError`); `localhost` never matches; a missing file is a traceback; the settings file is truncated before it is rewritten (was F11) | Refuse with a message, match `localhost`, write atomically | `TestThink` (4 new tests) |
| G5 | P1 | COMPLETED | Data boundary | `bin/qwen-local-4:19`, `bin/qwen-local-8:18`, `bin/qwen-spark:19` | The banners say where prompts go, but Qwen Code takes the URL from its own settings, which these scripts never read. The Qwen4 default also changed the local model ids, so a provider set up for 3.8 no longer matches. What Qwen Code does with an unmatched id is **unknown** (not installed here) | Warn when no provider matches the model and address in the banner | `TestBanners` (4 tests), with a fake `qwen` |
| G6 | P2 | Deferred | Parsed but ignored | `bin/qwen-serve:22` | `qwen-serve start 6` silently loads the default quant | Reject unknown values | |
| G7 | P2 | Deferred | Recovery | `spark/run-qwen4-35b-a3b-fp8.sh:34` | Removes the running container before knowing the new one can start | Pull or inspect the image first | |
| G8 | P2 | Deferred | Error handling | `bin/qwen-bench:12-25` | Traceback when no server is running | Plain message | |
| G9 | P3 | Deferred | Error handling | `bin/qwen-serve` | Without a venv, the message is "server died" plus a log tail | Say to run `install.sh` | |
| F8 | P2 | Deferred | Measurement | `bin/qwen-bench` | Counts stream chunks as tokens | Use the `usage` block | |
| F12 | P3 | Deferred | Consistency | `bin/qwen-spark` | `QWEN_SPARK_HOST` does not set Qwen Code's URL | G5 warns; setting the URL needs a verified Qwen Code flag | |
| G10 | P1 | COMPLETED | Fake green | `bin/qq` | Found by independent review of G1: a piped `qq -i` exited 0 when every answer failed | Exit 1 at end of input when stdin is not a terminal | `TestQq.test_interactive_chat_survives_a_failed_answer` |
| G11 | P2 | COMPLETED | Data safety | `bin/qwen-think` | Review of G4: the atomic rename rewrote a settings file the user had made read-only | Refuse when the file is not writable | `TestThink.test_a_read_only_settings_file_is_left_alone` |
| G12 | P1 | COMPLETED | Completion blocker | `install.sh` | Review of G3: links into a clone of the original release were taken for the user's own, so upgrading installed almost nothing and exited 0 | Recognise a clone by scripts every release has | `TestInstall.test_links_from_an_earlier_clone_are_updated`; real upgrade from `155ff6c` |
| G13 | P3 | COMPLETED | Data safety | `install.sh` | Review of G3: a user's own `mlx_vlm.server` link was still replaced | Own only the venvs this installer used | `TestInstall.test_your_own_runtime_links_are_not_replaced`, `test_runtime_links_from_an_earlier_install_are_updated` |

## 4. Selected batch, backlog, open decisions

**Selected:** G1 to G5, all completed, none blocked. G10 to G13 came from an independent review of that
work and were fixed the same way. **Deferred:** G6 to G9, F8, F12.

**Open decisions (not changed):**

1. Should the `qwen-local-*` and `qwen-spark` launchers refuse to start, not just warn, when no
   provider matches? Refusing breaks setups that configure Qwen Code some other way.
2. `qwen-think` changes every provider on `127.0.0.1` or `localhost`, on any port, so it can touch
   another local server's provider. Limiting it to `QWEN_PORT` would change what it does today.
3. The first run's open decisions 1 to 3 and 5 still stand.

## 5. Final state

| Check | Baseline (`56310b9`) | Final |
|---|---|---|
| Automated tests | 57 pass, 0 fail | 79 pass, 0 fail |
| `/bin/bash -n` on 19 shell files | 0 errors | 0 errors |
| `ruff check` | 4 style findings | the same 4, none new |
| Live, real `mlx_vlm.server` 0.8.6 and 0.6.14, 335 MB test model | | start, stop, `qq` complete, cut off and piped chat behave |
| Install into a scratch HOME | stock Python: fails without naming Python | stock Python: says 3.10 is needed; 3.12: installs; upgrade from the original release updates the links |
| Qwen Code with the launchers | not run | **not run** (not installed here) |

The fixes for G10 to G13 have tests but no further review.

---

# First run: the Qwen4 transition (2026-12-23)

Audited at `main` commit `155ff6c`, on branch `qwen4-upgrade`. Alongside this audit the repo moves
its default from Qwen3.8-27B to Qwen4-35B-A3B.

## 1. Platform intent and definition of good completion

A user with an Apple Silicon Mac clones the repo, runs `install.sh`, downloads weights, and gets a
local model they can script (`qq`), use as a coding agent (`qwen-local-*`), and prove works with the
network off. Optionally the same client points at a vLLM server on the LAN.

| Dimension | Falsifiable criterion |
|---|---|
| Core outcome | The README quickstart (`qwen-serve start 4`, `qq "hello"`) prints an answer on a machine that only downloaded the 4-bit |
| Failure semantics | A command that could not do its job exits non-zero and says why. `qwen-stop` leaves no process holding weights. `start` returns only when the model is usable |
| Data and boundaries | The local server binds loopback only and runs with the Hugging Face Hub disabled. No prompt leaves the machine unless the command says so |
| Operational verification | `qwen-preflight` and `qwen-offline-check` pass only when the thing they name is true. Every published number is reproducible from a command in the repo |

## 2. Baseline health (`main`)

| Check | Result |
|---|---|
| Automated tests | none exist (0 pass, 0 fail) |
| CI, linter, typechecker config | none |
| `/bin/bash -n` on 18 shell files | 0 syntax errors |
| Python parse of `qq`, `qwen-bench`, `vram` | 3 of 3 parse |
| `ruff check` on the same 3 files | 4 style findings |
| Live run of `main` scripts against `mlx_vlm.server` 0.8.6 with a 335 MB test model | `qwen-serve start` crashed, `qq` got HTTP 400, `qwen-serve status` showed an empty model, `qwen-offline-check` failed and also reported a rejected request as "generated" |

## 3. Findings

Line numbers refer to `main`. "Reproduced" means observed in a live run on 2026-12-23.

| ID | Sev | Status | Category | Location | Gap / failure mode | Proposed fix | Verification |
|---|---|---|---|---|---|---|---|
| F1 | P0 | COMPLETED | Fake green | `bin/qwen-offline-check:51-60` | Request has no `model` field, so the server answers HTTP 422 and echoes the prompt. `grep "OFFLINE OK"` matches the echo and prints "generated". Reproduced. Separately `mlx.__version__` (line 46) does not exist, so the check can never pass (reproduced on mlx 0.33.0 and 0.32.0). The server itself is not started offline, so the claim was never tested | Send `model`, require HTTP 200, parse the reply, verify the server process has `HF_HUB_OFFLINE=1`, start the server offline | `TestOfflineCheck` (4 tests); live run on 0.8.6 and 0.6.14 |
| F2 | P0 | COMPLETED | Correctness | `bin/qq:20,49` | `qq` always requests the 8-bit path. With only the 4-bit present the request gets HTTP 400 and evicts the loaded model (reproduced). With both present it silently swaps quants | Use the model the server reports as loaded | `TestQq.test_uses_whatever_model_is_loaded`; live run |
| F3 | P0 | COMPLETED | Crash | `bin/qwen-serve:78-113` | Empty bash arrays under `set -u` on stock bash 3.2: `spec[@]: unbound variable` whenever no drafter is present, or with `QWEN_NO_MTP` / `QWEN_NO_KV_GUARD`. Reproduced. Qwen4 has no separate drafter, so this would hit every start | `${arr[@]+"${arr[@]}"}`; report readiness from `/health` | `TestServe.test_starts_without_a_drafter`, `test_starts_with_kv_guard_disabled`; live run |
| F4 | P1 | COMPLETED | Silent failure | `bin/qwen-preflight:56-67` | An import failure prints a cross but still ends "preflight PASSED". It also always crosses `mlx` because of the missing `__version__` | Use package metadata, propagate the exit code | `TestPreflight` (2 tests); live run |
| F5 | P1 | COMPLETED | Correctness | `bin/qwen-bench:12,18` | Benchmarks `/v1/models` `data[0]`, which can be a different cached model (loading it evicts the current one), and ignores `QWEN_PORT` | Read `loaded_model` from `/health` | `TestBench`; live run on 0.6.14 |
| F6 | P1 | COMPLETED | Contract | `bin/qq`, `bin/qwen-think` | Qwen4 rejects `medium` effort and adds `high` and `off` | Accept the set the loaded generation supports | `TestQq` effort tests, `TestThink` (2 tests) |
| F7 | P1 | COMPLETED | Reproducibility | `install.sh:30` | Installs the newest `mlx-vlm`, contradicting the pin in `VERSIONS.md` | Pin per model generation | `TestInstall` (2 tests) |
| F8 | P2 | Deferred | Measurement | `bin/qwen-bench:53` | Counts stream chunks as tokens, so decode rate is wrong when a chunk carries several tokens | Use the `usage` block | |
| F9 | P2 | COMPLETED | Safety | `bin/qwen-stop:13` | `pgrep -f mlx_vlm.server` matches any process whose command line contains that text, and may SIGKILL it | Match the executable and subcommand | `TestProcessSafety.test_stop_leaves_an_unrelated_app_alone`, `test_qwen_stop_still_stops_the_server` |
| F10 | P2 | COMPLETED | State | `bin/qwen-serve` stop/start | A server still loading does not answer yet, so `stop` says "not running" and a second `start` can launch another copy | Track the pidfile process | `TestProcessSafety.test_stop_reaches_a_server_that_is_not_listening_yet`, both `test_second_start_*` tests; live run on 0.8.6 and 0.6.14 |
| F11 | P2 | Deferred | Error handling | `bin/qwen-think:17,29` | Traceback when `settings.json` is missing; `NameError` when no local provider exists; settings rewritten non-atomically | Guard and write via temp file | |
| F12 | P3 | Deferred | Consistency | `bin/qwen-spark:20` | Health-checks `QWEN_SPARK_HOST` but Qwen Code takes its URL from its own settings | Document the provider entry | |
| F13 | P3 | Deferred | Install | `install.sh` | Installs `hf` inside the venv but the README calls `hf` from PATH | Link it only if absent | |
| F14 | P1 | COMPLETED | Runtime | `install.sh` | Found during live testing: `mlx-vlm` 0.6.14 does not declare `jinja2`, so a fresh install answers every chat with HTTP 500 | Install `jinja2` explicitly | `TestInstall.test_qwen38_install_keeps_the_measured_runtime`; live run |
| F15 | P0 | COMPLETED | Resource safety | `bin/qwen-serve`, `qwen-preflight`, `qwen-offline-check` | Introduced by the Qwen4 default on this branch, caught before release: with no quant given (as `qq` does) the scripts picked 8-bit, which for Qwen4 is 60 GB | Default to 4-bit for Qwen4, keep 8-bit for 3.8 | `TestServe.test_qwen4_without_a_quant_loads_the_4bit`, `test_qwen38_without_a_quant_still_loads_the_8bit`, `test_checks_default_to_the_same_quant_as_serve` |
| F16 | P0 | COMPLETED | Data loss | `bin/qwen-serve` start/stop, `bin/qwen-stop` | Found by independent review. Any program answering `/health` on the port was taken for the model server and killed. The `/health` path was introduced on this branch; `main` also killed whatever held the port | Only signal processes whose command line is an MLX server; refuse to start on a port held by anything else | `TestProcessSafety` (4 tests); live run against a real unrelated web server |
| F17 | P0 | COMPLETED | Crash | `bin/qwen-serve`, `bin/qq` | Found by independent review. `qq` or a second `start` during a load killed it and began again, sometimes on a different quant | Wait for a load in progress | `TestQq.test_waits_for_a_load_in_progress_instead_of_restarting_it`, `test_second_start_*`; live run |
| F18 | P1 | COMPLETED | Silent failure | `bin/qq` | A generation that failed mid-stream exited 0 with no message | Surface the stream's error event | `TestQq.test_a_failure_mid_stream_is_not_success` |
| F19 | P1 | COMPLETED | Resource safety | `bin/qwen-serve` | `start 8` without 8-bit weights unloaded the working 4-bit, then failed | Check the weights before stopping anything | `TestServe.test_missing_weights_do_not_unload_the_working_model`; live run |
| F20 | P1 | COMPLETED | Fake green | `bin/qwen-preflight` | Passed Qwen4 on `mlx-vlm` 0.6.14, which has no Qwen4 model | Require 0.8.6 for Qwen4 | `TestPreflight.test_qwen4_needs_a_runtime_that_has_it`; live run |
| F21 | P1 | COMPLETED | Measurement | `scripts/spark_bench.py` | Runs could be labelled clean without the evidence; the bat-and-ball pattern accepted `$1.05`; `speed` without metrics sent 12 runs for 3; the repeat counts in the docs had no command | One shared clean/contended/unknown rule, stricter pattern, `--repeat` and `--extra`; concurrency and effort figures re-measured | `TestSparkBench` (11 tests) |
| F22 | P1 | COMPLETED | Correctness | `bin/qwen-serve` | Second review pass. `qq` failed during a load when its own default quant was not on disk | Check weights only when about to stop or start something | `TestQq.test_waits_for_a_load_even_when_its_own_default_is_not_downloaded` |
| F23 | P1 | COMPLETED | Hang | `bin/qwen-serve` | Second review pass. A hung server was reported as "already loading", and the timeout counted loop passes, not time (about 110 minutes at the default, extrapolated) | Fail with instructions when the port is open but silent; wall-clock deadline | `TestProcessSafety.test_a_server_that_stopped_answering_is_not_called_loading`, `TestServe.test_the_load_timeout_is_wall_clock_time` |
| F24 | P3 | COMPLETED | Correctness | `bin/qwen-env` | Second review pass. A program on `[::1]` at the same port blocked a healthy server | Count only IPv4 loopback and wildcard listeners | `TestProcessSafety.test_another_program_on_ipv6_loopback_does_not_block_us` |
| F25 | P3 | COMPLETED | Measurement | `scripts/spark_bench.py` | Second review pass. Intermittent `/metrics` failures ended `speed` early | Stop on unknown runs only if no run could be judged | `TestSparkBench.test_speed_keeps_going_when_metrics_only_drop_out_now_and_then` |

## 4. Selected batch, backlog, open decisions

**Selected for this run:** F1 to F5. F6 and F7 are part of the Qwen4 transition itself. F14 and F15 surfaced during the work, and F16 to F21 from an independent review of the first commit; F9 and F10 were pulled in with F16 and F17. F22 to F25 came from a second review pass over those fixes. All were fixed the same way (failing test first). None is blocked.

**Deferred:** F8, F11, F12, F13.

**Open decisions (not changed):**

1. `qq` keeps reasoning off by default. On the Qwen4 server, over six spot-check questions asked
   20 times each, reasoning off scored 72 of 120 and `low` scored 119 (see `docs/QWEN4-BENCHMARKS.md`). Switching
   the default costs about one extra second per question.
2. `qwen-cloud` still defaults to `qwen3.8-max`. The Qwen4 cloud model id was not verified against an
   account, and a wrong default breaks the command and affects quota.
3. Git history of this public repo still holds some personal details in early commits and in commit
   metadata. Removing them means rewriting published history.
4. The Qwen4 MLX path has not been run with real Qwen4 weights. Doing so needs a 32 GB download and
   about 33 GB of GPU memory.
5. `spark/run-qwen4-35b-a3b-fp8.sh` binds loopback and runs unprivileged by default. The running
   server was started with a LAN bind and `--privileged`. The unprivileged start is untested.
6. Seen during live runs, not fixed: `qwen-serve` shows the tail of an append-only log on failure, so
   old lines can appear; `qwen-stop` once reported "0.0 GB freed" for a small idle model.

## 5. Final state

| Check | Baseline (`main`) | Final |
|---|---|---|
| Automated tests | none | 57 pass, 0 fail (`python3 -m unittest discover -s tests`) |
| `/bin/bash -n` | 18 files, 0 errors | 19 files, 0 errors |
| `ruff check` | 4 style findings | the same 4, none new |
| Live run, real `mlx_vlm.server`, 335 MB test model | start crashed, `qq` HTTP 400, offline check wrong | 0.8.6 and 0.6.14: preflight, start, second start during load, status, `qq`, offline check, stop, stop during load all behave |
| Real Qwen4 weights on a Mac | not run | **not run** |

The last small set of changes (F22 to F25) had tests and live runs but no third independent review.
