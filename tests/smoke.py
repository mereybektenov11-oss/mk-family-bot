"""One full test order against a running service: python -m tests.smoke https://host"""

import json
import sys
import time
import urllib.request
import uuid
from typing import Any

STEPS = ("донер из курицы", "1", "нет, спасибо", "самовывоз, как можно скорее", "оплата картой", "да")


def call(url: str, body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.load(response)


def main(base: str) -> int:
    for _ in range(40):  # a sleeping free service needs about a minute
        try:
            print("health:", call(base + "/health"))
            break
        except OSError:
            time.sleep(3)
    else:
        print("FAIL: /health does not answer")
        return 1
    session = str(uuid.uuid4())
    for text in STEPS:
        body = {"session_id": session, "message_id": str(uuid.uuid4()), "text": text, "test": True}
        started = time.monotonic()
        reply = call(base + "/api/chat", body)["reply"]
        print(f"\n> {text}\n{reply['text']}\n[{reply['kind']}, {time.monotonic() - started:.1f} s]")
    if reply["kind"] != "confirmed" or not reply.get("order_number"):
        print("FAIL: the order was not confirmed")
        return 1
    print("\nOK: test order", reply["order_number"])
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main(sys.argv[1].rstrip("/")))
