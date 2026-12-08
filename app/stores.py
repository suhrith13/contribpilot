from datetime import UTC, datetime
from functools import lru_cache

import redis
from pymongo import MongoClient
from pymongo.database import Database

from app.settings import get_settings


@lru_cache
def get_redis() -> redis.Redis:
    """Shared Redis client for rate limits, dedupe keys and locks."""
    return redis.Redis.from_url(get_settings().redis_url, decode_responses=True)


@lru_cache
def get_mongo() -> Database:
    """Shared MongoDB database for raw GitHub payloads."""
    settings = get_settings()
    client = MongoClient(settings.mongo_url, serverSelectionTimeoutMS=3000)
    return client[settings.mongo_db]


def save_raw(collection: str, document: dict) -> None:
    """Keep the original payload exactly as received, with a timestamp."""
    get_mongo()[collection].insert_one({**document, "received_at": datetime.now(UTC)})


def seen_before(key: str, ttl_seconds: int = 86400) -> bool:
    """Return True if this key was already seen; otherwise remember it."""
    is_new = get_redis().set(f"seen:{key}", "1", nx=True, ex=ttl_seconds)
    return not is_new


def acquire_lock(name: str, ttl_seconds: int = 600) -> bool:
    """Take a short lock so two workers never run the same contribution."""
    return bool(get_redis().set(f"lock:{name}", "1", nx=True, ex=ttl_seconds))


def release_lock(name: str) -> None:
    """Release a lock taken with acquire_lock."""
    get_redis().delete(f"lock:{name}")
