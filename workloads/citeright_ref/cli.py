"""CLI entrypoint for CiteRight reference service, migrations, and C1 seed."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

import uvicorn

from workloads.db.seed_c1 import build_c1_seed
from workloads.db.store import run_postgres_migrations, seed_postgres


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="citeright-ref")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "migrate", "seed"])
    args = parser.parse_args(argv)

    if args.command == "migrate":
        admin_url = os.getenv("DATABASE_ADMIN_URL") or os.getenv("DATABASE_URL")
        if not admin_url:
            print("[citeright] DATABASE_ADMIN_URL not set; skipping PG migration.")
            return 0
        asyncio.run(run_postgres_migrations(admin_url))
        print("[citeright] Migrations applied cleanly.")
        return 0

    if args.command == "seed":
        build_c1_seed()
        admin_url = os.getenv("DATABASE_ADMIN_URL") or os.getenv("DATABASE_URL")
        if admin_url and os.getenv("SAMESTACK_SEED_PG", "1") == "1":
            asyncio.run(seed_postgres(admin_url))
        print("[citeright] C1 seed completed cleanly.")
        return 0

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("workloads.citeright_ref.app:app", host="0.0.0.0", port=port, log_level="info")  # noqa: S104
    return 0


if __name__ == "__main__":
    sys.exit(main())
