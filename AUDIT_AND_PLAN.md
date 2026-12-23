# Audit and plan (2026-12-23)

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
| F1 | P0 | Selected | Fake green | `bin/qwen-offline-check:51-60` | Request has no `model` field, so the server answers HTTP 422 and echoes the prompt. `grep "OFFLINE OK"` matches the echo and prints "generated". Reproduced. Separately `mlx.__version__` (line 46) does not exist, so the check can never pass (reproduced on mlx 0.33.0 and 0.32.0). The server itself is not started offline, so the claim was never tested | Send `model`, require HTTP 200, parse the reply, verify the server process has `HF_HUB_OFFLINE=1`, start the server offline | Stub server tests plus live run |
| F2 | P0 | Selected | Correctness | `bin/qq:20,49` | `qq` always requests the 8-bit path. With only the 4-bit present the request gets HTTP 400 and evicts the loaded model (reproduced). With both present it silently swaps quants | Use the model the server reports as loaded | Stub server test plus live run |
| F3 | P0 | Selected | Crash | `bin/qwen-serve:78-113` | Empty bash arrays under `set -u` on stock bash 3.2: `spec[@]: unbound variable` whenever no drafter is present, or with `QWEN_NO_MTP` / `QWEN_NO_KV_GUARD`. Reproduced. Qwen4 has no separate drafter, so this would hit every start | `${arr[@]+"${arr[@]}"}`; report readiness from `/health` | Test under `/bin/bash` plus live run |
| F4 | P1 | Selected | Silent failure | `bin/qwen-preflight:56-67` | An import failure prints a cross but still ends "preflight PASSED". It also always crosses `mlx` because of the missing `__version__` | Use package metadata, propagate the exit code | Test with a broken venv |
| F5 | P1 | Selected | Correctness | `bin/qwen-bench:12,18` | Benchmarks `/v1/models` `data[0]`, which can be a different cached model (loading it evicts the current one), and ignores `QWEN_PORT` | Read `loaded_model` from `/health` | Stub server test |
| F6 | P1 | With the Qwen4 change | Contract | `bin/qq`, `bin/qwen-think` | Qwen4 rejects `medium` effort and adds `high` and `off` | Accept the set the loaded generation supports | Tests |
| F7 | P1 | With the Qwen4 change | Reproducibility | `install.sh:30` | Installs the newest `mlx-vlm`, contradicting the pin in `VERSIONS.md` | Pin per model generation | Read-through, `bash -n` |
| F8 | P2 | Deferred | Measurement | `bin/qwen-bench:53` | Counts stream chunks as tokens, so decode rate is wrong when a chunk carries several tokens | Use the `usage` block | |
| F9 | P2 | Deferred | Safety | `bin/qwen-stop:13` | `pgrep -f mlx_vlm.server` matches any process whose command line contains that text, and may SIGKILL it | Match the executable and subcommand | |
| F10 | P2 | Deferred | State | `bin/qwen-serve` stop/start | A server still loading does not answer yet, so `stop` says "not running" and a second `start` can launch another copy | Track the pidfile process | |
| F11 | P2 | Deferred | Error handling | `bin/qwen-think:17,29` | Traceback when `settings.json` is missing; `NameError` when no local provider exists; settings rewritten non-atomically | Guard and write via temp file | |
| F12 | P3 | Deferred | Consistency | `bin/qwen-spark:20` | Health-checks `QWEN_SPARK_HOST` but Qwen Code takes its URL from its own settings | Document the provider entry | |
| F13 | P3 | Deferred | Install | `install.sh` | Installs `hf` inside the venv but the README calls `hf` from PATH | Link it only if absent | |

## 4. Selected batch, backlog, open decisions

**Selected for this run:** F1, F2, F3, F4, F5. F6 and F7 are part of the Qwen4 transition itself.

**Deferred:** F8 to F13.

**Open decisions (not changed):**

1. `qq` keeps reasoning off by default. On the Qwen4 server, reasoning off answered 3 of 6 spot-check
   questions unreliably while `low` answered all of them (see `docs/QWEN4-BENCHMARKS.md`). Switching
   the default costs about one extra second per question.
2. `qwen-cloud` still defaults to `qwen3.8-max`. The Qwen4 cloud model id was not verified against an
   account, and a wrong default breaks the command and affects quota.
3. Git history contains an absolute home-directory path in two early commits (`1b70331`, removed in
   `85e8c5f`) and personal email addresses as commit authors. Removing them means rewriting published
   history.
4. The Qwen4 MLX path has not been run with real Qwen4 weights. Doing so needs a 32 GB download and
   about 33 GB of GPU memory.
