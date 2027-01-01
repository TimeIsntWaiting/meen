"""Initialize the token TTL index before accepting bot requests."""
import asyncio
import logging

from dns.exception import DNSException
from pymongo.errors import AutoReconnect, ConfigurationError


async def ensure_token_index(collection):
    for delay in (2, 5, 10, None):
        try:
            await collection.create_index("expires_at", expireAfterSeconds=0)
            return
        except (ConfigurationError, AutoReconnect) as exc:
            if isinstance(exc, ConfigurationError) and not isinstance(exc.__cause__, DNSException):
                raise
            if delay is None:
                raise RuntimeError(
                    "MongoDB unavailable. Check MONGO_DB, cluster status and DNS on the bot host."
                ) from exc
            logging.warning("MongoDB startup connection failed. Retrying in %s seconds.", delay)
            await asyncio.sleep(delay)
