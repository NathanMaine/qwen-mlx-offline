#!/usr/bin/env bash
# Serve Qwen4-35B-A3B-FP8 with vLLM on a DGX Spark (GB10). Run this ON the Spark.
# Flags come from recipes.vllm.ai/Qwen/Qwen4-35B-A3B (hardware=dgx_spark_gb10),
# with two local changes. Why each one is here: docs/SPARK.md.
#
# Two defaults are deliberately safer than our running server:
#   BIND=127.0.0.1   ours uses 0.0.0.0 so other machines on the LAN can reach it.
#                    There is NO API key: anyone who can reach the port can use it.
#   PRIVILEGED=0     ours was started with --privileged, which gives the container
#                    full access to the host. Starting without it is UNTESTED.
# To reproduce ours exactly:  BIND=0.0.0.0 PRIVILEGED=1 ./run-qwen4-35b-a3b-fp8.sh
#
# WARNING: this removes and recreates the container named below.
set -euo pipefail

MODEL_DIR="${MODEL_DIR:-$HOME/models/Qwen4-35B-A3B-FP8}"
CACHE_DIR="${CACHE_DIR:-$HOME/.cache/vllm-qwen4}"
NAME="${NAME:-qwen4-35b-a3b}"
PORT="${PORT:-8000}"
BIND="${BIND:-127.0.0.1}"
# The image tag is a development build and can move. This digest is what was measured.
IMAGE="${IMAGE:-vllm/vllm-openai@sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286}"

[ -f "$MODEL_DIR/config.json" ] || { echo "no weights at $MODEL_DIR (see docs/SPARK.md)" >&2; exit 1; }

PRIV=""
[ "${PRIVILEGED:-0}" = 1 ] && PRIV="--privileged"

docker rm -f "$NAME" 2>/dev/null || true
mkdir -p "$CACHE_DIR"/{vllm,triton,flashinfer}

docker run -d --name "$NAME" --restart "${RESTART_POLICY:-unless-stopped}" \
  --gpus all $PRIV --ipc=host -p "$BIND:$PORT:8000" \
  -v "$MODEL_DIR":/models/qwen4-35b-a3b:ro \
  -v "$CACHE_DIR/vllm":/root/.cache/vllm \
  -v "$CACHE_DIR/triton":/root/.triton \
  -v "$CACHE_DIR/flashinfer":/root/.cache/flashinfer \
  -e VLLM_USE_RUST_FRONTEND=1 \
  "$IMAGE" \
  /models/qwen4-35b-a3b \
  --served-model-name qwen4-35b-a3b-fp8 ${MODEL_ALIASES:-} \
  --host 0.0.0.0 --port 8000 \
  --trust-remote-code \
  --enable-prefix-caching \
  --tensor-parallel-size 1 \
  --max-model-len 262144 \
  --max-num-seqs 4 \
  --disable-flashinfer-autotune \
  --attention-config.indexer_kv_dtype fp8 \
  --kv-cache-dtype fp8 \
  --gpu-memory-utilization 0.75 \
  --kv-cache-memory-bytes 17179869184 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen4 \
  --reasoning-parser qwen4 \
  --speculative-config '{"method":"mtp","num_speculative_tokens":3,"index_share_for_mtp_iteration":true}'

echo "started; follow with: docker logs -f $NAME"
