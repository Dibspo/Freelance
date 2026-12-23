"""Local initialization entry point."""

import asyncio
import logging

from freelance_monitor.config import Settings
from freelance_monitor.database import initialize_database
from freelance_monitor.logging_config import configure_logging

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
