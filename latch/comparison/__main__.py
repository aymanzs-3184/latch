"""Start comparison without the main API/worker/database: python -m latch.comparison."""

import argparse

import uvicorn

from latch.jobs.observability import configure_logging

if __name__ == "__main__":
    configure_logging()
    parser = argparse.ArgumentParser(description="Run Latch's temporary comparison API.")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    uvicorn.run("latch.comparison.api:app", host="127.0.0.1", port=args.port)
