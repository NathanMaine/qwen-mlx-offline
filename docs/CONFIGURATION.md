# Configuration reference

Every script reads environment variables, so nothing needs editing.

## Which model (added with Qwen4)

| Variable | Default | What it does |
|---|---|---|
| `QWEN_GEN` | `4` | `4` is Qwen4-35B-A3B, `3.8` is Qwen3.8-27B. Anything else is refused |
| `QWEN_MODEL_ROOT` | `~/models` | Where the model directories live |
| `QWEN_VENV` | `~/.venvs/mlx` | The Python environment holding `mlx-vlm` |
| `QWEN_LOAD_TIMEOUT` | `600` | Seconds `qwen-serve start` waits for the model to load |

`QWEN_GEN` changes these defaults together:

| | `4` | `3.8` |
|---|---|---|
| Quant when none is given | `4` | `8` |
| Drafter | none | `Qwen3.8-27B-MTP-4bit` |
| Memory asked for (4-bit / 8-bit) | 48 / 96 GB | 32 / 64 GB |
| `--effort` levels | `low`, `high`, `xhigh` | `low`, `medium`, `xhigh` |
| `mlx-vlm` installed by `install.sh` | 0.8.6 | 0.6.14 |

## Server

| Variable | Default | What it does |
|---|---|---|
| `QWEN_QUANT` | `4` for Qwen4, `8` for 3.8 | Which quant `qwen-serve start` loads |
| `QWEN_MODEL` | `$QWEN_MODEL_ROOT/<name>-{QUANT}bit` | Target model path |
| `QWEN_DRAFT_MODEL` | none for Qwen4, `Qwen3.8-27B-MTP-4bit` for 3.8 | MTP drafter |
| `QWEN_PORT` | `8080` | Listen port (loopback only). If another program holds it, `start` refuses and leaves that program running |
| `QWEN_NO_MTP` | unset | Set to disable speculative decoding |
| `QWEN_KV_SIZE` | `262144` | `--max-kv-size`, must exceed prompt + max_generation |
| `QWEN_KV_BITS` | `8` | KV cache quantisation; the real memory saver |
| `QWEN_NO_KV_GUARD` | unset | Set to drop both KV flags entirely |

## Client (`qq`)

| Flag | Default | Notes |
|---|---|---|
| `-i` | | Interactive multi-turn |
| `--think` | off | Reasoning on; output goes to stderr so pipes stay clean |
| `--effort` | `low` | Qwen4: `low`, `high`, `xhigh`. Qwen3.8: `low`, `medium`, `xhigh` |
| `-m N` | 4096, or 32768 with `--think` | Max tokens |
| `-s TEXT` | | System prompt |

`qq` reads stdin, so `git diff | qq "review this"` works.

## Other targets

| Variable | Used by |
|---|---|
| `QWEN_SPARK_HOST` | `qwen-spark`, required, no default |
| `QWEN_SPARK_PORT` | `qwen-spark`, default `8000` |
| `QWEN_SPARK_MODEL` | `qwen-spark`, default `qwen4-35b-a3b-fp8` |
| `QWEN_CLOUD_MODEL` | `qwen-cloud`, default `qwen3.8-max` |
| `QWEN_SPARK_URL` | `scripts/spark_bench.py`, default `http://127.0.0.1:8000` |

`scripts/spark_bench.py` also reads `QWEN_SPARK_MODEL`. The variables of the
Spark server launcher are in [SPARK.md](SPARK.md#2-start-the-server).

## Install

| Variable | Default | What it does |
|---|---|---|
| `QWEN_BIN_DIR` | `~/.local/bin` | Where `install.sh` links the commands. The `.command` launchers expect the default |

## Known limits

- **[PARTIAL]** `qwen-serve start` recognises `4` and `8`. Any other argument is
  ignored and the default quant loads.
- **[PARTIAL]** `qwen-bench` counts stream chunks as tokens, and prints a
  traceback when no server is running.

## Reasoning effort on Qwen4

Levels are `low`, `high`, `xhigh`, or thinking off. `medium` is rejected. The
model's own default is `high`; `qq` defaults to thinking off. On short questions
every level averaged under 2 s on the Spark, and thinking off sometimes got
easy-looking questions wrong. See
[QWEN4-BENCHMARKS.md](QWEN4-BENCHMARKS.md#5-reasoning).

## Reasoning effort on Qwen3.8: read this before turning it up

On Qwen3.8, `reasoning_effort` accepts `low`, `medium`, `xhigh` only. Anything else raises
an exception from the chat template.

**The template defaults to `xhigh` whenever thinking is enabled.** Measured
consequences:

- `xhigh` consumed a 3000-token budget and returned **empty content** after
  193 seconds, still reasoning when it ran out
- The same 2-token answer took **5.3 s at `low` and 62.0 s at `xhigh`**
- Both efforts gave the same wrong answer to a day-of-week question

More reasoning is not reliably more accuracy. `qwen-think low` is the default
here for good reason.

## Qwen Code integration

`qwen-local-4` and `qwen-local-8` expect providers in `~/.qwen/settings.json`
pointing at `http://127.0.0.1:8080/v1`, with the model id set to the **absolute
path** of the model directory. The server hot-swaps quants on request in about
2 seconds, so selecting a different model in the client actually changes what
is loaded.

**Upgrading from 3.8?** The Qwen4 model directories are new ids, so add a
provider for each. Qwen Code takes the address from these settings, not from the
launcher. `qwen-local-4`, `qwen-local-8` and `qwen-spark` warn when no provider
matches the model and address in their banner. They read only
`~/.qwen/settings.json`, and a warning does not stop the launch.

One thing to cap: Qwen Code reserves **64,000 tokens for generation** on every
request, which the server budgets against `--max-kv-size`. Setting
`"max_tokens": 16384` in the provider's `generationConfig` frees ~48k of that
budget for the prompt.
