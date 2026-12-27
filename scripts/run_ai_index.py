"""
Builds or refreshes the AI search index, then prints its size.

    python scripts/run_ai_index.py             # passages and embeddings
    python scripts/run_ai_index.py --no-embed  # passages only, no API calls
"""

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.database import AsyncSessionLocal, engine
from app.core.redis_client import redis_service
from app.services.ai.indexer import index_stats, run_index


async def main(embed: bool) -> None:
    await redis_service.connect()
    try:
        print(await run_index(embed=embed))
        async with AsyncSessionLocal() as db:
            print(await index_stats(db))
    finally:
        await redis_service.disconnect()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-embed", action="store_true")
    asyncio.run(main(embed=not parser.parse_args().no_embed))
