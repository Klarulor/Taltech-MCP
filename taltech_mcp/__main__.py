import argparse

import uvicorn

from .http_app import create_app
from .mcp_server import build_mcp
from .service import Settings, Student


def main():
    parser = argparse.ArgumentParser(description="Run the unofficial read-only TalTech prototype.")
    parser.add_argument("transport", choices=["http", "stdio"])
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args()
    settings = Settings.from_env()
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
