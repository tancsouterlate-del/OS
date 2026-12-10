import asyncio
import logging

from tanos.bot import TanOSBot
from tanos.config import Settings


async def run():
    settings = Settings.from_env()
    async with TanOSBot(settings) as bot:
        await bot.start(settings.token)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except Exception:  # noqa: BLE001 -- redact credentials at the process boundary
        # Do not print exception values that may contain credentials or proposal content.
        logging.getLogger(__name__).error(
            "Startup failed; check configuration, migrations and database availability."
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
