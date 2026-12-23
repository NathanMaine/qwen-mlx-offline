# Qwen4-35B-A3B, measurements and research

The Qwen4 counterpart of [BENCHMARKS.md](BENCHMARKS.md), which holds the
Qwen3.8 record.

**What was measured where.** Every Qwen4 number here comes from the DGX Spark
described in [SPARK.md](SPARK.md). **Qwen4 has not been measured on a Mac.**
Figures from other people are labelled external.

**Collection date:** 2026-12-23

---

## 1. Test environment

| | |
|---|---|
| Server | DGX Spark, GB10, 128 GB unified, driver 595.84 |
| Engine | vLLM `0.1.dev26393+gf247de72b`, image digest `sha256:63a160daa7b2...` |
| Weights | `Qwen/Qwen4-35B-A3B-FP8` @ `4d35041fcd017a5608bd83bb65388757919d029c` |
| Serving flags | [spark/run-qwen4-35b-a3b-fp8.sh](../spark/run-qwen4-35b-a3b-fp8.sh), MTP 3, prefix caching on |
| Client | A laptop on the same LAN, streaming |
| Tool | [scripts/spark_bench.py](../scripts/spark_bench.py), standard library only |

The server was shared during the session. That is why the tool exists; see
section 4.3.

---

## 2. The model

