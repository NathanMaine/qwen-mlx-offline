#!/usr/bin/env python3
"""Measure a vLLM server that other people may be using at the same time.

A shared server makes a naive benchmark lie: somebody else's long prompt stalls
your decode and the average quietly halves. This reads vLLM's own token counters
around every run, so each sample is labelled CLEAN (nobody else did any work
while it ran) or CONTENDED, and the two are never averaged together.

  spark_bench.py speed     decode rate, time to first token, prefill, MTP acceptance
  spark_bench.py concurrency   throughput with several requests in flight
  spark_bench.py effort    reasoning effort levels: wall time, tokens, correctness
  spark_bench.py sampling  is output deterministic, which effort values are refused

  --base-url defaults to $QWEN_SPARK_URL or http://127.0.0.1:8000
Standard library only. Read-only: it sends requests and reads /metrics.
"""
import argparse
import json
import os
import random
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

WORDS = ("cache memory token layer decode prompt server model weight tensor batch "
         "kernel shard index attention router expert graph schedule window buffer "
         "stream sample verify draft accept reject offload disk page unified").split()

QUESTIONS = [
    ("17 x 23", "What is 17 multiplied by 23? Reply with the number only.", r"\b391\b"),
    ("taxicab", "What is the smallest taxicab number? Reply with the number only.", r"\b1729\b"),
    ("bat and ball", "A bat and a ball cost $1.10. The bat costs $1.00 more than the ball. "
                     "What does the ball cost? Reply with the amount only.", r"(?i)(?<![\d.])0?\.05(?!\d)|(?<![\d.])(?:5|five)\s*(?:cents?\b|¢)"),
    ("primes 1-30", "How many prime numbers are there between 1 and 30? Reply with the number only.", r"\b10\b"),
    ("anagram", "Are 'listen' and 'silent' anagrams? Reply yes or no only.", r"(?i)\byes\b"),
    ("weekday", "Today is Monday. What day of the week is it 45 days from now? "
                "Reply with the day only.", r"(?i)\bthursday\b"),
]


def metrics(base):
    """Sum the vLLM counters we care about. Empty dict if /metrics is absent."""
    try:
        with urllib.request.urlopen(f"{base}/metrics", timeout=10) as r:
            text = r.read().decode()
    except (urllib.error.URLError, OSError):
        return {}
    out = {}
    for line in text.splitlines():
        m = re.match(r"vllm:(prompt_tokens_total|generation_tokens_total|"
                     r"spec_decode_num_draft_tokens_total|spec_decode_num_accepted_tokens_total|"
                     r"num_requests_running)(?:\{[^}]*\})?\s+([0-9.eE+]+)", line)
        if m:
            out[m.group(1)] = out.get(m.group(1), 0.0) + float(m.group(2))
    return out


