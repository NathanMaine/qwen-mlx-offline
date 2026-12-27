# Qwen on a MacBook, Offline, All Day

Run Qwen on an Apple Silicon Mac with no internet, no API key and no per-token
bill. This repo is the commands around `mlx_vlm.server`: start a model once, ask
it things from the terminal, point a coding agent at it, and check that it really
works offline.

![A laptop running a local model in a beach chair, no network in sight](assets/hero.jpg)

## See it run

![Terminal walkthrough: start the server, ask questions, pipe a log file, control reasoning, check offline use, hit the guardrails, run the tests and stop](docs/demo/gifs/01-hero-walkthrough.gif)

[The same walkthrough as an MP4](docs/demo/videos/01-hero-walkthrough.mp4).

**What you are looking at.** Each command ran for real against `mlx_vlm.server`,
in a throwaway home folder. The model is **Qwen3-0.6B-4bit, a small stand-in, not
Qwen4**, and the page that shows the output is a replay, so the typing speed says
nothing about model speed. Long output is cut with a line that says how much was
left out. `qwen-local-4`, `qwen-local-8`, `qwen-spark` and `qwen-cloud` are not
shown, because they need Qwen Code, which was not installed for the recording.
The full captured text is in [docs/demo/transcript.txt](docs/demo/transcript.txt).

## What's new

