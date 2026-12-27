# HANDOFF_STATE

State of `qwen-mlx-offline` when work paused. Read this, then `README.md`. All paths are relative to the repo root. Line numbers refer to the commit described in section 1.

## 1. Snapshot Metadata

- **Timestamp (UTC) and branch:** 2026-12-27 17:11, `handoff-state`.
- **HEAD:** the commit that adds this file. Its parent is `b0f15e0` on `main` (merge of PR #3).
- **Remote:** `main` and `handoff-state`. PRs #1, #2, #3 merged. No pull request had been opened for `handoff-state` when this was written. No CI (no `.github/`). No stashes.
- **Working tree:** clean after that commit. If `handoff-state` is not merged yet, `main` does not have this file or the changes below.

The commit holds the handoff pass: docs and comments only, no behaviour change.

| File | Change |
|---|---|
| `HANDOFF_STATE.md` | this file |
| `README.md` | "Status: what is partial" table, "Repository layout", wording on download size and scan coverage |
| `docs/SPARK.md` | ASCII diagram replaced by Mermaid; `qq` removed as a Spark client; launcher variables table |
| `docs/CONFIGURATION.md` | `QWEN_BIN_DIR`, `QWEN_SPARK_URL`, cloud default, known limits |
| `docs/SHORTCUTS.md` | correction: not every command has a launcher |
| `bin/qwen-local-4`, `bin/qwen-local-8` | header comment no longer promises "nothing leaves this laptop" |
| `bin/qwen-bench` | docstrings no longer claim prefill rate or refusing to run |

Ignored and untracked by design: `.DS_Store`, `__pycache__/`.

## 2. Executive State

### Completed and verified

- **Qwen4-35B-A3B is the default**, 3.8 via `QWEN_GEN=3.8`: `bin/qwen-env`, `install.sh` (PR #1).
- **Server lifecycle and client failure handling**: `bin/qwen-serve`, `bin/qq`, `bin/qwen-stop`, `bin/qwen-offline-check`, `bin/qwen-preflight` (PR #1, #2). Tests: `TestQq`, `TestServe`, `TestProcessSafety`, `TestOfflineCheck`, `TestPreflight`, `TestInstall`, `TestThink`, `TestBanners` in `tests/test_scripts.py`.
- **Local requests bypass proxies**: `TestProxy` (PR #3).
- **Spark serving documented**: `docs/SPARK.md`, `spark/run-qwen4-35b-a3b-fp8.sh`, numbers in `docs/QWEN4-BENCHMARKS.md`. Measured 2026-12-23; not re-checked on 2026-12-27.
- **Demo recorder and leak scan**: `scripts/demo/run_demo_capture.py`, `scripts/demo/leak_scan.py`, media in `docs/demo/`. Tests: `tests/test_demo_runner.py`, `tests/test_leak_scan.py`.
- **Audit record**: `docs/AUDIT.md`. No open P0 or P1 finding.

### In flight

- **No half-built code.** No `TODO`/`FIXME` markers in tracked sources.
- **Paused, outside this repo:** the owner asked for a prompt file, `repo-pipeline.md` (kept in their Downloads folder), to be run, then said they will work on it later. It was read; no phase was started. Do not start it unless they ask.

### Partial surfaces

See the table at `README.md:46`. Short form: Qwen4 never run on a Mac, Qwen Code launchers not run against a real Qwen Code since the change, `qwen-cloud` default unverified, `qwen-bench` approximate, unprivileged Spark start untested.

## 3. Environment and Verification Baseline

### Bootstrap

Tests need only `python3` and macOS; no venv, model or download.

```bash
python3 -m unittest discover -s tests
```

To run the real commands (creates `~/.venvs/mlx`, links commands into `~/.local/bin`):

```bash
./install.sh            # needs Python 3.10+
qwen-preflight 4
```

### Machine state on 2026-12-27

- **Not installed:** no `~/.venvs/mlx`, no Qwen weights in `~/models`, no `qq`/`qwen-*` links in `~/.local/bin` (that folder is on PATH).
- **Present:** `python3` 3.12.8, `ruff`, `ffmpeg`, `gh`, `hf`, Python `playwright`.
- **Absent:** `qwen` (Qwen Code), `shellcheck`.
- **Free disk:** 38 GB.

### Results

| Command | Result |
|---|---|
| `python3 -m unittest discover -s tests` | `Ran 112 tests in 112.090s`, `OK` (83 script, 16 leak scan, 13 demo runner) |
| `/bin/bash -n` on the 20 shell files (`install.sh`, shell scripts in `bin/`, `launchers/`, `spark/`) | 0 errors |
| `ruff check bin/qq bin/qwen-bench bin/vram scripts tests` | `Found 4 errors.` All in `bin/qwen-bench` (E401 x2, E702 x2), present before this pass |
| `python3 scripts/demo/leak_scan.py README.md docs scripts tests --diff main` | clean |
| Same scan with `bin spark launchers install.sh VERSIONS.md LICENSE .gitignore` added | 2 findings: `private-ip bin/qwen-spark` (the example address in the usage message, line 15) and `git-name LICENSE` (the published copyright line) |
| Mermaid 11, headless, `README.md` and `docs/SPARK.md` | 3 diagrams, 0 errors |
| Live run against a real model server | **not run** in this pass |

### Variables, ports, services

- Local: `QWEN_GEN`, `QWEN_QUANT`, `QWEN_MODEL`, `QWEN_MODEL_ROOT`, `QWEN_VENV`, `QWEN_PORT` (8080), `QWEN_LOAD_TIMEOUT`, `QWEN_DRAFT_MODEL`, `QWEN_NO_MTP`, `QWEN_KV_SIZE`, `QWEN_KV_BITS`, `QWEN_NO_KV_GUARD`, `QWEN_BIN_DIR`.
- Remote targets: `QWEN_SPARK_HOST` (required by `qwen-spark`), `QWEN_SPARK_PORT` (8000), `QWEN_SPARK_MODEL`, `QWEN_SPARK_URL` (`scripts/spark_bench.py`), `QWEN_CLOUD_MODEL`.
- No `.env` files, API keys or databases. Qwen Code reads `~/.qwen/settings.json`. Full list: `docs/CONFIGURATION.md`.

## 4. Known Blockers, Risks and Traps

### Open defects

| Defect | Where |
|---|---|
| `qwen-serve start 6` ignores the argument and loads the default quant | `bin/qwen-serve:22` |
| A half-finished download passes the folder check, unloads the working model, then fails | `bin/qwen-serve:146` |
| Removes the running container before knowing the new image can start | `spark/run-qwen4-35b-a3b-fp8.sh:29` |
| Traceback (`URLError ... Connection refused`) with no server running; confirmed 2026-12-27 | `bin/qwen-bench:18` |
| Counts stream chunks as tokens | `bin/qwen-bench:60` |
| Without a venv the message is "server died" plus a log tail | `bin/qwen-serve` |
| Any command line naming `mlx_vlm.server` counts as a server, so `qwen-stop` would stop e.g. a `tail -f` on that file | `bin/qwen-env:47` |

Also open, from `docs/AUDIT.md`: git history of this public repo holds some personal details; removing them means rewriting published history, which is the owner's decision.

### Do not touch / watch out for

- **`README.md` from "The original release" (line 349) down** is the first release, kept verbatim at the owner's request. `docs/BENCHMARKS.md` and the Qwen3.8 parts of other docs are historical measurements. Add notes; do not rewrite them.
- **Never signal a process that is not an MLX server** (`bin/qwen-env:47`, `TestProcessSafety`). `force_stop` waits for the process to exit, not for the port to close: `mlx_vlm.server` closes its socket while still holding the model.
- **`${a[@]+"${a[@]}"}` is deliberate.** Stock macOS bash 3.2 treats an empty array as unbound under `set -u`.
- **Keep `ProxyHandler({})` and `curl --noproxy '*'`** on every `127.0.0.1` request.
- **Keep the offline check strict:** HTTP 200 and the reply text. An error body echoes the prompt.
- **Qwen4 defaults to 4-bit.** The 8-bit is 60 GB.
- **`scripts/demo/run_demo_capture.py` overwrites `docs/demo/`** and needs a model download unless `--model` is given. Its media use a stand-in model, not Qwen4; keep that label.
- **Stop only processes you started.** Other sessions on this machine may run similar demo recorders.
- **Public repo.** No user names, home paths, host names or LAN addresses in anything tracked. Run the leak scan, including on this file.
- **Owner's rules:** no push, PR or merge without explicit approval each time; no commits on `main` (branch first); no em dashes in anything written.

## 5. Ordered Next Actions

### P0, Task #1: run the default Qwen4 4-bit path with real weights on a Mac

The repo's default has never been run with the model it names. Everything so far used a stub or a 335 MB stand-in.

- **Goal:** prove or disprove the README quickstart with `mlx-community/Qwen4-35B-A3B-4bit` on a Mac with 48 GB or more, and record what was measured.
- **Before starting:** tell the owner about the 32 GB download. Check free disk (`df -g ~`): preflight wants about 35 GB and only 38 GB was free, so there is little margin. Do not try the 8-bit; it needs 96 GB.
- **Files to edit:** `docs/QWEN4-BENCHMARKS.md` (section 9, line 277), `README.md` (status table, line 46, and "Read this first" under Update 2), `VERSIONS.md` ("Mac runtime" note). Scripts only if the run exposes a defect, test first.
- **Acceptance / verification:**

```bash
./install.sh
hf download mlx-community/Qwen4-35B-A3B-4bit \
  --revision 8f55c0174eea7d6ee46ccaefdc1b59b219800209 \
  --local-dir ~/models/Qwen4-35B-A3B-4bit
qwen-preflight 4         # ends "preflight PASSED"
qwen-serve start 4       # ends "ready on :8080"
qq "hello"               # exit 0 and a non-empty answer
qwen-offline-check 4     # ends "OFFLINE CHECK PASSED"; Wi-Fi off for the real test
qwen-serve status        # record resident memory
qwen-bench               # record decode rate, labelled approximate
qwen-stop                # reports memory freed
python3 -m unittest discover -s tests
python3 scripts/demo/leak_scan.py README.md VERSIONS.md docs scripts tests --diff main
```

Done when those outputs are recorded in the three documents, or the failure is documented with its log.

### P1

- [ ] Reject unknown `qwen-serve start` arguments (`bin/qwen-serve:22`).
- [ ] Plain message from `qwen-bench` when no server runs, and count tokens from the `usage` block.
- [ ] Do not unload a working model for an incomplete download (`bin/qwen-serve:146`).
- [ ] Check the image exists before `docker rm -f` in the Spark launcher (needs the Spark to verify).
- [ ] Replace the example address in `bin/qwen-spark:15` with `SPARK_HOST` so a scan of `bin/` passes.

### P2

- [ ] Owner decisions listed in section 4 of each run in `docs/AUDIT.md` (launchers refuse or warn, `qwen-think` port scope, `qq` reasoning default, cloud model id, history rewrite).
- [ ] "Server died" without a venv should say to run `install.sh`.
- [ ] Tighten `qwen_is_server_pid`.
- [ ] Run the Qwen Code launchers against a real Qwen Code.
- [ ] Add a pixel (OCR) check of demo media; the leak scan reads bytes and text only.

## 6. Cold-Start Prompt for the Next Agent

```text
Resume work on this repository.

1. Read HANDOFF_STATE.md in full, then README.md. The handoff was committed on
   branch handoff-state; use main if that branch has been merged.
2. Verify the baseline before changing anything:
   git status --short && git log -n 3 --oneline
   python3 -m unittest discover -s tests      (expect 112 tests, OK)
   If the branch, working tree or test count differ from HANDOFF_STATE.md,
   say what differs and trust the disk.
3. Begin Task #1 in section 5: run the default Qwen4 4-bit path with real
   weights. Tell me about the 32 GB download and the free disk space before you
   start it.

Keep the rules in section 4: no push, PR, merge or commit on main without my
approval, no private details in tracked files, stop only processes you started,
and do not rewrite the original release text in README.md.
```
