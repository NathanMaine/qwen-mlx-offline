# Qwen on a MacBook, Offline, All Day

![A laptop running a local model in a beach chair, no network in sight](assets/hero.jpg)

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

### Install

**Requires:** Apple Silicon Mac, macOS 26+, 48 GB unified memory for the 4-bit
or 96 GB for the 8-bit, and Python 3.10 or newer. The `python3` that ships with
macOS is 3.9; get a newer one from python.org or with `brew install python`.

```bash
git clone https://github.com/NathanMaine/qwen-mlx-offline.git
cd qwen-mlx-offline
./install.sh

# 4-bit, 32 GB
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

Details in [AUDIT_AND_PLAN.md](AUDIT_AND_PLAN.md).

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
