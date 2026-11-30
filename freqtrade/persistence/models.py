"""
This module contains the class to persist trades into SQLite
"""

import functools
import logging
import threading
from contextvars import ContextVar
from typing import Any, Final

from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import NoSuchModuleError
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

from freqtrade.exceptions import OperationalException
from freqtrade.persistence.base import ModelBase
from freqtrade.persistence.custom_data import _CustomData
from freqtrade.persistence.key_value_store import _KeyValueStoreModel
from freqtrade.persistence.migrations import check_migrate
from freqtrade.persistence.pairlock import PairLock
from freqtrade.persistence.trade_model import Order, Trade
from freqtrade.persistence.wallet_history import WalletHistory


logger = logging.getLogger(__name__)


REQUEST_ID_CTX_KEY: Final[str] = "request_id"
_request_id_ctx_var: ContextVar[str | None] = ContextVar(REQUEST_ID_CTX_KEY, default=None)


def get_request_or_thread_id() -> str | None:
    """
    Helper method to get either async context (for fastapi requests), or thread id
    """
    request_id = _request_id_ctx_var.get()
    if request_id is None:
        # when not in request context - use thread id
        request_id = str(threading.current_thread().ident)

    return request_id


_SQL_DOCS_URL = "http://docs.sqlalchemy.org/en/latest/core/engines.html#database-urls"


def init_db(db_url: str) -> None:
    """
    Initializes this module with the given config,
    registers all known command handlers
    and starts polling for message updates
    :param db_url: Database to use
    :return: None
    """
    kwargs: dict[str, Any] = {}

    if db_url == "sqlite:///":
        raise OperationalException(
            f"Bad db-url {db_url}. For in-memory database, please use `sqlite://`."
        )
    if db_url == "sqlite://":
        kwargs.update(
            {
                "poolclass": StaticPool,
            }
        )
    # Take care of thread ownership
    if db_url.startswith("sqlite://"):
        kwargs.update(
            {
                "connect_args": {"check_same_thread": False},
            }
        )

    in_memory = ":memory:" in db_url or "mode=memory" in db_url
    if db_url.startswith("sqlite:///") and not in_memory:
        # (An in-memory database written as a file URL, e.g.
        # sqlite:///file:x?mode=memory&cache=shared&uri=true, gets SQLAlchemy's
        # SingletonThreadPool, which refuses these pool arguments.)
        # File-backed SQLite keeps SQLAlchemy's default QueuePool: 5
        # connections plus 10 overflow. The bot loop, the API server and the
        # RPC threads all draw from it, so a slow exchange cycle (retries
        # against a rate-limited endpoint, say) parks connections long enough
        # to exhaust it — at which point the API server dies with
        # "QueuePool limit of size 5 overflow 10 reached" while the bot keeps
        # trading, and the UI goes blank as though trades had vanished.
        # SQLite tolerates many readers and serialises writes itself, so a
        # wider pool costs nothing; the longer timeout prevents a transient
        # burst from being fatal.
        kwargs.update(
            {
                "pool_size": 20,
                "max_overflow": 40,
                "pool_timeout": 60,
                "pool_recycle": 3600,
            }
        )

    try:
        engine = create_engine(db_url, future=True, **kwargs)
    except NoSuchModuleError:
        raise OperationalException(
            f"Given value for db_url: '{db_url}' is no valid database URL! (See {_SQL_DOCS_URL})"
        )

    # https://docs.sqlalchemy.org/en/13/orm/contextual.html#thread-local-scope
    # Scoped sessions proxy requests to the appropriate thread-local session.
    # Since we also use fastAPI, we need to make it aware of the request id, too
    Trade.session = scoped_session(
        sessionmaker(bind=engine, autoflush=False), scopefunc=get_request_or_thread_id
    )
    Order.session = Trade.session
    PairLock.session = Trade.session
    _KeyValueStoreModel.session = Trade.session
    _CustomData.session = scoped_session(
        sessionmaker(bind=engine, autoflush=True), scopefunc=get_request_or_thread_id
    )
    WalletHistory.session = Trade.session

    previous_tables = inspect(engine).get_table_names()
    ModelBase.metadata.create_all(engine)
    check_migrate(engine, decl_base=ModelBase, previous_tables=previous_tables)


def custom_data_rpc_wrapper(func):
    """
    Wrapper for RPC methods when using custom_data
    Similar behavior to deps.get_rpc() - but limited to custom_data.
    """

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            _CustomData.session.rollback()
            return func(*args, **kwargs)
        finally:
            _CustomData.session.rollback()
            # Ensure the session is removed after use
            _CustomData.session.remove()

    return wrapper