- **Qwen4-35B-A3B is the default.** Qwen3.8 still works with `QWEN_GEN=3.8`.
  Details and Spark measurements are in [Update 2](#update-2-december-2026-qwen4).
- **Failures say so.** `qq` exits non-zero when no answer arrived and warns when
  one was cut off. `qwen-think` refuses when there is no local provider.
- **Other people's things are left alone.** A program on the port that is not a
  model server is refused, not killed, and `install.sh` does not replace files it
  did not make. `qwen-stop` is wider: it stops every `mlx_vlm.server` on the
  machine, on any port.
- **Launchers check their banner.** `qwen-local-4`, `qwen-local-8` and
  `qwen-spark` warn when Qwen Code's settings do not back up where the banner says
  prompts go.
- **Local traffic stays local.** `qq` and the `qwen-*` commands no longer send
  requests for `127.0.0.1` through a proxy set in your environment.
- **A demo you can re-run.** One command regenerates the screenshots, GIFs and
  video, and stops if private details or secrets are in the text it is about to
  show.

The audit behind these changes, including what is still open, is in
[docs/AUDIT.md](docs/AUDIT.md).

## Status: what is partial

Known gaps as of December 2026. The full open list is in
[docs/AUDIT.md](docs/AUDIT.md).

| Surface | State |
|---|---|
| Qwen4 on a Mac | **[PARTIAL]** Real Qwen4 weights have never been loaded on a Mac by us |
| `qwen-local-4`, `qwen-local-8`, `qwen-spark` | **[PARTIAL]** The banner warning is tested with a fake `qwen`. None of the three has been run against a real Qwen Code since the Qwen4 change |
| `qwen-cloud` | **[PARTIAL]** Still defaults to `qwen3.8-max`; the Qwen4 cloud model id is unverified |
| `qwen-bench` | **[PARTIAL]** Counts stream chunks as tokens, so the decode rate can be wrong. Prints a traceback when no server is running |
| `qwen-serve start N` | **[PARTIAL]** An argument other than `4` or `8` is ignored and the default quant loads |
| `spark/run-qwen4-35b-a3b-fp8.sh` | **[PARTIAL]** The default unprivileged start is untested. It removes the old container before knowing the new one can start |
| MTP drafter for Qwen4 on a Mac | **[PARTIAL]** Untested |

## How it works

```mermaid
flowchart LR
    subgraph mac["Your Mac"]
        qq["qq"]
        code["Qwen Code<br/>via qwen-local-4 or -8"]
        serve["qwen-serve<br/>start, stop, status"]
        server["mlx_vlm.server<br/>127.0.0.1, Hub disabled"]
        weights[("Model folders<br/>in ~/models")]
        check["qwen-offline-check"]
    end
    qq -- "chat request" --> server
    qq -. "starts it if no model is loaded" .-> serve
    code -- "chat request" --> server
    serve -- "launches, watches, stops" --> server
    weights -- "loaded once" --> server
    check -- "asks for a reply" --> server
```

The model is loaded by one long-running server that listens on `127.0.0.1` and is
started with the Hugging Face Hub disabled. `qq` and Qwen Code are clients of it,
so the second question does not pay the load time again. Where Qwen Code actually
sends requests is set in `~/.qwen/settings.json`, not by these scripts; see
[docs/CONFIGURATION.md](docs/CONFIGURATION.md).

Two launchers point elsewhere on purpose: `qwen-spark` sends prompts to a vLLM
server on your LAN ([docs/SPARK.md](docs/SPARK.md)), and `qwen-cloud` sends them
to a hosted API.

The server's lifecycle:

```mermaid
stateDiagram-v2
    [*] --> Stopped
    Stopped --> Loading: start
    Loading --> Ready: model ready
    Loading --> Stopped: failed, or stop
    Ready --> Loading: start, new model
    Ready --> Stopped: stop
```

- `start` with the model that is already being served does nothing.
- `start` refuses if a program that is not a model server holds the port.
- A second `start` during a load waits for it, unless it asks for a different
  model.
- After `QWEN_LOAD_TIMEOUT` seconds `start` gives up with an error. The server
  process is left running; `qwen-serve stop` ends it.
- A model folder that does not exist is reported before anything running is
  stopped. A half-finished download is only found out when it fails to load.
- `stop` waits for the process to exit, so the memory is really free.

## Walkthrough

Screenshots from the same run, with the stand-in model.

### 1. Start the server

![qwen-serve start, status and the health endpoint](docs/demo/screenshots/01-startup.png)

**In:** a model folder and a port. **Out:** a resident server and its health
report. **Guarantee:** `start` returns success only once the model is usable.

### 2. Ask from the terminal

![Three one-shot questions answered by qq](docs/demo/screenshots/02-ask.png)

**In:** a prompt. **Out:** the answer, streamed to stdout. **Guarantee:** exit
code 0 means an answer arrived.

### 3. Pipe a file in

![A synthetic error log piped into qq](docs/demo/screenshots/03-pipe.png)

**In:** a prompt plus anything on stdin, such as a log or a diff. **Out:** an
answer about it. **Guarantee:** `qq` sends it to `127.0.0.1` directly, not
through a proxy.

### 4. Control reasoning

![qwen-think status and low, then qq with thinking](docs/demo/screenshots/04-reasoning.png)

**In:** an effort level. `qwen-think` sets it for Qwen Code, and `qq` has its own
`--think` and `--effort` flags. **Out:** for `qq`, reasoning on stderr and the
answer on stdout. **Guarantee:** `qwen-think` edits only providers whose host is
`127.0.0.1`, `localhost` or `::1`.

### 5. Check the offline claim

![qwen-offline-check passing against the running server](docs/demo/gifs/02-offline-check.gif)

**In:** the running server. **Out:** pass or fail. **Guarantee:** a pass needs a
reply from a server started with the Hub disabled. The recording was made while
online, and the check says so: turn Wi-Fi off for the real test.
[Still image](docs/demo/screenshots/05-offline.png).

### 6. Guardrails

![A cut-off answer, missing weights, a busy port, a bad effort level, a cloud-only settings file and a failing preflight](docs/demo/gifs/03-guardrails.gif)

**In:** requests that cannot be fully met. **Out:** a plain message. The cut-off
answer exits 0 with a warning; the requests that could not be carried out exit
non-zero. **Guarantee:** the running model keeps serving, and the program on the
busy port is not touched. The preflight fails here because the Qwen4 weights are
not downloaded in the demo. [Still image](docs/demo/screenshots/06-guardrails.png).

### 7. Verify and shut down

![The test suite passing, then the server stopping](docs/demo/screenshots/07-verify.png)

**In:** the repo. **Out:** test results, then a stopped server.

## Quickstart

**Requires:** Apple Silicon Mac, macOS 26+, 48 GB unified memory for the 4-bit
or 96 GB for the 8-bit, and Python 3.10 or newer. The `python3` that ships with
macOS is 3.9; get a newer one from python.org or with `brew install python`.

```bash
git clone https://github.com/NathanMaine/qwen-mlx-offline.git
cd qwen-mlx-offline
./install.sh

# the 4-bit weights, a 32 GB download
hf download mlx-community/Qwen4-35B-A3B-4bit \
  --revision 8f55c0174eea7d6ee46ccaefdc1b59b219800209 \
  --local-dir ~/models/Qwen4-35B-A3B-4bit

qwen-preflight 4
qwen-serve start 4
qq "hello"
```

The commands are the same as before. Note that `qwen-local-4` means **the 4-bit
build**, not "Qwen4".

To keep the 3.8 setup exactly as it was measured, give it its own environment:

```bash
QWEN_GEN=3.8 QWEN_VENV=~/.venvs/mlx38 ./install.sh
export QWEN_GEN=3.8 QWEN_VENV=~/.venvs/mlx38
```

## Configuration

Everything is set with environment variables, so no script needs editing. The
ones used most:

| Variable | Default | What it does |
|---|---|---|
| `QWEN_GEN` | `4` | `4` for Qwen4-35B-A3B, `3.8` for Qwen3.8-27B |
| `QWEN_QUANT` | `4` for Qwen4, `8` for 3.8 | Which quant to load |
| `QWEN_MODEL_ROOT` | `~/models` | Where the model folders live |
| `QWEN_VENV` | `~/.venvs/mlx` | The environment holding `mlx-vlm` |
| `QWEN_PORT` | `8080` | Local port |
| `QWEN_LOAD_TIMEOUT` | `600` | Seconds to wait for a load |

The full list is in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

## Tests

```bash
python3 -m unittest discover -s tests
```

The scripts are tested against a stub server, so no model or download is needed.
The demo run above reported 112 tests passing.

## Re-run the demo

Needs an Apple Silicon Mac, the environment `install.sh` creates, and ffmpeg
(`brew install ffmpeg`).

```bash
python3 -m venv ~/.venvs/qwen-demo && . ~/.venvs/qwen-demo/bin/activate
pip install playwright pillow && playwright install chromium
python3 scripts/demo/run_demo_capture.py
```

It downloads the stand-in model (about 335 MB) into a temporary folder, runs
every command, overwrites the media in [docs/demo/](docs/demo/), and removes its
server and temporary files. It stops without copying anything if those media
folders hold a file it did not make. Pass `--model DIR` to reuse a copy you already have. It does not
read your settings or touch a server you are running.

Before publishing anything, scan it:

```bash
python3 scripts/demo/leak_scan.py README.md docs scripts tests --diff main
```

The scan looks for this machine's user name, home path, host name and git
identity, local folders, private network addresses, common key and token formats,
and email addresses. The command above does not cover `bin/`, `spark/`,
`launchers/` or the files in the repo root other than the README. The scan reads
text, file names and file bytes, not the pixels inside pictures. Inside images and video it looks for fewer patterns than in
text, and no pattern list catches every secret.

## Repository layout

```
bin/          the commands; bin/qwen-env holds the shared settings
launchers/    double-clickable .command files for macOS
spark/        the vLLM launcher for the DGX Spark
scripts/      spark_bench.py, and demo/ (recorder, replay page, leak scan)
tests/        tests for the scripts, and a stub model server
docs/         guides, benchmarks, the audit record, and demo/ media
assets/       the README picture
install.sh    venv and PATH setup
VERSIONS.md   pinned model revisions and runtime versions
```

## Update 2 (December 2026): Qwen4

The commands now run **Qwen4-35B-A3B** by default. Qwen3.8 still works
(`QWEN_GEN=3.8`), and everything written about it is kept
[below](#the-original-release-qwen38-27b-august-2026), unchanged.

**Read this first.** We have measured Qwen4 on a DGX Spark, **not on a Mac**.
The Mac scripts were run end to end against the current `mlx_vlm` server with a
small stand-in model. We have not loaded the real Qwen4 weights on a Mac.

### What changed from 3.8

| | Qwen3.8-27B | Qwen4-35B-A3B |
|---|---|---|
| Design | dense, all 27B used per token | mixture of experts, 35B total, 3B active per token |
| Native context | 262,144 | 1,048,576 |
| 4-bit download | 16 GB | 32 GB |
| 8-bit download | 29.5 GB | 60 GB |
| Memory asked for, 4-bit / 8-bit | 32 / 64 GB | 48 / 96 GB (derived from file sizes, untested) |
| Default quant | 8-bit | **4-bit** |
| MTP drafter on Mac | separate 253 MB adapter | none in the plain build; not tested |
| Reasoning levels | `low`, `medium`, `xhigh` | `low`, `high`, `xhigh`, or off |
| `mlx-vlm` | 0.6.14 | 0.8.6 |
| `qwen-spark` target, decode | 3.8-27B NVFP4, 22.3 t/s | 4-35B-A3B FP8, about 41 t/s |

The two Spark figures came from different scripts, so read them as history, not
as a controlled comparison.

### Qwen4 on the DGX Spark

Measured on 2026-12-23, reasoning off, 3 clean runs per row:

| Prompt tokens | Decode | Time to first token |
|---|---|---|
| 2,063 | **41.4 t/s** | 0.5 s |
| 8,119 | 40.9 t/s | 1.9 s |
| 32,200 | 40.8 t/s | 7.5 s |
| 128,641 | 39.8 t/s | 31.4 s |

Four requests at once give about 96 t/s in total.

- [docs/SPARK.md](docs/SPARK.md): how it is served, the launcher, the flags,
  memory budget, and operations
- [docs/QWEN4-BENCHMARKS.md](docs/QWEN4-BENCHMARKS.md): the model, the
  measurements, the research, and what has not been tested

### Four things worth knowing about Qwen4

**Reasoning off can fail easy-looking questions.** Asked for a one-word answer,
"is *listen* an anagram of *silent*?" was wrong 20 times out of 20 with
reasoning off and right 19 out of 20 at `low`.

**`medium` effort is gone.** `qq` and `qwen-think` tell you which levels work.

**Someone else's long prompt can stall you.** On a shared server, the same
request fell from about 42 t/s to about 10.

**Sampling is real now on the Spark.** Set `temperature: 0` if you need the same
output twice.

### Also fixed in this update

- `qwen-serve` crashed on macOS's stock bash when no drafter was present
- `qwen-offline-check` could report success on a rejected request
- `qq` could swap a different model into the server
- `qwen-serve` and `qwen-stop` could kill an unrelated program on the same port;
  they now only signal MLX servers
- A second `start` during a load killed it and began again
- The server is now started with the Hugging Face Hub disabled
- `tests/` runs the scripts against a stub server:
  `python3 -m unittest discover -s tests`

Details in [docs/AUDIT.md](docs/AUDIT.md).

---

# The original release: Qwen3.8-27B (August 2026)

Everything below is the first release as written. The same commands now default
to Qwen4, so prefix them with `QWEN_GEN=3.8` (or export it) to get what is
described here. The speeds and memory figures below are Qwen3.8 on an M5 Max.

A complete setup for running **Qwen3.8-27B** locally on Apple Silicon with MLX,
fast enough to actually work with. No internet, no API key, no per-token bill.
Close the lid on a plane and it keeps going.

**47 tokens/second on a laptop.** Two quantisations, one command to switch.
Speculative decoding wired up. Scripts, launchers, and the measurements behind
every number.

```bash
qq "explain this traceback" < error.log     # ask it something
qwen-local-4                                 # agentic coding, 4-bit
qwen-stop                                    # give the RAM back
```

---

## Why this exists

A 27B model that answers at 47 t/s is past the threshold where local stops
being a demo. You can hand it a real codebase, let it run a long agent loop,
and never once think about rate limits, context pricing, or whether the
network is up.

Three things had to be true to get there, and each one took finding out:

1. **The MTP weights are missing from the MLX checkpoint.** Qwen3.8 ships with
   a Multi-Token Prediction head that doubles decode speed. `mlx_vlm.convert`
   strips it. It is published separately as a 253 MB adapter, and almost
   nobody mentions this.
2. **The obvious server cannot use it.** `mlx_lm.server` has a `--draft-model`
   flag that looks right and silently cannot drive an MTP drafter. You need
   `mlx_vlm.server --draft-kind mtp`.
3. **The sampling defaults are wrong.** `mlx_lm.server` decodes greedily on a
   model whose own config asks for temperature 1.0. No warning, just quieter
   answers.

Get all three right and an M5 Max does 29 t/s at 8-bit or 47 t/s at 4-bit. Get
them wrong and you get 15 t/s and wonder why local models feel sluggish.

---

## What you get

| Command | What it does |
|---|---|
| `qq "question"` | Ask the local model. Pipe files in. Streams. |
| `qq -i` | Interactive chat |
| `qwen-local-4` | Qwen Code (agentic) against the 4-bit, ~47 t/s |
| `qwen-local-8` | Qwen Code against the 8-bit, ~29 t/s |
| `qwen-serve start\|stop\|status [4\|8]` | Manage the model server |
| `qwen-stop` | Unload and free the memory, verified |
| `qwen-think on\|off\|low\|medium\|xhigh` | Reasoning toggle |
| `vram` / `vram -w` | What is using GPU memory, live |
| `qwen-bench` | Speed check |
| `qwen-preflight [4\|8]` | Check the machine before you serve |
| `qwen-offline-check [4\|8]` | Prove it runs with the network off |

Plus double-clickable `.command` launchers for the Finder-inclined.

[docs/SHORTCUTS.md](docs/SHORTCUTS.md) walks through each one, what it does,
and why it behaves the way it does.

---

## Install

**Requires:** Apple Silicon Mac, macOS 26+, 32 GB unified memory for the 4-bit
or 64 GB for the 8-bit. 128 GB gives you room to run both and still work.

```bash
git clone https://github.com/NathanMaine/qwen-mlx-offline.git
cd qwen-mlx-offline
./install.sh
```

`install.sh` creates a Python venv, installs `mlx-vlm`, symlinks the commands
onto your PATH, and tells you which models to download. It does not download
28 GB behind your back.

### Get the models

```bash
# 4-bit, 16 GB, the everyday one
hf download mlx-community/Qwen3.8-27B-4bit --local-dir ~/models/Qwen3.8-27B-4bit

# the MTP drafter, 253 MB, doubles your speed and works with BOTH quants
hf download mlx-community/Qwen3.8-27B-MTP-4bit --local-dir ~/models/Qwen3.8-27B-MTP-4bit

# 8-bit, 28 GB, optional, for when correctness matters more than speed
hf download mlx-community/Qwen3.8-27B-8bit --local-dir ~/models/Qwen3.8-27B-8bit
```

Then:

```bash
qwen-serve start 4
qq "hello"
```

That is the whole setup. From here it works with the network off.

---

## Measured performance

Apple M5 Max, 128 GB, macOS 26.6.1. Benchmarked with
[llama-benchy](https://github.com/eugr/llama-benchy), 3 runs per cell, idle
GPU, reasoning off, MTP on, on the exact versions pinned in
[VERSIONS.md](VERSIONS.md).

| | 4-bit | 8-bit |
|---|---|---|
| **Token generation** | **47.0 t/s** | **28.7 t/s** |
| Prompt processing | 854 t/s | 883 t/s |
| Token generation @ 8K context | 36.1 t/s | 26.4 t/s |
| Time to first token | 2.4 s | 2.3 s |
| Memory resident | 15.5 GB | 28.1 GB |

**MTP speculative decoding is worth 2.2x** and costs nothing in quality, since
the full model verifies every drafted token:

| | Without MTP | With MTP |
|---|---|---|
| 8-bit | 15.5 t/s | **34.1 t/s** |

Full data, including the llama.cpp comparison and the reasoning-cost
measurements, is in [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

---

## Things worth knowing

**Context costs about a quarter of your speed.** Decode falls 26% by 8K tokens
and time-to-first-token climbs to ~14 s. Headline numbers are always depth-0
numbers. Plan long agent sessions accordingly.

**Reasoning does not slow generation, it adds invisible tokens.** Throughput is
identical with thinking on or off (30.26 vs 30.17 t/s). The cost is that
reasoning runs before any visible output and often is not counted in
`completion_tokens`. The same 2-token answer took 5.3 s at `low` effort and
62.0 s at `xhigh`. Use `qwen-think off` for mechanical work.

**4-bit and 8-bit scored identically** on a small quality spot check (5/5 each).
That sample is far too small to call them equivalent, and published guidance
still puts real 4-bit degradation on long, hard reasoning. Treat 4-bit as the
speed option, not a free lunch.

**`mlx_vlm.server` binds `0.0.0.0` by default.** Every script here pins
`127.0.0.1`. Worth remembering if you ever run it by hand.

**Watch your GPU memory on long runs.** Allocation ratchets upward rather than
returning to baseline. See [docs/STABILITY.md](docs/STABILITY.md) before you
leave an agent running overnight.

---

## Other targets

The same Qwen Code setup can point elsewhere when you want it to. These are
included but are not what this repo is about:

- `qwen-spark`, another machine on your LAN. Set `QWEN_SPARK_HOST`.
- `qwen-cloud`, a hosted API, when speed matters more than privacy.

Each prints a coloured banner naming where it runs, so you always know whether
your code is leaving the laptop.

---

## Layout

```
bin/          the commands
launchers/    double-clickable .command files for macOS
docs/         shortcuts guide, benchmarks, stability notes, configuration
VERSIONS.md   pinned model revisions + runtime versions behind every number
install.sh    venv + PATH setup
```

---

## Reproducing the numbers

Model repos are not versions: `mlx-community` re-quantizes in place, so the same
repo id can hand you different weights months apart. [VERSIONS.md](VERSIONS.md)
pins the exact model revisions and runtime versions behind every figure here,
with `hf download --revision` commands to match.

`qwen-preflight` catches the two silent throughput killers before you serve:
running under Rosetta, and a macOS older than 26.6.1 (see
[docs/STABILITY.md](docs/STABILITY.md)).

---

## Credits

This repo is glue around other people's work.

- **[llama-benchy](https://github.com/eugr/llama-benchy)** by
  [eugr](https://github.com/eugr) — the benchmark harness behind every number in
  [docs/BENCHMARKS.md](docs/BENCHMARKS.md). It separates prompt processing from
  token generation, runs a coherence check, and reports mean ± stdev across
  runs, which is the difference between a measurement and a vibe. It also made
  the depth-8192 collapse visible; a single-number benchmark would have let this
  repo publish a 47 t/s headline and never mention that it falls to 36 t/s with
  a filled context. `qwen-bench` is a thin wrapper around it.
- **[ml-explore/mlx](https://github.com/ml-explore/mlx)** — the runtime.
- **[mlx-vlm](https://github.com/Blaizzy/mlx-vlm)** by
  [Blaizzy](https://github.com/Blaizzy) — the only one of the two servers that
  can drive an MTP drafter, which is where the 2-3.5x comes from.
- **[mlx-community](https://huggingface.co/mlx-community)** — the 4-bit, 8-bit
  and MTP-4bit conversions.
- **[Qwen](https://huggingface.co/Qwen/Qwen3.8-27B)** — the base model,
  Apache-2.0.
- **[Unsloth](https://huggingface.co/unsloth)** — the Dynamic V3.0 GGUF used for
  the llama.cpp cross-check.

The kernel-panic issues cited in [docs/STABILITY.md](docs/STABILITY.md) belong
to the people who filed them. They turned "my laptop panicked" into "this is a
known driver bug with a known mitigation."

---

## Licence

MIT. The models have their own licences (Qwen3.8 is Apache 2.0).
