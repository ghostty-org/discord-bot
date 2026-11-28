import inspect
import logging
import os
import sys
from typing import TYPE_CHECKING, override

import sentry_sdk
from loguru import logger
from sentry_sdk.integrations.asyncio import AsyncioIntegration
from sentry_sdk.integrations.loguru import LoguruIntegration

if TYPE_CHECKING:
    from pydantic import SecretStr


# Both discord.py and httpx use the standard logging module; redirect them to Loguru.
# This code snippet is taken straight from Loguru's README:
# https://github.com/Delgan/loguru/tree/0.7.3#entirely-compatible-with-standard-logging
class _InterceptHandler(logging.Handler):
    @override
    def emit(self, record: logging.LogRecord) -> None:
        # Get corresponding Loguru level if it exists.
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        # Find caller from where originated the logged message.
        frame, depth = inspect.currentframe(), 0
        while frame:
            filename = frame.f_code.co_filename
            is_logging = filename == logging.__file__
            is_frozen = "importlib" in filename and "_bootstrap" in filename
            if depth > 0 and not (is_logging or is_frozen):
                break
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(
            level, record.getMessage()
        )


def setup() -> None:
    logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)

    default_filter = {
        # httpx logs are quite noisy: it logs every single REST request under INFO.
        "httpx": "WARNING",
        "httpx2": "WARNING",
    }
    # Log level such as `info,httpx=INFO,discord=warning`.
    levels_str = (os.getenv("LOGURU_LEVEL") or os.getenv("LOG_LEVEL") or "").split(",")
    primary_level = next((lvl for lvl in levels_str if lvl and "=" not in lvl), "INFO")
    raw_filters = (lvl.split("=", 1) for lvl in levels_str if "=" in lvl)
    filters = {f: lvl.upper() for f, lvl in raw_filters}

    logger.remove()
    logger.add(sys.stderr, level=primary_level.upper(), filter=default_filter | filters)  # ty: ignore[no-matching-overload]
    if filters:
        filters_str = " ".join(f"{f}={lvl}" for f, lvl in filters.items())
        logger.info("using log filters {filters}", filters=filters_str)


# This function cannot be done alongside setup(), as the sentry_dsn is only known after
# the configuration is loaded, but loading the configuration requires loguru.
def setup_sentry(sentry_dsn: SecretStr | None) -> None:
    if sentry_dsn is not None:
        logger.info("initializing sentry")
        sentry_sdk.init(
            dsn=sentry_dsn.get_secret_value(),
            traces_sample_rate=1.0,
            profile_session_sample_rate=1.0,
            profile_lifecycle="trace",
            integrations=[
                AsyncioIntegration(),
                LoguruIntegration(
                    breadcrumb_level=logging.DEBUG,
                    level=logging.INFO,
                    event_level=logging.ERROR,
                ),
            ],
        )
