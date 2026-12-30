import contextlib
import logging
import warnings
from collections import defaultdict
from collections.abc import Callable, Generator
from typing import Any

import transaction as zope_transaction
from pyramid.settings import asbool

from kinto.core.storage import exceptions
from kinto.core.utils import sqlalchemy


logger = logging.getLogger(__name__)


def _is_timestamp_collision(e: Exception) -> bool:
    # See CREATE UNIQUE INDEX IF NOT EXISTS idx_objects_parent_id_resource_name_last_modified
    # in schema.sql.
    if isinstance(e, exceptions.IntegrityError):
        e = e.original
    if not isinstance(e, sqlalchemy.exc.IntegrityError):
        return False

    diagnostic = getattr(e.orig, "diag", None)
    constraint_name = getattr(diagnostic, "constraint_name", None)
    return constraint_name == "idx_objects_parent_id_resource_name_last_modified"


def like_pattern(value: str) -> str:
    """Convert a value where only ``*`` is a wildcard into a ``LIKE`` pattern.

    LIKE's own special characters (``%``, ``_`` and the ``\\`` escape character)
    are escaped, so that eg. ``_`` in object IDs does not match any character.
    """
    for char in ("\\", "%", "_"):
        value = value.replace(char, "\\" + char)
    return value.replace("*", "%")


BLACKLISTED_SETTINGS = [
    "backend",
    "max_fetch_size",
    "max_size_bytes",
    "prefix",
    "hosts",
]


class PostgreSQLClient:
    """PostgreSQL client integrated with zope transactions
    in order to rollback or commit based on response status.
    """

    """Default driver to be used when not specified in DSN."""
    DEFAULT_DRIVER = "psycopg2"
    # Make sure to look at https://github.com/Kinto/kinto/issues/3648
    # when switching to psycopg3 (psycopg[binary]).

    def __init__(
        self,
        session_factory: Callable[[], Any],
        commit_manually: bool,
        invalidate: Callable[[Any], None],
    ):
        self.session_factory = session_factory
        self.commit_manually = commit_manually
        self.invalidate = invalidate

    @contextlib.contextmanager
    def connect(self, readonly: bool = False, force_commit: bool = False) -> Generator[Any]:
        """
        Pulls a connection from the pool when context is entered and
        returns it when context is exited.

        A COMMIT is performed on the current transaction if everything went
        well. Otherwise transaction is ROLLBACK, and everything cleaned up.
        """
        commit_manually = self.commit_manually and not readonly
        session = None
        try:
            # Pull connection from pool.
            session = self.session_factory()
            # Start context
            yield session
            if not readonly and not self.commit_manually:
                # Mark session as dirty.
                self.invalidate(session)
            # Success
            if commit_manually:
                session.commit()
            elif force_commit:
                # Commit like would do a successful request.
                zope_transaction.commit()

        except sqlalchemy.exc.IntegrityError as e:
            # ts collisions are logged in `_execute_and_fetch_with_retry()`
            if not _is_timestamp_collision(e):
                logger.error(e, exc_info=True)
            if session and commit_manually:  # pragma: no branch
                session.rollback()
            raise exceptions.IntegrityError(original=e) from e
        except sqlalchemy.exc.SQLAlchemyError as e:
            logger.error(e, exc_info=True)
            if session and commit_manually:
                session.rollback()
            raise exceptions.BackendError(original=e) from e
        finally:
            if session and self.commit_manually:
                # Give back to pool if commit done manually.
                session.close()


# Reuse existing client if same URL.
_CLIENTS = defaultdict(dict)


def create_from_config(
    config, prefix: str = "", with_transaction: bool = True
) -> PostgreSQLClient:
    """Create a PostgreSQLClient client using settings in the provided config."""
    if sqlalchemy is None:
        message = (
            "PostgreSQL SQLAlchemy dependency missing. "
            "Refer to installation section in documentation."
        )
        raise ImportWarning(message)

    from sqlalchemy.orm import scoped_session, sessionmaker
    from zope.sqlalchemy import invalidate, register

    settings = {**config.get_settings()}

    # Custom Kinto settings, unsupported by SQLAlchemy.
    blacklist = [prefix + setting for setting in BLACKLISTED_SETTINGS]
    filtered_settings = {k: v for k, v in settings.items() if k not in blacklist}
    transaction_per_request = with_transaction and asbool(
        filtered_settings.pop("transaction_per_request", False)
    )
    url = sqlalchemy.engine.make_url(filtered_settings[prefix + "url"])
    if url.drivername == "postgresql":
        # No explicit driver in URL (eg. ``postgresql+psycopg2://``), use default one.
        url = url.set(drivername=f"postgresql+{PostgreSQLClient.DEFAULT_DRIVER}")
    url = url.render_as_string(hide_password=False)
    existing_client = _CLIENTS[transaction_per_request].get(url)
    if existing_client:
        msg = f"Reuse existing PostgreSQL connection. Parameters {prefix}* will be ignored."
        warnings.warn(msg)
        return existing_client

    # Initialize SQLAlchemy engine from filtered_settings.
    poolclass_key = prefix + "poolclass"
    filtered_settings.setdefault(
        poolclass_key, ("kinto.core.storage.postgresql.pool.QueuePoolWithMaxBacklog")
    )
    filtered_settings[poolclass_key] = config.maybe_dotted(filtered_settings[poolclass_key])
    engine = sqlalchemy.engine_from_config(filtered_settings, prefix=prefix, url=url)

    # Initialize thread-safe session factory.
    session_factory = scoped_session(sessionmaker(bind=engine))
    if transaction_per_request:
        # Plug with Pyramid transaction manager
        register(session_factory)

    # Store one client per URI.
    commit_manually = not transaction_per_request
    client = PostgreSQLClient(session_factory, commit_manually, invalidate)
    _CLIENTS[transaction_per_request][url] = client
    return client
