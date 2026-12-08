import hashlib
import hmac
import json
import os
import time
import urllib.request
from pathlib import Path

MAX_OUTPUT_CHARS = 5000
ATTEMPTS = 6
WAIT_SECONDS = 30


def read_output() -> str:
    """Last part of the test output, or a note if the tests never ran."""
    path = Path("output.txt")
    return (
        path.read_text(errors="replace")[-MAX_OUTPUT_CHARS:]
        if path.exists()
        else "Tests did not run (dependency install failed?)"
    )


def build_payload() -> bytes:
    """The result we send back to ContribPilot."""
    payload = {
        "contribution_id": int(os.environ["CONTRIBUTION_ID"]),
        "run_id": f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
        "passed": os.environ.get("EXIT_CODE") == "0",
        "output": read_output(),
    }
    return json.dumps(payload).encode()


def send(body: bytes) -> None:
    """POST the signed result, retrying while a sleeping free-tier server wakes up."""
    signature = "sha256=" + hmac.new(os.environ["SECRET"].encode(), body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(
        os.environ["CALLBACK_URL"],
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "X-Signature-256": signature},
    )
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                print(f"callback status {response.status}")
                return
        except Exception as error:
            print(f"attempt {attempt} failed: {error}")
            time.sleep(WAIT_SECONDS)
    raise SystemExit("could not deliver the test result")


if __name__ == "__main__":
    send(build_payload())
