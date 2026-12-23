"""Stand-in for mlx_vlm.server, modelled on behaviour observed in 0.8.6.

No model, no GPU. It reproduces the parts of the real server that the scripts
depend on, including the awkward ones:
  * a request without "model" is HTTP 422 and the error body echoes the prompt
  * /v1/models can list other cached models besides the loaded one
  * the port answers before the model has finished loading

Environment:
  STUB_LOG         JSON-lines file recording the launch and every chat request
  STUB_LOAD_DELAY  seconds before the model reports loaded (0.8.6 behaviour)
  STUB_LISTEN_DELAY  seconds before the port opens (0.6.14 loads before listening)
  STUB_HEALTH_DELAY  seconds each /health call takes
  STUB_FAIL_LOAD   report a failed preload
  STUB_STREAM_ERROR  stream an error event under HTTP 200
  STUB_STREAM      how the stream ends: reasoning_only, cut or dropped
  STUB_REJECT      reject every chat request with the 422 echo
"""
import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser()
parser.add_argument("--model")
parser.add_argument("--port", type=int, default=8080)
parser.add_argument("--host", default="127.0.0.1")
args, _ = parser.parse_known_args()

STARTED = time.time()
DELAY = float(os.environ.get("STUB_LOAD_DELAY", "0"))


def record(entry):
    path = os.environ.get("STUB_LOG")
    if path:
        with open(path, "a") as fh:
            fh.write(json.dumps(entry) + "\n")


def ready():
    return time.time() - STARTED >= DELAY


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, content_type="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            time.sleep(float(os.environ.get("STUB_HEALTH_DELAY", "0")))
            failed = bool(os.environ.get("STUB_FAIL_LOAD"))
            loaded = ready() and not failed
            self.reply(200, {"status": "healthy",
                             "loaded_model": args.model if loaded else None,
                             "model_ready": loaded,
                             "preload_failures": {"text_generation": {"error": "boom"}} if failed else {},
                             "preload_in_progress": not ready(),
                             "loaded_models": {}})
        elif self.path == "/v1/models":
            ids = ([args.model] if ready() else []) + ["/zzz/some-other-cached-model"]
            self.reply(200, {"object": "list", "data": [{"id": i} for i in ids]})
        else:
            self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        record({"request": body})
        if "model" not in body or os.environ.get("STUB_REJECT"):
            self.reply(422, {"detail": [{"msg": "Field required", "input": body}]})
        elif body["model"] != args.model:
            self.reply(400, {"detail": "model not available"})
        elif body.get("stream") and os.environ.get("STUB_STREAM_ERROR"):
            self.reply(200, 'data: {"error": "out of memory"}\n\ndata: [DONE]\n\n', "text/event-stream")
        elif body.get("stream"):
            def event(delta, finish=None):
                return f"data: {json.dumps({'choices': [{'delta': delta, 'finish_reason': finish}]})}\n\n"
            mode = os.environ.get("STUB_STREAM")
            # Real servers end with finish_reason, a usage chunk with no choices, then [DONE].
            end = 'data: {"choices": [], "usage": {}}\n\ndata: [DONE]\n\n'
            if mode == "reasoning_only":
                out = event({"reasoning": "still thinking"}) + event({}, "length") + end
            elif mode == "cut":
                out = event({"content": "OFFLINE"}) + event({}, "length") + end
            elif mode == "dropped":
                out = event({"content": "OFF"})
            else:
                out = event({"content": "OFFLINE OK"}) + event({}, "stop") + end
            self.reply(200, out, "text/event-stream")
        else:
            self.reply(200, {"choices": [{"message": {"content": "OFFLINE OK"}}]})


record({"launch": {"argv": os.sys.argv[1:], "model": args.model, "pid": os.getpid(),
                   "HF_HUB_OFFLINE": os.environ.get("HF_HUB_OFFLINE")}})
time.sleep(float(os.environ.get("STUB_LISTEN_DELAY", "0")))
ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
