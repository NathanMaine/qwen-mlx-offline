# How Qwen4 is served on the DGX Spark

One vLLM container on one DGX Spark serves **Qwen4-35B-A3B** to the whole LAN
through an OpenAI-compatible API. About 41 tokens/second for a single request,
with 256K context per request. Measurements are in
[QWEN4-BENCHMARKS.md](QWEN4-BENCHMARKS.md).

Read from the running server on 2026-12-23. Addresses are placeholders:
replace `SPARK_HOST` with your own machine.

```mermaid
flowchart LR
    subgraph laptop["Laptop and apps"]
        code["Qwen Code<br/>via qwen-spark"]
        other["Any OpenAI client"]
    end
    subgraph spark["DGX Spark (GB10, 128 GB unified)"]
        vllm["vllm serve<br/>in Docker"]
        weights[("FP8 weights<br/>read-only mount")]
        kv["KV cache<br/>pinned at 16 GiB"]
        ngram["n-gram table<br/>in host RAM"]
        mtp["MTP drafter<br/>3 tokens ahead"]
    end
    code -- "LAN, port 8000" --> vllm
    other -- "LAN, port 8000" --> vllm
    weights --> vllm
    vllm --- kv
    vllm --- ngram
    vllm --- mtp
```

`qq` is not a client of this server: it only calls `127.0.0.1`.

## The stack

| Layer | Version |
|---|---|
| Hardware | NVIDIA DGX Spark (GB10, aarch64), 128 GB unified memory |
| OS | DGX OS 7.4.0 (OTA), Ubuntu 24.04.4, kernel 6.17.0-1029-nvidia |
| GPU driver | 595.84 |
| Docker | 29.1.3, with the NVIDIA container runtime |
| Image | `vllm/vllm-openai:qwen4`, digest `sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286` |
| vLLM | `0.1.dev26393+gf247de72b` (a development build), Rust frontend |
| Model | `Qwen/Qwen4-35B-A3B-FP8` @ `4d35041fcd017a5608bd83bb65388757919d029c`, 57 GB on disk, Apache-2.0 |

## 1. Get the weights

```bash
hf download Qwen/Qwen4-35B-A3B-FP8 \
  --revision 4d35041fcd017a5608bd83bb65388757919d029c \
  --local-dir ~/models/Qwen4-35B-A3B-FP8
```

## 2. Start the server

[spark/run-qwen4-35b-a3b-fp8.sh](../spark/run-qwen4-35b-a3b-fp8.sh) is the
launcher. Copy it to the Spark and run it.

```bash
BIND=0.0.0.0 ./run-qwen4-35b-a3b-fp8.sh   # reachable from the LAN
docker logs -f qwen4-35b-a3b
```

It binds `127.0.0.1` and runs unprivileged unless told otherwise. Our server was
started with `BIND=0.0.0.0 PRIVILEGED=1`; the unprivileged start has not been
tested. Allow about 4 minutes before `/v1/models` answers. Loading the weights
took 79 s on the measured boot; the rest is engine warmup.

The launcher reads these environment variables:

| Variable | Default | What it does |
|---|---|---|
| `BIND` | `127.0.0.1` | Host address the port is published on |
| `PORT` | `8000` | Host port |
| `PRIVILEGED` | `0` | `1` adds `--privileged` |
| `MODEL_DIR` | `~/models/Qwen4-35B-A3B-FP8` | Weights, mounted read-only |
| `CACHE_DIR` | `~/.cache/vllm-qwen4` | vLLM, Triton and FlashInfer caches |
| `NAME` | `qwen4-35b-a3b` | Container name. A container with this name is removed first |
| `RESTART_POLICY` | `unless-stopped` | Docker restart policy |
| `IMAGE` | the measured digest | Container image |
| `MODEL_ALIASES` | none | Extra names the server answers to |

## 3. Why the flags are what they are

