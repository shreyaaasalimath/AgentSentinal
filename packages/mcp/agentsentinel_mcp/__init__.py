"""stdio ⇄ AgentSentinel gateway MCP bridge.

Lets MCP clients that launch local stdio servers (IDEs, desktop assistants) use AgentSentinel-governed tools:

    {"command": "python", "args": ["-m", "agentsentinel_mcp"],
     "env": {"AS_GATEWAY_URL": "http://127.0.0.1:8080", "AS_TOKEN_URL": "http://127.0.0.1:8000/v1/agent-token",
             "AS_CLIENT_ID": "...", "AS_CLIENT_SECRET": "..."}}

The bridge holds only the agent's client credentials; every tools/call is evaluated by the gateway and control plane.
It adds no authority. Messages are newline-delimited JSON-RPC on stdin/stdout; logs go to stderr.
"""
from __future__ import annotations

import json
import os
import sys
import time

import httpx


class Bridge:
    def __init__(self) -> None:
        self.gw = os.environ.get("AS_GATEWAY_URL", "http://127.0.0.1:8080").rstrip("/")
        self.token_url = os.environ.get("AS_TOKEN_URL", "http://127.0.0.1:8000/v1/agent-token")
        self.cid = os.environ["AS_CLIENT_ID"]
        self.secret = os.environ["AS_CLIENT_SECRET"]
        self.http = httpx.Client(timeout=40)
        self.tok, self.exp = None, 0.0

    def token(self) -> str:
        if not self.tok or time.time() > self.exp - 60:
            r = self.http.post(self.token_url, json={"grant_type": "client_credentials", "client_id": self.cid,
                                                     "client_secret": self.secret})
            r.raise_for_status()
            self.tok, self.exp = r.json()["access_token"], time.time() + r.json()["expires_in"]
        return self.tok

    def handle(self, line: str) -> str | None:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        try:
            r = self.http.post(f"{self.gw}/mcp", json=msg, headers={"authorization": f"Bearer {self.token()}"})
        except httpx.HTTPError as e:
            if "id" not in msg:
                return None
            return json.dumps({"jsonrpc": "2.0", "id": msg.get("id"),
                               "error": {"code": -32603, "message": f"gateway unavailable: {type(e).__name__}"}})
        if r.status_code == 202 or "id" not in msg:
            return None
        return r.text.strip()


def main() -> None:
    b = Bridge()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        out = b.handle(line)
        if out:
            sys.stdout.write(out + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
