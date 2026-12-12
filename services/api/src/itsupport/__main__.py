"""Serve the API with uvicorn: ``python -m itsupport`` (or ``itsupport-api``)."""

import logging
import os

import uvicorn

from .app import create_app
from .settings import load


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )
    # The Azure SDKs log every request and response header at INFO.
    logging.getLogger("azure").setLevel(logging.WARNING)
    app = create_app(load())
    uvicorn.run(
        app,
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "5080")),
        # The Container Apps ingress is the only peer; its forwarded
        # headers are read by the rate limiter itself (rightmost entry).
        proxy_headers=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