Base: [`Qwen/Qwen4-35B-A3B`](https://huggingface.co/Qwen/Qwen4-35B-A3B),
Apache-2.0, published 2026-12-03.

### 2.1 Architecture (model card and `config.json`)

| Field | Qwen4-35B-A3B | Qwen3.8-27B, for comparison |
|---|---|---|
| `model_type` | `qwen4_moe` | `qwen3_5` |
| Parameters | 35B, **3B active per token**, plus a 20B n-gram embedding and 2B MTP | 27B dense |
| Experts | 256, of which 8 routed + 1 shared are active | none |
| Layers | **40**: 30 linear attention (Gated DeltaNet) + 10 sparse attention | 64: 48 linear + 16 full |
| `full_attention_interval` | 4 | 4 |
| `hidden_size` | 2048 | 5120 |
| `vocab_size` | 248320 | 248320 |
| `max_position_embeddings` | **1,048,576** | 262,144 |
| `mtp_num_hidden_layers` | 1 | 1 |
| n-gram embedding | 10,000,000 rows, width 2048, read at layer 2 | none |
| Vision encoder | yes, 27 blocks (image input not tested here) | yes |

**Naming trap, again.** vLLM loads this model with kernels named `Qwen4Exp*`
(`Qwen4ExpMTP`, `QWEN4_EXP_QSA_TRITON`). Those are from Qwen3.8-Flash-Next,
which the model card describes as the first release of the Qwen4 architecture.
The name says which code runs, not which model you have.

**What the n-gram table means in practice.** Its 20B parameters are a lookup
table, not compute: a token reads a few rows. vLLM keeps it in host RAM. It does
not slow decoding, but it does occupy memory.

### 2.2 Recommended sampling

`generation_config.json` is unchanged from 3.8:

```json
{ "do_sample": true, "temperature": 1.0, "top_k": 20, "top_p": 0.95 }
```

The model card adds a separate set for no-thinking mode: temperature 0.7,
top_p 0.80, top_k 20, presence_penalty 1.5.

---

## 3. MTP speculative decoding

The drafter is **inside** the official checkpoint, so the Spark needs no second
download. (On 3.8 the MLX conversion had stripped it.)

Acceptance, from the server's own counters over 42,334 draft rounds of mixed
traffic:

| Drafted position | Accepted |
|---|---|
| 1st token | 81.9% |
| 2nd token | 40.6% |
| 3rd token | 9.8% |

That is 2.32 tokens per verification step on average. The speed runs below
accepted 45 to 47% of all drafted tokens. The counters are the server's
`vllm:spec_decode_*` metrics (`curl -s http://SPARK_HOST:8000/metrics | grep spec_decode`).

The third draft token is rarely accepted. Unsloth, measuring llama.cpp on a Mac,
recommends 2 draft tokens over 3 (external,
[guide](https://unsloth.ai/docs/models/qwen4)). We have not measured either 2
draft tokens or MTP off, because both need a restart of a server in use. **So
this repo makes no speedup claim for MTP on Qwen4.**

---

## 4. Throughput

### 4.1 Single request by prompt size

```bash
python3 scripts/spark_bench.py --base-url http://SPARK_HOST:8000 \
  speed --prompt-tokens 2048 8192 32768 131072
```

Reasoning off, 256 output tokens forced, a unique prompt per run so the prefix
cache cannot help, 3 clean runs per row, mean ± stdev.

| Prompt tokens | Decode t/s | Time to first token | Prefill t/s | MTP acceptance |
|---|---|---|---|---|
| 2,063 | **41.4 ± 0.3** | 0.5 s | 4006 ± 78 | 47% |
| 8,119 | **40.9 ± 2.1** | 1.9 s | 4333 ± 15 | 47% |
| 32,200 | **40.8 ± 0.9** | 7.5 s | 4307 ± 27 | 47% |
| 128,641 | **39.8 ± 0.7** | 31.4 s | 4101 ± 15 | 45% |

This table was collected just before the tool gained one more cleanliness check
(nobody else running when a sample ends). Sections 4.2, 5.2 and 6 were measured
after it.

**Decode speed barely moves with context**: 41.4 at 2K, 39.8 at 128K, about 4%.
On the Mac, 3.8 lost 20 to 26% by 8K. Different hardware and engine, so this is
not proof that the model alone is responsible.

**Time to first token is the real cost of a long context**: 31 s to read 128K
tokens. The prefix cache avoids it when a conversation repeats its start, which
this benchmark deliberately defeats.

### 4.2 Requests in flight

```bash
python3 scripts/spark_bench.py --base-url http://SPARK_HOST:8000 concurrency
```

| In flight | Aggregate t/s | Per request t/s |
|---|---|---|
| 1 | 38.2 to 42.1 | 38.7 to 42.8 |
| 4 | **95.7 to 96.8** | 25.1 to 25.4 |

Three clean runs per row. Four at once gives about 2.4 times the total output,
and each caller keeps about 60% of single-request speed. Four is the configured
maximum.

### 4.3 Contended versus clean: much larger than on the Mac

Another client was sending large prompts during part of the session. The same
short request, minutes apart (an ad hoc streaming probe, not in the repo):

| Condition | Decode t/s | What the stream looked like |
|---|---|---|
| Clean | 41.9 to 42.8 | A chunk about every 58 ms |
| Contended | 7.9 to 10.5 | 11 to 14 stalls over 0.5 s, 12 to 16 s of a 512-token reply spent waiting |

On the Mac, five busy sessions cost 3 to 5% of 3.8's decode speed. Here, another
request's long prompt stalls everyone's decoding while it is read.

This matters for measuring. `llama-benchy` 0.4.0, the harness used for the 3.8
tables, reported a 14.3 t/s average against a 32 t/s peak while that client was
active. So `spark_bench.py` reads vLLM's token counters before and after every
run, labels each sample clean or contended, and never averages the two.

---

## 5. Reasoning

### 5.1 Effort levels changed from 3.8

| | Qwen3.8 | Qwen4 |
|---|---|---|
| Levels | `low`, `medium`, `xhigh` | `off`, `low`, `high`, `xhigh` (the API also takes `none`) |
| Default when thinking | `xhigh` | `high` |
| `medium` | accepted | **rejected (HTTP 400)** |

`qq` and `qwen-think` check this and tell you which levels the model accepts.

### 5.2 Cost on short questions

Six questions, one sample each, output tokens include reasoning.

```bash
python3 scripts/spark_bench.py --base-url http://SPARK_HOST:8000 effort
```

| Effort | Correct | Mean wall time | Mean output tokens |
|---|---|---|---|
| none | 4/6 | 0.3 s | 11 |
| low | 6/6 | 0.9 s | 36 |
| high | 6/6 | 1.3 s | 54 |
| xhigh | 6/6 | 1.9 s | 81 |

One sample each is noisy: an earlier run of the same command scored 3/6 at
`none`. Section 6 repeats each question.

On Qwen3.8 an `xhigh` answer to a short question took 62 s. Here every level
answered in under 2 s on average, which matches the model card's claim of much
shorter thinking. **That is not a promise for hard ones:** in an earlier single
test, one hard maths prompt at `low` used a full 16,384-token budget over 413 s
without finishing.

---

## 6. Quality spot checks

**Far too small to establish quality.** Reported because one result is strong
enough to change how you should call the model.

The same questions as the 3.8 record, each repeated 20 times, server default
sampling:

```bash
python3 scripts/spark_bench.py --base-url http://SPARK_HOST:8000 \
  effort --efforts none low --repeat 20
```

| Question | Expected | Reasoning off | Reasoning `low` |
|---|---|---|---|
| 17 × 23 | 391 | 20/20 | 20/20 |
| Smallest taxicab number | 1729 | 20/20 | 20/20 |
| Bat and ball | $0.05 | 20/20 | 20/20 |
| Primes 1 to 30 | 10 | **12/20** | 20/20 |
| listen / silent anagram | yes | **0/20** | 19/20 |
| Monday + 45 days | Thursday | **0/20** | 20/20 |
| **Total** | | **72/120** | **119/120** |

The card's no-thinking sampling changed nothing: 72/120, the same count on every
question.

```bash
python3 scripts/spark_bench.py --base-url http://SPARK_HOST:8000 \
  effort --efforts none --repeat 20 \
  --extra '{"temperature":0.7,"top_p":0.8,"top_k":20,"presence_penalty":1.5}'
```

Each prompt asks for a one-word or number-only reply. In a few ad hoc tries
without that instruction the anagram answer was sometimes right, so the failure
belongs to terse answers with reasoning off.

**Takeaway:** when a reasoning-off call demands an instant short answer, check
it, or use `low` and pay about a second.

Qwen3.8 on the Mac scored 5/5 on the first five questions with reasoning off, and
both of its builds missed the weekday one. The runtimes and sampling differ, so
that is context, not a ranking.

---

## 7. Sampling behaviour

```bash
python3 scripts/spark_bench.py --base-url http://SPARK_HOST:8000 sampling
```

| Request | Three identical requests gave |
|---|---|
| Server defaults | 3 different outputs |
| `temperature: 0` | 1 output |

The `mlx_vlm` server used for 3.8 returned byte-identical output at any
temperature. If you relied on that, it does not carry over: set temperature to 0.

---

## 8. Memory and startup

| | |
|---|---|
| Model loading | 37.39 GiB in 79 s |
| KV cache | pinned 16 GiB, 1,219,149 tokens |
| Engine total (`nvidia-smi`) | 58,804 MiB |
| Time until the API answers | about 4 minutes |

More in [SPARK.md](SPARK.md#4-memory-budget) and [STABILITY.md](STABILITY.md).

---

## 9. Qwen4 on a Mac: status

**Wired up, not yet measured.** What is and is not known:

| | Status |
|---|---|
| The scripts against a real `mlx_vlm.server` 0.8.6 (start, ask, offline check, stop) | Verified on a Mac, **with a 335 MB stand-in model**, not Qwen4 |
| `mlx-vlm` 0.8.6 contains a `qwen4_moe` model | Verified by reading the released package |
| Real Qwen4 weights loading and generating | **Not tested** |
| Speed, memory, quality on Apple Silicon | **Not measured** |
| MTP on Mac | **Not tested.** The plain 4-bit build has no drafter. Community `-mtp` builds bundle one, and the 0.8.6 code can split it out, so `QWEN_DRAFT_MODEL` pointed at the same directory should work |

External figures, to size your machine:

| Claim | Source |
|---|---|
| `mlx-community` 4-bit is 32.2 GB; peak about 33 GB on an M3 Ultra | [model card](https://huggingface.co/mlx-community/Qwen4-35B-A3B-4bit) |
| Unsloth text-only MLX 4-bit on an M5 Max: about 75 t/s at 512 tokens, peak 35 to 36 GB | [Unsloth guide](https://unsloth.ai/docs/models/qwen4) |

The repo asks for 48 GB for the 4-bit and 96 GB for the 8-bit (60 GB of
weights). Those floors are derived from the sizes above, not tested.

No Qwen4 MTP build is made the default: some need `trust_remote_code`, and none
has been run here.

---

## 10. What was not run

- A llama.cpp cross-check, which the 3.8 record has. Qwen4 GGUF builds exist
  ([Unsloth](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF)).
- MTP off, or 2 draft tokens, on the Spark.
- Long agentic sessions under measurement.
- Image input.

---

## 11. Summary

1. **About 41 t/s for one request** on a DGX Spark, about 96 t/s across four.
2. **Context length barely affects decode speed** (4% from 2K to 128K); it costs
   time to first token instead (31 s at 128K).
3. **Another caller's long prompt can cut your speed by three quarters.**
   Measure with contention detection or the average will mislead you.
4. **Reasoning off can fail easy-looking questions**: 72 of 120, against 119 of
   120 at `low`, which costs about a second.
5. **`medium` effort is gone**, and thinking is on by default.
6. **The MTP drafter ships in the checkpoint**; its third draft token is accepted
   under 10% of the time.
7. **The Mac path is wired but unmeasured.**
