"""Process entry point: ``python -m ebilbot``."""

from __future__ import annotations

import logging
import os
import sys

from dotenv import load_dotenv

from ebilbot.bot import EbilBot
from ebilbot.config import Settings


def configure_logging() -> None:
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )


def main() -> None:
    load_dotenv()
    configure_logging()
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        logging.error("%s", exc)
        raise SystemExit(2) from exc
    if not settings.discord_token:
        logging.error("DISCORD_TOKEN is not set. Copy .env.example to .env and fill it in.")
        raise SystemExit(1)
    EbilBot(settings).run(settings.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
