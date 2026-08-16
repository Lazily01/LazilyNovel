import asyncio
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "analysis_engine")
from app.core.config import settings
settings.database_url = "postgresql+asyncpg://" + settings.database_url.split("://", 1)[1]


async def main():
    from src.services.org_alias_resolver import (
        build_org_alias_map, invalidate_org_alias_cache, _similar_variant,
    )
    tests = [
        ("风雷阁", "风雷北阁", False),
        ("万药斋", "万药吧", True),
        ("米特尔家族", "特米尔家族", True),
        ("八门", "八扇门", True),
    ]
    for a, b, exp in tests:
        got = _similar_variant(a, b)
        mark = "OK" if got == exp else "BAD"
        print(f"{a}~{b}: {got} (期望{exp}) [{mark}]")
    invalidate_org_alias_cache("34")
    om = await build_org_alias_map("34")
    print("最终映射:", om)


asyncio.run(main())
