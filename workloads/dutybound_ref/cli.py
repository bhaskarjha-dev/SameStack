"""CLI entrypoint for Dutybound reference service and no-role tool sandbox."""

from __future__ import annotations

import argparse
import os
import sys

import uvicorn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dutybound-ref")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "tools", "migrate", "seed"])
    args = parser.parse_args(argv)

    if args.command == "migrate":
        print("[dutybound] Schema migrations shared with workloads.citeright_ref.cli migrate.")
        return 0
    if args.command == "seed":
        print("[dutybound] Seed shared with workloads.citeright_ref.cli seed.")
        return 0
    if args.command == "tools":
        port = int(os.getenv("PORT", "8002"))
        uvicorn.run("workloads.dutybound_ref.tool_sandbox:tool_app", host="0.0.0.0", port=port, log_level="info")  # noqa: S104
        return 0

    port = int(os.getenv("PORT", "8001"))
    uvicorn.run("workloads.dutybound_ref.app:app", host="0.0.0.0", port=port, log_level="info")  # noqa: S104
    return 0


if __name__ == "__main__":
    sys.exit(main())
