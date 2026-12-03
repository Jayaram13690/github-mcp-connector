"""Encrypted client/session storage: Redis when configured, memory for development."""

from __future__ import annotations

from cryptography.fernet import Fernet
from key_value.aio.protocols.key_value import AsyncKeyValue
from key_value.aio.stores.memory import MemoryStore
from key_value.aio.stores.redis import RedisStore
from key_value.aio.wrappers.encryption.fernet import FernetEncryptionWrapper

from config import Settings


def build_client_storage(settings: Settings) -> AsyncKeyValue:
    backend: AsyncKeyValue
    if settings.redis_url is not None:
        backend = RedisStore(url=settings.redis_url.get_secret_value())
    else:
        backend = MemoryStore()
    return FernetEncryptionWrapper(
        key_value=backend,
        fernet=Fernet(settings.storage_fernet_key.get_secret_value().encode()),
    )


def build_machine_store(settings: Settings) -> AsyncKeyValue:
    """Registry store. Redis in production; a file store for development without Redis.

    The in-memory store is deliberately not offered: the admin CLI is a separate process
    and would never see the server's registrations.
    """
    backend: AsyncKeyValue
    if settings.redis_url is not None:
        backend = RedisStore(url=settings.redis_url.get_secret_value())
    elif settings.machine_store_dir:
        from key_value.aio.stores.filetree import FileTreeStore

        backend = FileTreeStore(data_directory=settings.machine_store_dir)
    else:
        raise RuntimeError("machine store needs REDIS_URL or MACHINE_STORE_DIR")
    return FernetEncryptionWrapper(
        key_value=backend,
        fernet=Fernet(settings.storage_fernet_key.get_secret_value().encode()),
    )