| Flag | Why |
|---|---|
| `--kv-cache-memory-bytes 17179869184` | **The important one.** Pins the KV cache at 16 GiB. On GB10 the GPU and CPU share memory, and `--gpu-memory-utilization` alone sizes the cache from whatever is free. An unbounded setting hard-crashed this box with an earlier model |
| `--gpu-memory-utilization 0.75` | GPU and CPU share one pool, so leave room for the host |
| `--max-model-len 262144` | The model is natively 1M. Pinned at 256K; raise it only after checking the cache still fits |
| `--max-num-seqs 4` | Four requests in flight |
| `--kv-cache-dtype fp8` and `indexer_kv_dtype fp8` | The recipe page uses an NVFP4 cache, which needs a nightly build. This image needs FP8 on GB10 |
| `--speculative-config` MTP, 3 tokens | The drafter ships inside the checkpoint. No separate download |
| `--tool-call-parser qwen4`, `--reasoning-parser qwen4` | Structured tool calls, and reasoning returned separately from the answer |
| `--enable-prefix-caching` | On. A vLLM prefix-caching bug on GB10 (vllm#54173) made us run the previous model with it off; whether it affects Qwen4 is unknown |
| `--trust-remote-code` | The checkpoint ships its own tokenizer code. It executes on load, so pin the revision |

## 4. Memory budget

| Item | Size |
|---|---|
| Weights in GPU memory | 37.39 GiB |
| KV cache (pinned) | 16 GiB, 1,219,149 tokens, or 4.65 full 256K requests |
| vLLM engine as `nvidia-smi` reports it | 58,804 MiB |
| n-gram embedding table | Held in host RAM (`cpu_offload=True, disk_offload=False`). The vLLM recipe gives 20.5 GB for FP8 |
| Available on the host with this and other services running | 19 GiB of 121 |

`nvidia-smi` reports total GPU memory as `[N/A]` on GB10. Use `free -g` and read
the `available` column. Watch it: over five days in December it drifted from
about 19 GiB down to 16 to 18 GiB, cause not determined.

## 5. Use it

From a laptop with this repo installed:

```bash
QWEN_SPARK_HOST=SPARK_HOST qwen-spark
```

`qwen-spark` checks that the server answers, then starts Qwen Code with model
`qwen4-35b-a3b-fp8`. Qwen Code reads the URL from its own settings, so
`~/.qwen/settings.json` needs a provider whose `id` is that model name and whose
`baseUrl` is `http://SPARK_HOST:8000/v1`.

Any OpenAI-compatible client works. Any non-empty string will do as the API key.

```bash
curl -s http://SPARK_HOST:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen4-35b-a3b-fp8","messages":[{"role":"user","content":"Say hi."}],
       "max_tokens":300,"reasoning_effort":"low"}'
```

### Thinking is on by default

| Request field | Result |
|---|---|
| nothing | Thinks |
| `"reasoning_effort": "none"` | No thinking |
| `"reasoning_effort": "low"`, `"high"`, `"xhigh"` | Thinks |
| `"reasoning_effort": "medium"` or `"minimal"` | **HTTP 400** |
| `"chat_template_kwargs": {"enable_thinking": false}` | No thinking |

A client with a small `max_tokens` that sends nothing can spend the whole budget
on reasoning and get an empty answer. When we switched models, several clients
written for a server that did not think by default needed
`enable_thinking: false` added.

No thinking is fast but can be wrong on questions that look trivial. See the
[spot checks](QWEN4-BENCHMARKS.md#6-quality-spot-checks).

### Sampling

The model card recommends:

| Mode | temperature | top_p | top_k | presence_penalty |
|---|---|---|---|---|
| Thinking | 1.0 | 0.95 | 20 | 0.0 |
| No thinking | 0.7 | 0.80 | 20 | 1.5 |

## 6. Swapping models without breaking clients

The server can answer to several names. Ours still answers to the two previous
models' ids, so clients configured for them kept working:

```bash
MODEL_ALIASES="qwen38-27b-unsloth-nvfp4 qwen38-flash-next-nvfp4" \
  BIND=0.0.0.0 ./run-qwen4-35b-a3b-fp8.sh
```

The cost: a log or database row that records an old name after the switch was
produced by Qwen4. Split on timestamp when comparing.

## 7. Operate it

```bash
docker restart qwen4-35b-a3b                  # about 4 minutes until it answers

# Full stop and start. vLLM does not reliably release unified memory on exit
# (vllm#57657), so drop the page cache in between.
docker stop qwen4-35b-a3b
sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'
docker start qwen4-35b-a3b
```

**After a reboot** the container comes back on its own (`--restart
unless-stopped`). As a second safety net we run a small script from cron
(`@reboot sleep 60`) that does nothing if the server answers or is still loading,
and otherwise starts or recreates the container.

**Daily check:**

```bash
curl -s -m 5 http://localhost:8000/v1/models | grep -o qwen4-35b-a3b-fp8 || echo DOWN
free -g | sed -n 2p
docker logs --since 24h qwen4-35b-a3b 2>&1 | grep -c -E "ERROR|Traceback"
journalctl -u earlyoom --since "-24h" --no-pager | grep -i -E "sending|kill"
```

We run `earlyoom` as a last line of defence against memory exhaustion, which on
a unified-memory box takes the whole machine down rather than one process.

**Drafter and load statistics** are on `/metrics` (`vllm:spec_decode_*`,
`vllm:num_requests_running`).

**Keep the previous model** as a stopped container with its weights until the new
one has proved itself. Never run both at once: they will not fit.

## 8. Security

There is no password, and ours listens on every interface so LAN clients can
reach it. Anyone who can reach port 8000 can use the model and see server
metrics. Keep it on a trusted network, never forward the port to the internet,
and add `--api-key` if that is not enough (we have not tested it here).

## How we got here

| When | Served | Decode, single request | Note |
|---|---|---|---|
| August 2026 | Qwen3.8-27B, NVFP4 | 22.3 tok/s | The `qwen-spark` target in the first release |
| November 2026 | Qwen3.8-Flash-Next, NVFP4 | 36.1 tok/s | First use of the Qwen4 architecture here |
| December 2026 | Qwen4-35B-A3B, FP8 | 41.4 tok/s | Current |

The first two rows come from our earlier notes and used a different script and
prompts from the third. Read them as a history, not a controlled comparison.
