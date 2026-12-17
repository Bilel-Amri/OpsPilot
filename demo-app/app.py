
# OpsPilot demo application — incident generator for the S1 laboratory.
#
# IMPORTANT: This is a throwaway probe app deployed ONLY inside the Kind lab.
# It is NOT the real OpsPilot backend and it is not the project backend.

import os
import sys
import time
from typing import Any, Dict

SCENARIO = os.environ.get("SCENARIO", "healthy").strip().lower()
VALID_SCENARIOS = ("healthy", "crashloop", "oom")


def _log_startup() -> None:
    pod_name = os.environ.get("HOSTNAME", "unknown-host")
    print(
        f"demo-app: starting; scenario={SCENARIO}; pod={pod_name}",
        flush=True,
    )


if SCENARIO == "crashloop":
    _log_startup()
    time.sleep(3)
    print(
        "demo-app: simulating application error; exiting 1 (SC-01)",
        flush=True,
    )
    sys.exit(1)


if SCENARIO == "oom":
    _log_startup()

    print(
        "demo-app: allocating and touching memory pages (SC-04)",
        flush=True,
    )

    # Keep references to all allocated blocks so Python cannot release them.
    blocks: list[bytearray] = []

    # Ask the operating system for its actual memory page size.
    page_size = os.sysconf("SC_PAGE_SIZE")

    while True:
        # Allocate 8 MiB.
        block = bytearray(8 * 1024 * 1024)

        # Write one byte on every memory page.
        # This forces the operating system to back the pages with real memory.
        for offset in range(0, len(block), page_size):
            block[offset] = 1

        # Keep the allocation alive.
        blocks.append(block)

        # Small delay between allocations.
        time.sleep(0.05)


if SCENARIO != "healthy":
    print(
        f"demo-app: unknown SCENARIO={SCENARIO!r}; "
        f"expected one of {VALID_SCENARIOS}",
        file=sys.stderr,
        flush=True,
    )
    sys.exit(2)


# Healthy mode: minimal FastAPI service for lab self-tests.
from fastapi import FastAPI  # noqa: E402

app = FastAPI(title="OpsPilot demo app", version="s1")


@app.get("/healthz")
def healthz() -> Dict[str, Any]:
    return {"status": "ok", "scenario": SCENARIO}


@app.get("/info")
def info() -> Dict[str, Any]:
    return {
        "app": "opspilot-demo",
        "scenario": SCENARIO,
        "purpose": "incident generator for the S1 laboratory",
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
