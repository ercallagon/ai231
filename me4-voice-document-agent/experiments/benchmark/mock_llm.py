"""MOCK provider for protocol checks only (no model): an OpenAI-compatible /chat/completions on loopback that answers
the grounded_answer schema by quoting the first words of the first evidence passage. Cost is reported as 0.

usage: mock_llm.py PORT
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def reply(body):
    parts = body["messages"][1]["content"]
    data = json.loads(parts[0]["text"]) if isinstance(parts, list) else {"evidence": []}
    evidence = [row for row in data.get("evidence") or [] if row.get("text", "").split()]
    if not evidence:
        return {"abstain": True, "invalid_premise": False, "quotes": [], "images": [], "calculation": "", "answer": ""}
    words = evidence[0]["text"].split()[:6]
    quote = " ".join(words)
    return {"abstain": False, "invalid_premise": False, "quotes": [{"id": evidence[0]["id"], "quote": quote}],
            "images": [], "calculation": "", "answer": quote}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        out = json.dumps({"id": "mock", "model": body.get("model"), "provider": "mock",
                          "choices": [{"index": 0, "finish_reason": "stop",
                                       "message": {"role": "assistant", "content": json.dumps(reply(body))}}],
                          "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
                                    "cost": 0.0}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
