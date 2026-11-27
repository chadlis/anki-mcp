"""Read-only end-to-end check of the hosted backend against your real AnkiWeb.

    read -rs ANKIWEB_HKEY && export ANKIWEB_HKEY   # paste the key; not echoed
    uv run python scripts/smoke_hosted.py

(Typing `ANKIWEB_HKEY=... uv run ...` instead would leave the key in your shell
history.)

Builds the server in `collection` mode (as on Horizon) and calls three read
tools in-process. Downloads the collection into a temporary cache; writes
nothing.
"""

from __future__ import annotations

import asyncio
import os
import tempfile

from anki_mcp.config import Settings
from anki_mcp.server import build_server


async def main(cache: str) -> None:
    settings = Settings(
        backend="collection",
        ankiweb_hkey=os.environ["ANKIWEB_HKEY"],
        ankiweb_endpoint=os.getenv("ANKIWEB_ENDPOINT", ""),
        collection_dir=cache,
    )
    mcp = build_server(settings)
    for name, args in [
        ("anki_check_connection", {}),
        ("anki_find_notes", {"query": 'deck:"1. swe" added:7'}),
        ("anki_model_usage", {}),
    ]:
        result = await mcp.call_tool(name, args)
        print(f"── {name}\n{result.structured_content['result'][:600]}\n")


if __name__ == "__main__":
    # The downloaded copy of the collection is deleted on exit.
    with tempfile.TemporaryDirectory(prefix="anki-mcp-smoke-") as cache:
        asyncio.run(main(cache))
