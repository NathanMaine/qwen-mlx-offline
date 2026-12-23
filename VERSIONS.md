# Pinned versions

## Qwen4 (December 2026)

### Mac runtime

These are the versions the scripts were run against, **with a 335 MB stand-in
model**. Real Qwen4 weights have not been loaded on a Mac by us.

| Component | Version |
|---|---|
| mlx | 0.33.0 |
| mlx-metal | 0.33.0 |
| **mlx-vlm** | **0.8.6** (installed by `install.sh`) |
| transformers | 5.27.1 |
| huggingface_hub | 2.8.0 |
| Jinja2 | 3.1.6 |
| Python | 3.12.8 |

`mlx-lm` is not installed by `mlx-vlm` 0.8.6.

### Mac models

| Build | Repo | Revision | Size |
|---|---|---|---|
| 4-bit | `mlx-community/Qwen4-35B-A3B-4bit` | `8f55c0174eea7d6ee46ccaefdc1b59b219800209` | 32.15 GB |
| 8-bit | `mlx-community/Qwen4-35B-A3B-8bit` | `b53e4e4ca4baad8b669c019e3d84f5235bbc3f91` | 59.88 GB |

Verified against the Hub API on 2026-12-23; sizes are the sum of
`*.safetensors`.

```bash
hf download mlx-community/Qwen4-35B-A3B-4bit \
  --revision 8f55c0174eea7d6ee46ccaefdc1b59b219800209 \
  --local-dir ~/models/Qwen4-35B-A3B-4bit

hf download mlx-community/Qwen4-35B-A3B-8bit \
  --revision b53e4e4ca4baad8b669c019e3d84f5235bbc3f91 \
  --local-dir ~/models/Qwen4-35B-A3B-8bit
```

### DGX Spark (behind every Qwen4 number)

| Component | Version |
|---|---|
| DGX OS | 7.4.0 (OTA), Ubuntu 24.04.4, kernel 6.17.0-1029-nvidia |
| GPU driver | 595.84 |
| Docker | 29.1.3 |
| Image | `vllm/vllm-openai:qwen4` @ `sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286` |
| vLLM | `0.1.dev26393+gf247de72b` |
| Model | `Qwen/Qwen4-35B-A3B-FP8` @ `4d35041fcd017a5608bd83bb65388757919d029c` |

Serving flags: [spark/run-qwen4-35b-a3b-fp8.sh](spark/run-qwen4-35b-a3b-fp8.sh).
Method: [docs/QWEN4-BENCHMARKS.md](docs/QWEN4-BENCHMARKS.md).

---

## Qwen3.8 (August 2026), the original record

To install exactly this: `QWEN_GEN=3.8 ./install.sh`.

Every number in [docs/BENCHMARKS.md](docs/BENCHMARKS.md) was produced by exactly
this combination. It is written down because two things in this stack move
underneath you:

- **`mlx-community` re-quantizes in place.** A repo id is not a version. Pulling
  `Qwen3.8-27B-4bit` today and in three months can hand you different weights
  under the same name, with no warning and no changed path.
- **MLX ships fast.** `pip install -U mlx-vlm` resolves to whatever is current,
  and the speculative-decoding path in particular is young code.

Neither is a criticism — that pace is why this works at all. But a repo whose
value is measured numbers should be able to reproduce them, so here are the
exact inputs.

## Models

| Build | Repo | Revision | Size |
|---|---|---|---|
| 4-bit target | `mlx-community/Qwen3.8-27B-4bit` | `3e6447f082e89cc7f0bc6e5441afd38dfce760ff` | 16.05 GB |
| 8-bit target | `mlx-community/Qwen3.8-27B-8bit` | `815b83c0df8ffd1d1b5244cf75fd6ef14fca9ef9` | 29.50 GB |
| MTP drafter | `mlx-community/Qwen3.8-27B-MTP-4bit` | `b643c01b6d3b094e325edb6ebd832e16c486c575` | 0.24 GB |

All three Apache-2.0. Verified against the Hub API on 2026-08-19 (HTTP 200 with
a matching `id`); sizes are the sum of `*.safetensors`.

Fetch them pinned:

```bash
hf download mlx-community/Qwen3.8-27B-4bit \
  --revision 3e6447f082e89cc7f0bc6e5441afd38dfce760ff \
  --local-dir ~/models/Qwen3.8-27B-4bit

hf download mlx-community/Qwen3.8-27B-MTP-4bit \
  --revision b643c01b6d3b094e325edb6ebd832e16c486c575 \
  --local-dir ~/models/Qwen3.8-27B-MTP-4bit

hf download mlx-community/Qwen3.8-27B-8bit \
  --revision 815b83c0df8ffd1d1b5244cf75fd6ef14fca9ef9 \
  --local-dir ~/models/Qwen3.8-27B-8bit
```

Dropping `--revision` gets you whatever is current, which is usually fine and
occasionally is not the thing that was measured.

## Runtime

| Component | Version |
|---|---|
| mlx | 0.32.0 |
| mlx-metal | 0.32.0 |
| mlx-lm | 0.31.3 |
| **mlx-vlm** | **0.6.14** |
| transformers | 5.15.0 |
| Python | 3.14.6 (Homebrew) |
| llama-benchy | 0.4.0 |
| llama.cpp (cross-check only) | build 10472 (7a556b8f9) |

Pin the one that matters:

```bash
~/.venvs/mlx/bin/python -m pip install "mlx-vlm==0.6.14"
```

`qwen-preflight` prints the installed versions so you can see drift without
hunting for it.

## Benchmark machine

Apple **M5 Max**, 128 GB unified, 18 cores (6P + 12E), arm64 native.
macOS 26.5.2 (25F84) at the start of the window, **26.6.1 (25G76)** at the end —
which matters, because the panic behaviour in
[docs/STABILITY.md](docs/STABILITY.md) changed across that update.

The scripts here run on much less. The 4-bit build wants 32 GB and the 8-bit
wants 64 GB. **Throughput on a smaller or older machine will not match these
numbers** — decode is bound by memory bandwidth, and the M5 Max's 614 GB/s
(vendor figure, not independently verified here) is the denominator behind every
t/s in this repo. Treat the tables as "what this machine did", not "what your
machine will do."

### Not yet measured

Only the M5 Max above has been benchmarked. Runs on other Apple Silicon tiers
are planned and will be added here when they exist; until a table appears with
a machine's name on it, this repo makes **no claim** about what that machine
does. If you run it somewhere else, the numbers are worth having — decode
should scale roughly with memory bandwidth, and it would be useful to know
where that stops holding.
