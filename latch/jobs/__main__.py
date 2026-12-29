"""`python -m latch.jobs` — run the worker until SIGTERM/SIGINT."""

import asyncio
import contextlib
import signal

from latch.config import get_settings

from .observability import setup
from .runner import run_worker
from .wiring import build_deps


async def _main() -> None:
    s = get_settings()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):  # Windows has no add_signal_handler
            loop.add_signal_handler(sig, stop.set)
    await run_worker(s, build_deps(s), stop=stop)


def main() -> None:
    setup(get_settings())  # JSON logs + Sentry
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_main())


if __name__ == "__main__":
    main()