def chat(base, model, prompt, max_tokens, extra):
    """One streamed request. Returns timing, usage and text."""
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens, "stream": True,
            "stream_options": {"include_usage": True}, **extra}
    req = urllib.request.Request(f"{base}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    first = last = None
    usage, finish, text, thought = {}, None, [], []
    with urllib.request.urlopen(req, timeout=900) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            data = json.loads(line[5:])
            if data.get("error"):
                raise RuntimeError(f"server error: {data['error']}")
            usage = data.get("usage") or usage
            for choice in data.get("choices", []):
                finish = choice.get("finish_reason") or finish
                delta = choice.get("delta", {})
                content = delta.get("content") or ""
                reasoning = delta.get("reasoning") or delta.get("reasoning_content") or ""
                if content or reasoning:
                    last = time.perf_counter()
                    first = first or last
                    text.append(content)
                    thought.append(reasoning)
    total = time.perf_counter() - t0
    if not usage:
        raise RuntimeError("server returned no usage block")
    return {"ttft": (first - t0) if first else None, "total": total,
            "span": (last - first) if first else 0.0,
            "prompt_tokens": usage["prompt_tokens"],
            "completion_tokens": usage["completion_tokens"],
            "finish": finish, "content": "".join(text), "reasoning": "".join(thought)}


def judge(before, after, prompt_tokens, completion_tokens, slack=64):
    """Did anyone else use the server between two snapshots? None if unknowable."""
    needed = ("prompt_tokens_total", "generation_tokens_total")
    if any(k not in before or k not in after for k in needed):
        return None
    own = dict(zip(needed, (prompt_tokens, completion_tokens)))
    return (before.get("num_requests_running", 0) == 0
            and after.get("num_requests_running", 0) == 0
            and all(after[k] - before[k] - own[k] <= slack for k in needed))


def measured(base, model, prompt, max_tokens, extra):
    """Run one request and decide whether anyone else used the server meanwhile."""
    before = metrics(base)
    r = chat(base, model, prompt, max_tokens, extra)
    time.sleep(1.0)  # counters lag the last chunk slightly
    after = metrics(base)
    delta = {k: after.get(k, 0) - before.get(k, 0) for k in after}
    r["clean"] = judge(before, after, r["prompt_tokens"], r["completion_tokens"])
    r["drafted"] = delta.get("spec_decode_num_draft_tokens_total", 0)
    r["accepted"] = delta.get("spec_decode_num_accepted_tokens_total", 0)
    return r


def filler(tokens, seed):
    """Unique text of roughly `tokens` tokens, so the prefix cache cannot help."""
    rng = random.Random(seed)
    return (f"Run {seed}. " + " ".join(rng.choice(WORDS) for _ in range(int(tokens * 0.95)))
            + "\n\nIgnore the word list above and explain how a hash map works, in detail.")


def spread(values):
    if not values:
        return "-"
    if len(values) == 1:
        return f"{values[0]:.1f}"
    return f"{statistics.mean(values):.1f} ± {statistics.stdev(values):.1f}"


LABELS = {True: "clean", False: "contended", None: "unknown"}


def cmd_speed(args):
    thinking_off = {"reasoning_effort": "none", "ignore_eos": True}
    results = []
    for size in args.prompt_tokens:
        buckets = {True: [], False: [], None: []}
        for attempt in range(args.max_attempts):
            seed = time.time_ns()
            r = measured(args.base_url, args.model, filler(size, seed), args.tg, thinking_off)
            if r["completion_tokens"] < 2 or r["span"] <= 0:
                raise RuntimeError(f"run produced no measurable output: {r['finish']}")
            r["decode"] = (r["completion_tokens"] - 1) / r["span"]
            r["prefill"] = r["prompt_tokens"] / r["ttft"]
            buckets[r["clean"]].append(r)
            print(f"  ~{size:>6} tok  attempt {attempt + 1}: {r['decode']:5.1f} t/s  "
                  f"ttft {r['ttft']:5.2f}s  {LABELS[r['clean']]}", file=sys.stderr)
            # Without usable counters no run can ever be called clean, so stop
            # at the runs asked for instead of hammering the server.
            never_judged = not (buckets[True] or buckets[False])
            if len(buckets[True]) >= args.runs or (never_judged and len(buckets[None]) >= args.runs):
                break
            if r["clean"] is False:
                time.sleep(args.backoff)
        results.append((size, buckets))

    print("| Prompt tokens | Condition | Runs | Decode t/s | TTFT s | Prefill t/s | MTP acceptance |")
    print("|---|---|---|---|---|---|---|")
    for size, buckets in results:
        for key, label in LABELS.items():
            rs = buckets[key]
            if not rs:
                continue
            drafted = sum(r["drafted"] for r in rs)
            acc = f"{100 * sum(r['accepted'] for r in rs) / drafted:.0f}%" if drafted and key else "-"
            print(f"| {rs[0]['prompt_tokens']} | {label} | {len(rs)} | "
                  f"{spread([r['decode'] for r in rs])} | {spread([r['ttft'] for r in rs])} | "
                  f"{spread([r['prefill'] for r in rs])} | {acc} |")
    if any(len(b[True]) < args.runs for _, b in results):  # includes "unknown"
        print(f"\nWARNING: fewer than {args.runs} clean runs for at least one size.")


def cmd_concurrency(args):
    """Aggregate and per-request decode rate with N identical-sized requests in flight."""
    print("| Requests in flight | Condition | Aggregate t/s | Per request t/s |")
    print("|---|---|---|---|")
    for n in args.levels:
        for _ in range(args.runs):
            before = metrics(args.base_url)
            start = time.perf_counter()
            with ThreadPoolExecutor(n) as pool:
                rs = list(pool.map(lambda i: chat(args.base_url, args.model,
                                                  filler(512, time.time_ns() + i), args.tg,
                                                  {"reasoning_effort": "none", "ignore_eos": True}),
                                   range(n)))
            wall = time.perf_counter() - start
            time.sleep(1.0)
            after = metrics(args.base_url)
            label = LABELS[judge(before, after, sum(r["prompt_tokens"] for r in rs),
                                 sum(r["completion_tokens"] for r in rs))]
            total = sum(r["completion_tokens"] for r in rs) / wall
            each = [(r["completion_tokens"] - 1) / r["span"] for r in rs if r["span"] > 0]
            print(f"| {n} | {label} | {total:.1f} | {spread(each)} |")


def cmd_effort(args):
    print("| Effort | Correct | Mean wall s | Mean output tokens | Runs with no answer | Clean runs |")
    print("|---|---|---|---|---|---|")
    passed = {}
    for effort in args.efforts:
        rs, wrong = [], []
        for name, question, pattern in QUESTIONS:
            passed[name, effort] = 0
            for _ in range(args.repeat):
                r = measured(args.base_url, args.model, question, args.max_tokens,
                             {"reasoning_effort": effort, **args.extra})
                rs.append(r)
                ok = bool(re.search(pattern, r["content"]))
                passed[name, effort] += ok
                if not ok:
                    wrong.append(f"{name}: {r['content'].strip()[:40]!r} ({r['finish']})")
                print(f"  {effort:5} {name:13} {r['total']:6.1f}s {r['completion_tokens']:6} tok "
                      f"{'ok' if ok else 'WRONG'}", file=sys.stderr)
        empty = sum(not r["content"].strip() for r in rs)
        print(f"| {effort} | {sum(passed[n, effort] for n, _, _ in QUESTIONS)}/{len(rs)} | "
              f"{statistics.mean(r['total'] for r in rs):.1f} | "
              f"{statistics.mean(r['completion_tokens'] for r in rs):.0f} | {empty} | "
              f"{sum(bool(r['clean']) for r in rs)}/{len(rs)} |")
        for w in wrong:
            print(f"  wrong at {effort}: {w}", file=sys.stderr)
    if args.repeat > 1:
        print("\n| Question | " + " | ".join(args.efforts) + " |")
        print("|---|" + "---|" * len(args.efforts))
        for name, _, _ in QUESTIONS:
            cells = " | ".join(f"{passed[name, e]}/{args.repeat}" for e in args.efforts)
            print(f"| {name} | {cells} |")


def cmd_sampling(args):
    prompt = "Invent a name for a lighthouse and describe it in one sentence."
    for label, extra in (("server defaults", {}), ("temperature 0", {"temperature": 0.0})):
        outs = [chat(args.base_url, args.model, prompt, 60,
                     {"reasoning_effort": "none", **extra})["content"] for _ in range(3)]
        print(f"{label}: {len(set(outs))} distinct output(s) from 3 identical requests")
    for effort in ("none", "low", "medium", "high", "xhigh", "minimal"):
        try:
            chat(args.base_url, args.model, "Say ok.", 8, {"reasoning_effort": effort})
            print(f"reasoning_effort={effort}: accepted")
        except urllib.error.HTTPError as e:
            print(f"reasoning_effort={effort}: HTTP {e.code}")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", default=os.environ.get("QWEN_SPARK_URL", "http://127.0.0.1:8000"))
    p.add_argument("--model", default=os.environ.get("QWEN_SPARK_MODEL", "qwen4-35b-a3b-fp8"))
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("speed")
    s.add_argument("--prompt-tokens", type=int, nargs="+", default=[2048, 8192, 32768])
    s.add_argument("--tg", type=int, default=256)
    s.add_argument("--runs", type=int, default=3, help="clean runs wanted per size")
    s.add_argument("--max-attempts", type=int, default=12)
    s.add_argument("--backoff", type=float, default=15.0, help="seconds to wait after a contended run")
    s.set_defaults(func=cmd_speed)
    e = sub.add_parser("effort")
    e.add_argument("--efforts", nargs="+", default=["none", "low", "high", "xhigh"])
    e.add_argument("--max-tokens", type=int, default=16384)
    e.add_argument("--repeat", type=int, default=1, help="samples per question")
    e.add_argument("--extra", type=json.loads, default={},
                   help='more request fields as JSON, e.g. \'{"temperature": 0.7}\'')
    e.set_defaults(func=cmd_effort)
    c = sub.add_parser("concurrency")
    c.add_argument("--levels", type=int, nargs="+", default=[1, 4])
    c.add_argument("--tg", type=int, default=512)
    c.add_argument("--runs", type=int, default=3)
    c.set_defaults(func=cmd_concurrency)
    sub.add_parser("sampling").set_defaults(func=cmd_sampling)
    args = p.parse_args()
    args.base_url = args.base_url.rstrip("/")
    try:
        args.func(args)
    except urllib.error.HTTPError as e:
        sys.exit(f"spark_bench: HTTP {e.code}: {e.read().decode()[:300]}")
    except (urllib.error.URLError, OSError, RuntimeError) as e:
        sys.exit(f"spark_bench: {e}")


if __name__ == "__main__":
    main()
