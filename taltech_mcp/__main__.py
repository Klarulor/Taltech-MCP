import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn

from .core import Unavailable
from .http_app import create_app
from .mcp_server import build_mcp
from .service import Settings, Student
from .snapshot import collect, write_snapshot


def main():
    parser = argparse.ArgumentParser(description="Run the unofficial read-only TalTech prototype.")
    parser.add_argument("transport", choices=["http", "stdio", "snapshot"])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--output", type=Path, default=Path("data/student.json"))
    parser.add_argument("--days", type=int, default=30)
    options = parser.parse_args()
    settings = Settings.from_env()
    if options.transport == "snapshot":
        if not 1 <= options.days <= 90:
            parser.error("--days must be between 1 and 90")
        try:
            start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
            data = asyncio.run(
                collect(Student(settings), start, start + timedelta(days=options.days))
            )
            write_snapshot(options.output, data)
        except Unavailable as exc:
            parser.exit(1, f"{exc}\n")
        print(f"Saved a local snapshot with {len(data.sources)} source(s).")
        return
    if options.transport == "stdio":
        build_mcp(Student(settings)).run(transport="stdio")
    else:
        try:
            app = create_app(settings)
        except ValueError as exc:
            parser.error(str(exc))
        uvicorn.run(app, host="127.0.0.1", port=options.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
