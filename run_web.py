"""Launch the bot together with a small health-check HTTP server.

Render's free tier spins a web service down after 15 minutes without
inbound traffic and only wakes it on an inbound request. A long-polling
Telegram bot makes outbound calls only, so without an endpoint the service
would sleep and stay down. This entrypoint exposes /healthz (so a free
uptime pinger can wake it) and runs main.main() alongside it.
"""
import asyncio
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from aiohttp import web

import main as bot_main


async def health(request):
    return web.Response(text="ok")


async def run_health_server():
    port = int(os.environ.get("PORT", "8080"))
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/healthz", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logging.getLogger(__name__).info("Health server listening on :%s", port)
    await asyncio.Event().wait()


async def amain():
    bot_task = asyncio.create_task(bot_main.main())
    health_task = asyncio.create_task(run_health_server())
    done, _ = await asyncio.wait(
        {bot_task, health_task}, return_when=asyncio.FIRST_COMPLETED
    )
    for t in done:
        exc = t.exception() if t.done() else None
        if exc:
            logging.getLogger(__name__).error("Task failed: %s", exc)
    for t in (bot_task, health_task):
        t.cancel()


if __name__ == "__main__":
    asyncio.run(amain())
