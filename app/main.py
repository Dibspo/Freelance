"""Local initialization entry point."""

import asyncio
import logging

from app.config import Settings
from app.database.connection import initialize_database
from app.logging_config import configure_logging

logger = logging.getLogger(__name__)


async def initialize(settings: Settings) -> None:
    await initialize_database(settings.database_path)
    logger.info("Local database initialized")


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    asyncio.run(initialize(settings))


if __name__ == "__main__":
    main()
