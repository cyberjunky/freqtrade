"""
BloFin exchange adapter.

BloFin offers perpetual swaps (futures mode) and spot. Spot needs a ccxt build
with BloFin spot support (has['spot'] True, cyberjunky/ccxt blofin-spot). This
module specialises the generic :class:`Exchange` for its quirks:

* No native ``fetchOrder`` — emulated via open + closed order lookups.
* No ``fetchLeverageTiers`` — tiers are derived from each market's metadata.
* ``set_leverage`` and order placement require an explicit ``marginMode`` param.
* ``fetch_balance`` must address the ``futures`` account explicitly.
* Position mode is forced to net (one-way) so a pair carries a single position
  whose direction can flip — this matches Freqtrade's trade model.
"""

import asyncio
import logging
from datetime import datetime

import ccxt

from freqtrade.constants import BuySell
from freqtrade.enums import CandleType, MarginMode, TradingMode
from freqtrade.exceptions import (
    DDosProtection,
    ExchangeError,
    InvalidOrderException,
    OperationalException,
    RetryableOrderError,
    TemporaryError,
)
from freqtrade.exchange import Exchange
from freqtrade.exchange.common import API_FETCH_ORDER_RETRY_COUNT, retrier, retrier_async
from freqtrade.exchange.exchange_utils_timeframe import timeframe_to_msecs
from freqtrade.util.datetime_helpers import dt_from_ts, dt_now, dt_ts
from freqtrade.exchange.exchange_types import (
    CcxtBalances,
    CcxtOrder,
    FtHas,
    LeverageTier,
    OHLCVResponse,
)
from freqtrade.misc import chunks, deep_merge_dicts


logger = logging.getLogger(__name__)


# Substrings that identify the "position mode already configured" error returned
# by BloFin when set_position_mode is called against the current mode. Used to
# distinguish a benign no-op from a real exchange error during init.
_POSITION_MODE_ALREADY_SET_HINTS = (
    "already",
    "position mode",
    "position_mode",
)


def _patch_ccxt_blofin_has() -> None:
    """
    Advertise ``fetchOrder=True`` on every ccxt BloFin instance.

    Freqtrade's :func:`check_exchange.check_exchange` runs
    :func:`validate_exchange` against a raw ccxt instance *before* any
    subclass is instantiated. BloFin's ccxt has ``fetchOrder=None`` (and only
    exposes the plural ``fetchOpenOrders``/``fetchClosedOrders``), so without
    this patch validation rejects the exchange outright with
    ``"missing: fetchOrder"`` — our :meth:`Blofin.additional_exchange_init`
    patch only runs *after* validation, far too late.

    We override ``describe`` (where ccxt assembles ``has``) on all three ccxt
    submodules; the patch is idempotent so re-imports stay no-ops.
    """
    import ccxt as _ccxt_sync

    try:
        import ccxt.async_support as _ccxt_async
    except ImportError:
        _ccxt_async = None  # type: ignore[assignment]
    try:
        import ccxt.pro as _ccxt_pro
    except ImportError:
        _ccxt_pro = None  # type: ignore[assignment]

    def _make_patched(orig):
        def _patched(self):
            desc = orig(self)
            desc.setdefault("has", {})["fetchOrder"] = True
            return desc

        _patched._ft_patched = True  # type: ignore[attr-defined]
        return _patched

    for mod in (_ccxt_sync, _ccxt_async, _ccxt_pro):
        if mod is None:
            continue
        cls = getattr(mod, "blofin", None)
        if cls is None:
            continue
        if getattr(cls.describe, "_ft_patched", False):
            continue
        cls.describe = _make_patched(cls.describe)


_patch_ccxt_blofin_has()


def _suspicious_pages(sinces: list[int], pages: dict) -> list[int]:
    """History pages to fetch again: failed ones, and empty ones between pages with data
    (empty is normal before a pair's listing and at the very end, not in the middle)."""
    with_data = [s for s in sinces if isinstance(pages.get(s), list) and pages[s]]
    first, last = (with_data[0], with_data[-1]) if with_data else (0, 0)
    return [
        s
        for s in sinces
        if isinstance(pages[s], BaseException) or (not pages[s] and first < s < last)
    ]


def _check_history_pages(
    label: str, sinces: list[int], pages: dict, one_call: int, end_ms: int, retries: int
) -> None:
    """Raise for pages that still failed, log an error for pages that stayed empty."""

    def span(s: int) -> str:
        to = dt_from_ts(min(s + one_call, end_ms))
        return f"{dt_from_ts(s):%Y-%m-%d %H:%M} - {to:%Y-%m-%d %H:%M}"

    bad = _suspicious_pages(sinces, pages)
    failed = [s for s in bad if isinstance(pages[s], BaseException)]
    empty = [s for s in bad if s not in failed]
    if empty:
        logger.error(
            "%s: BloFin returned no candles for %s, between periods that have data. "
            "The file will have a gap there.",
            label,
            ", ".join(span(s) for s in empty),
        )
    if failed:
        first = pages[failed[0]]
        msg = (
            f"Could not download {label} candles for {', '.join(span(s) for s in failed)} "
            f"after {retries} extra attempts: {first!r}. Nothing was left out silently - "
            "run the download again."
        )
        logger.error(msg)
        raise TemporaryError(msg) from (first if isinstance(first, Exception) else None)


class Blofin(Exchange):
    """BloFin exchange class.

    Contains adjustments needed for Freqtrade to work with BloFin swap and spot
    trading (no margin). Spot and swap share instrument ids (BTC-USDT); the ccxt
    ``defaultType`` option picks which one an id resolves to.

    Cross-margin is offered by the exchange but intentionally not declared as
    supported here — our liquidation-price calculation only covers isolated
    margin (see :meth:`dry_run_liquidation_price`).
    """

    _ft_has: FtHas = {
        "stoploss_on_exchange": False,
        "order_time_in_force": ["GTC", "FOK", "IOC"],
        # BloFin's REST candles endpoint accepts up to 1440 per request (default 500);
        # ccxt's hardcoded "max 100" comment is wrong — it forwards whatever we ask.
        # See: https://docs.blofin.com (Public Data → Get Candlesticks).
        "ohlcv_candle_limit": 1440,
        "trades_has_history": True,
        # WS disabled: empirically, candle reuse never succeeds for blofin in a
        # long-running multi-pair bot (confirmed over a 10h live run — every pair
        # falls back to REST on every 5m boundary). ccxt's ohlcv cache accumulates
        # in isolation, but in freqtrade's context the watch tasks cycle
        # (cleanup_expired/_unwatch + reset_connections -> ohlcvs.clear()) and wipe
        # the per-pair history before it reaches the >=2 candles the reuse check
        # needs. Net result with WS on: zero reuse, just connection overhead + log
        # spam. REST fallback already serves correct data, so run REST-only.
        "ws_enabled": {"ohlcv": False, "orderbook": False},
        # set_leverage is called with a whole number - size and record trades accordingly.
        "floor_leverage": True,
    }

    _ft_has_futures: FtHas = {
        "tickers_have_quoteVolume": True,
        "stoploss_on_exchange": False,
        "funding_fee_candle_limit": 100,
    }

    _supported_trading_mode_margin_pairs: list[tuple[TradingMode, MarginMode]] = [
        # Futures stays first: it is the default when a config sets no trading_mode.
        (TradingMode.FUTURES, MarginMode.ISOLATED),
        (TradingMode.SPOT, MarginMode.NONE),
    ]

    # Conservative default maintenance margin rate when BloFin's market metadata
    # does not expose one. BloFin's published tier-1 rate is 0.5% for majors and
    # up to ~2% for thin alts; 2% errs on the side of an earlier (safer)
    # calculated liquidation price.
    _DEFAULT_MAINT_MARGIN_RATE: float = 0.02

    @property
    def _ccxt_config(self) -> dict:
        # BloFin's public endpoints sit behind Cloudflare, which serves a 403
        # JS-challenge to non-browser clients. ccxt's default UA
        # ('python-requests/...') is a classic bot trigger; a real browser UA
        # sharply cuts the challenge rate on the OHLCV endpoint. Applied to both
        # the sync and async ccxt clients (freqtrade merges _ccxt_config into each).
        config: dict = {
            "userAgent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
        }
        # Be explicit about swap mode — ccxt's BloFin currently defaults to swap,
        # but pinning it survives future ccxt default changes.
        if self.trading_mode == TradingMode.FUTURES:
            config["options"] = {"defaultType": "swap"}
        elif self.trading_mode == TradingMode.SPOT:
            # Spot ids equal swap ids (BTC-USDT): resolve them, the balance account
            # and fetch_tickers to spot.
            config["options"] = {"defaultType": "spot"}
        return deep_merge_dicts(config, super()._ccxt_config)

    @retrier
    def additional_exchange_init(self) -> None:
        """
        Post-init hook: patch the ccxt ``has`` dict and set position mode to net.

        BloFin's ccxt adapter advertises ``fetchOrder = None`` because the REST
        endpoint does not support fetch-by-id directly. Our :meth:`fetch_order`
        override emulates it, so we flip the ``has`` flag to ``True`` to keep
        Freqtrade's order-handling machinery from routing into the broken path.

        TODO: revisit the ``has["fetchOrder"]`` patch once ccxt gains native
        BloFin fetchOrder support; the emulation can be removed at that point.
        """
        self._api.has["fetchOrder"] = True
        if self._api_async:
            self._api_async.has["fetchOrder"] = True

        # BloFin's REST API exposes historical mark- and index-price candles
        # (/market/mark-price-candles, /market/index-candles), but ccxt declares
        # fetchMarkOHLCV/fetchIndexOHLCV False. We implement them in
        # _async_get_candle_history, so advertise support here to satisfy
        # freqtrade's candle-type checks (needed for futures backtesting).
        for _client in (self._api, self._api_async):
            if _client:
                _client.has["fetchMarkOHLCV"] = True
                _client.has["fetchIndexOHLCV"] = True

        if self._config.get("dry_run") or self.trading_mode != TradingMode.FUTURES:
            return

        try:
            res = self._api.set_position_mode(hedged=False)
            self._log_exchange_response("set_position_mode", res)
        except (ccxt.DDoSProtection, ccxt.RateLimitExceeded) as e:
            raise DDosProtection(e) from e
        except ccxt.ExchangeError as e:
            # Only swallow the "already configured" response — anything else
            # (auth, schema, rate-limit-as-ExchangeError) must surface.
            msg = str(e).lower()
            if any(hint in msg for hint in _POSITION_MODE_ALREADY_SET_HINTS):
                logger.info("BloFin position mode already set to net: %s", e)
            else:
                raise TemporaryError(
                    f"Could not set position mode due to {e.__class__.__name__}. Message: {e}"
                ) from e
        except ccxt.OperationFailed as e:
            raise TemporaryError(
                f"Could not set position mode due to {e.__class__.__name__}. Message: {e}"
            ) from e
        except ccxt.BaseError as e:
            raise OperationalException(e) from e

    def _get_params(
        self,
        side: BuySell,
        ordertype: str,
        leverage: float,
        reduceOnly: bool,
        time_in_force: str = "GTC",
    ) -> dict:
        """Extend base params with BloFin-required futures fields."""
        params = super()._get_params(
            side=side,
            ordertype=ordertype,
            leverage=leverage,
            reduceOnly=reduceOnly,
            time_in_force=time_in_force,
        )
        if self.trading_mode == TradingMode.FUTURES and self.margin_mode:
            params["marginMode"] = self.margin_mode.value  # "isolated"
            params["positionSide"] = "net"  # one-way mode — no split long/short
        return params

    def _lev_prep(self, pair: str, leverage: float, side: BuySell, accept_fail: bool = False):
        """
        Set margin mode then leverage before order creation.

        BloFin's ``set_leverage`` requires the ``marginMode`` param; the base
        class doesn't pass it, so we re-implement here.

        Not wrapped in ``@retrier`` itself: both steps retry on their own. Retrying the pair
        of them again multiplied the attempts (up to 25 calls for one failing order).
        """
        if self.trading_mode == TradingMode.SPOT or self.margin_mode is None:
            return
        if self._config.get("dry_run"):
            return

        # Margin mode is account-wide on BloFin; pair/symbol is accepted but ignored.
        self.set_margin_mode(pair, self.margin_mode, accept_fail)

        if not self.exchange_has("setLeverage"):
            return
        self._set_blofin_leverage(pair, leverage, accept_fail)

    @retrier
    def _set_blofin_leverage(self, pair: str, leverage: float, accept_fail: bool = False):
        try:
            res = self._api.set_leverage(
                leverage=int(leverage),
                symbol=pair,
                params={"marginMode": self.margin_mode.value},
            )
            self._log_exchange_response("set_leverage", res)
        except (ccxt.DDoSProtection, ccxt.RateLimitExceeded) as e:
            raise DDosProtection(e) from e
        except (ccxt.BadRequest, ccxt.OperationRejected, ccxt.InsufficientFunds) as e:
            if not accept_fail:
                raise TemporaryError(
                    f"Could not set leverage due to {e.__class__.__name__}. Message: {e}"
                ) from e
        except (ccxt.OperationFailed, ccxt.ExchangeError) as e:
            raise TemporaryError(
                f"Could not set leverage due to {e.__class__.__name__}. Message: {e}"
            ) from e
        except ccxt.BaseError as e:
            raise OperationalException(e) from e

    def _order_contracts_to_amount(self, order: CcxtOrder) -> CcxtOrder:
        """Convert contract amounts and restore the notional order cost.

        ccxt's BloFin ``parse_order`` sets ``cost`` to ``average * amount / leverage``,
        i.e. the margin, not the notional. Freqtrade derives the fee *rate* as
        ``fee_cost / cost`` for quote-currency fees, so on a leveraged trade the
        recorded fee rate is inflated by the leverage factor (0.06% taker shows up
        as 0.18% at 3x) and every closed trade is reported ~2x(leverage-1)x fee
        worse than the exchange charged. Recompute ``cost`` as ``filled * average``
        (``filled`` is already in base units after the contract conversion).
        """
        order = super()._order_contracts_to_amount(order)
        if self.trading_mode == TradingMode.FUTURES:
            filled = order.get("filled")
            price = order.get("average") or order.get("price")
            if filled and price:
                order["cost"] = float(filled) * float(price)
        return order

    def _search_order_in_list(
        self, orders: list[CcxtOrder], order_id: str, label: str
    ) -> CcxtOrder | None:
        """Return order from ``orders`` matching ``order_id`` (with amount conversion)."""
        for order in orders:
            if str(order["id"]) == str(order_id):
                self._log_exchange_response(label, order)
                return self._order_contracts_to_amount(order)
        return None

    @retrier(retries=API_FETCH_ORDER_RETRY_COUNT)
    def fetch_order(self, order_id: str, pair: str, params: dict | None = None) -> CcxtOrder:
        """
        Fetch a single order by ID.

        BloFin's ccxt has no working ``fetchOrder``; we emulate it by searching
        ``fetchOpenOrders`` first (most lookups are for live orders), falling
        back to ``fetchClosedOrders``. The ``orderId`` filter is passed to both
        queries so an order can't fall outside the result window under heavy
        activity.
        """
        if self._config["dry_run"]:
            return self.fetch_dry_run_order(order_id)

        if self.trading_mode == TradingMode.SPOT:
            # Spot has a working order-detail endpoint (spot/trade/order-detail).
            return super().fetch_order(order_id, pair, params)

        filter_params = {"orderId": order_id}

        try:
            open_orders = self._api.fetch_open_orders(pair, params=filter_params)
            if found := self._search_order_in_list(open_orders, order_id, "fetch_order_open"):
                return found
        except ccxt.InvalidOrder as e:
            raise InvalidOrderException(
                f"Invalid order lookup (pair: {pair} id: {order_id}). Message: {e}"
            ) from e
        except (ccxt.DDoSProtection, ccxt.RateLimitExceeded) as e:
            raise DDosProtection(e) from e
        except (ccxt.OperationFailed, ccxt.ExchangeError) as e:
            raise TemporaryError(
                f"Could not fetch open orders due to {e.__class__.__name__}. Message: {e}"
            ) from e
        except ccxt.BaseError as e:
            raise OperationalException(e) from e

        try:
            # Pass orderId on the closed query too — without it the order can
            # scroll past the limit=100 window during busy periods.
            closed_orders = self._api.fetch_closed_orders(pair, limit=100, params=filter_params)
            if found := self._search_order_in_list(closed_orders, order_id, "fetch_order_closed"):
                return found
        except (ccxt.DDoSProtection, ccxt.RateLimitExceeded) as e:
            raise DDosProtection(e) from e
        except (ccxt.OperationFailed, ccxt.ExchangeError) as e:
            raise TemporaryError(
                f"Could not fetch closed orders due to {e.__class__.__name__}. Message: {e}"
            ) from e
        except ccxt.BaseError as e:
            raise OperationalException(e) from e

        raise RetryableOrderError(f"Order {order_id} not found on BloFin for pair {pair}.")

    def _extract_maint_margin_rate(self, market: dict) -> float:
        """
        Extract the maintenance margin rate from a market's metadata.

        BloFin's instruments endpoint exposes ``maintMarginRate`` (and synonyms)
        in ``market['info']``. We probe a few known keys defensively because
        ccxt has renamed the field across versions. Falls back to
        :attr:`_DEFAULT_MAINT_MARGIN_RATE` when nothing usable is found.
        """
        info = market.get("info") or {}
        for key in ("maintMarginRate", "maintenanceMarginRate", "mmr"):
            raw = info.get(key)
            if raw is None:
                continue
            try:
                rate = float(raw)
            except (TypeError, ValueError):
                continue
            if rate > 0:
                return rate
        return self._DEFAULT_MAINT_MARGIN_RATE

    def load_leverage_tiers(self) -> dict[str, list[dict]]:
        """
        Build leverage tiers from market data.

        BloFin does not support ``fetchLeverageTiers`` or
        ``fetchMarketLeverageTiers``. Each market's max leverage is exposed in
        ``market['limits']['leverage']['max']`` and the maintenance margin rate
        is read from ``market['info']`` when present.

        ``maintAmt`` is unavailable on BloFin (no tiered notional schedule), so
        we set it to ``None``; downstream
        :meth:`Exchange.get_maintenance_ratio_and_amt` handles this correctly.

        Markets without a declared max leverage fall back to ``1.0`` and are
        warned about in the logs — silently assuming high leverage can cause
        oversized positions on edge-case symbols.
        """
        if self.trading_mode != TradingMode.FUTURES:
            return {}

        stake = self._config.get("stake_currency", "USDT")
        tiers: dict[str, list[LeverageTier]] = {}
        missing_lev: list[str] = []

        for symbol, market in self.markets.items():
            if not self.market_is_future(market):
                continue
            if market.get("quote") != stake:
                continue

            limits_lev = (market.get("limits") or {}).get("leverage") or {}
            raw_max = limits_lev.get("max")
            if raw_max is None:
                missing_lev.append(symbol)
                max_lev = 1.0
            else:
                max_lev = float(raw_max)

            mm_rate = self._extract_maint_margin_rate(market)

            tiers[symbol] = [
                {
                    "minNotional": 0.0,
                    "maxNotional": None,  # BloFin's schedule is flat — no upper cap
                    "maintenanceMarginRate": mm_rate,
                    "maxLeverage": max_lev,
                    "maintAmt": None,
                }
            ]

        if missing_lev:
            shown = ", ".join(missing_lev[:10])
            ellipsis = "…" if len(missing_lev) > 10 else ""
            logger.warning(
                "BloFin: %d markets without leverage info — defaulted to 1x: %s%s",
                len(missing_lev),
                shown,
                ellipsis,
            )
        logger.info("BloFin: Built leverage tiers for %d swap markets.", len(tiers))
        return tiers

    @retrier
    def get_balances(self, params: dict | None = None) -> CcxtBalances:
        """
        Fetch the futures TRADING-ACCOUNT balance (equity / available margin).

        BloFin exposes two balance views for the futures side, and ccxt routes
        them by ``accountType``:
          * ``accountType='futures'`` → ``/asset/balances`` → wallet holdings
            (total=balance, free=available). Open-position margin is NOT reflected
            there, so free≈total — misleading for position sizing.
          * ``accountType='swap'``    → ``/account/balance`` → trading account
            (total=equity incl. unrealized PnL, free=availableEquity = real free
            margin, used=margin locked in positions).
        We default to ``swap`` so freqtrade sizes against true available margin.
        Caller-supplied params win (e.g. ``{'accountType': 'funding'}``).
        """
        default_account = "spot" if self.trading_mode == TradingMode.SPOT else "swap"
        merged_params = {"accountType": default_account, **(params or {})}
        try:
            balances = self._api.fetch_balance(merged_params)
            balances.pop("info", None)
            balances.pop("free", None)
            balances.pop("total", None)
            balances.pop("used", None)
            self._log_exchange_response("fetch_balance", balances, add_info=merged_params)
            return balances
        except (ccxt.DDoSProtection, ccxt.RateLimitExceeded) as e:
            raise DDosProtection(e) from e
        except (ccxt.OperationFailed, ccxt.ExchangeError) as e:
            raise TemporaryError(
                f"Could not get balance due to {e.__class__.__name__}. Message: {e}"
            ) from e
        except ccxt.BaseError as e:
            raise OperationalException(e) from e

    def get_tickers(
        self,
        symbols: list[str] | None = None,
        *,
        cached: bool = False,
        market_type: TradingMode | None = None,
    ):
        """
        Wrap the base implementation to populate ``quoteVolume`` on every ticker.

        BloFin reports ``baseVolume`` in *contracts* (not base currency) and leaves
        ``quoteVolume = None``. Freqtrade's VolumePairList sorts by quoteVolume —
        without this fixup every pair is rejected. The correct USDT volume for a
        linear swap is ``baseVolume × contractSize × last``.
        """
        tickers = super().get_tickers(symbols=symbols, cached=cached, market_type=market_type)
        for symbol, ticker in tickers.items():
            if ticker.get("quoteVolume") is not None:
                continue
            base_vol = ticker.get("baseVolume")
            last = ticker.get("last") or ticker.get("close")
            if base_vol is None or last is None:
                continue
            market = self.markets.get(symbol) or {}
            # Linear-only: the formula assumes USDT/USDC-settled perpetuals.
            # Inverse contracts use a reciprocal calc we don't need (freqtrade
            # rejects inverse upstream).
            if market.get("inverse"):
                continue
            try:
                contract_size = float(market.get("contractSize") or 1.0)
                ticker["quoteVolume"] = float(base_vol) * contract_size * float(last)
            except (TypeError, ValueError):
                continue
        return tickers

    # Markers identifying BloFin's Cloudflare interstitials — both the 403
    # JS-challenge page and the 429 "error 1015 / you are being rate limited"
    # temporary-IP-ban page. Both arrive as a full HTML document instead of JSON;
    # we collapse them to a single log line and treat them as retryable
    # DDosProtection (so the backoff kicks in) instead of dumping the whole page.
    _CLOUDFLARE_MARKERS = (
        "_cf_chl",
        "cf-chl",
        "challenge-platform",
        "cloudflare",
        "enable javascript and cookies",
        "restricted countries",
        "403 forbidden",
        "429 too many requests",
        "too many requests",
        "you are being rate limited",
        "error 1015",
        "1015",
    )

    def _is_cloudflare_block(self, text: str) -> bool:
        low = text.lower()
        return any(marker in low for marker in self._CLOUDFLARE_MARKERS)

    async def _api_reload_markets(self, reload: bool = False) -> None:
        """
        Mirror the base markets reload, but collapse BloFin's Cloudflare 429/1015
        rate-limit (and 403) HTML pages into a short, retryable DDosProtection.

        The base wraps ccxt's ExchangeNotAvailable as a plain TemporaryError,
        which the retrier retries WITHOUT backoff and logs verbatim — so a 429
        ban dumps the whole Cloudflare page and hammers again immediately.
        Routing it through DDosProtection makes the retrier apply its exponential
        backoff and keeps the log to one line.
        """
        try:
            await self._api_async.load_markets(reload=reload, params={})
        except (ccxt.DDoSProtection, ccxt.RateLimitExceeded) as e:
            raise DDosProtection(e) from e
        except (ccxt.OperationFailed, ccxt.ExchangeError) as e:
            if self._is_cloudflare_block(str(e)):
                raise DDosProtection(
                    "BloFin reload_markets blocked by Cloudflare "
                    "(429 rate-limit / 403 challenge) — retrying with backoff."
                ) from None
            raise TemporaryError(
                f"Error in reload_markets due to {e.__class__.__name__}. Message: {e}"
            ) from e
        except ccxt.BaseError as e:
            if self._is_cloudflare_block(str(e)):
                raise DDosProtection(
                    "BloFin reload_markets blocked by Cloudflare "
                    "(429 rate-limit / 403 challenge) — retrying with backoff."
                ) from None
            raise TemporaryError(e) from e

    # How often a failed or suspiciously empty history page is fetched again, one at a time,
    # after the concurrent batch.
    _HISTORY_PAGE_RETRIES = 3

    async def _async_get_historic_ohlcv(
        self,
        pair: str,
        timeframe: str,
        since_ms: int,
        candle_type: CandleType,
        raise_: bool = False,
        until_ms: int | None = None,
    ) -> OHLCVResponse:
        """
        Download historic candles without silent gaps.

        The base class fetches all pages at once and, when a page still fails after its retries,
        only logs a warning and leaves that page out: the file then has a hole of exactly one page
        (15 days of 15m candles) and the download still reports success. BloFin may also answer a
        page with success but no candles. Here every page that failed, and every empty page
        between pages with data, is fetched again one at a time. A page that keeps failing stops
        the download (also with raise_=False) with the dates it misses: a file with a hole is
        worse than no update. One that stays empty is logged as an error.
        """
        one_call = timeframe_to_msecs(timeframe) * self.ohlcv_candle_limit(
            timeframe, candle_type, since_ms
        )
        end_ms = until_ms or dt_ts()
        sinces = list(range(since_ms, end_ms, one_call))
        pages: dict[int, list | BaseException] = {}
        for batch in chunks(sinces, 100):
            results = await asyncio.gather(
                *(self._async_get_candle_history(pair, timeframe, candle_type, s) for s in batch),
                return_exceptions=True,
            )
            for s, res in zip(batch, results, strict=True):
                pages[s] = res if isinstance(res, BaseException) else res[3]

        label = f"{pair} {timeframe} {candle_type}"
        for attempt in range(1, self._HISTORY_PAGE_RETRIES + 1):
            todo = _suspicious_pages(sinces, pages)
            if not todo:
                break
            logger.warning(
                "%s: %d history page(s) failed or came back empty, fetching again one at a time "
                "(attempt %d/%d): %s",
                label,
                len(todo),
                attempt,
                self._HISTORY_PAGE_RETRIES,
                ", ".join(dt_from_ts(s).strftime("%Y-%m-%d") for s in todo),
            )
            for s in todo:
                try:
                    res = await self._async_get_candle_history(pair, timeframe, candle_type, s)
                    pages[s] = res[3]
                except Exception as e:
                    pages[s] = e

        _check_history_pages(label, sinces, pages, one_call, end_ms, self._HISTORY_PAGE_RETRIES)
        data = sorted(
            (c for s in sinces if isinstance(pages[s], list) for c in pages[s]),  # type: ignore[union-attr]
            key=lambda x: x[0],
        )
        return pair, timeframe, candle_type, data, self._drop_incomplete_candle(candle_type)

    @retrier_async
    async def _async_get_candle_history(
        self,
        pair: str,
        timeframe: str,
        candle_type: CandleType,
        since_ms: int | None = None,
        limit: int | None = None,
    ) -> OHLCVResponse:
        """
        Fetch OHLCV(-like) candles, fixing two BloFin/ccxt gaps:

        1. **Historic backfill.** ccxt's BloFin ``fetch_ohlcv`` never sends the
           ``after`` cursor, so it only ever returns the most recent ~``limit``
           candles regardless of ``since`` — no real history. We page with
           ``after`` (see :meth:`_fetch_blofin_ohlcv`) so freqtrade's per-window
           backfill works.
        2. **Mark/index candles.** ccxt advertises ``fetchMarkOHLCV = False``,
           but BloFin exposes ``/market/mark-price-candles`` and
           ``/market/index-candles``; we route those candle types there. This is
           what makes futures backtesting (which needs mark candles) possible.

        Cloudflare 403 challenge pages are collapsed to a single retryable
        DDosProtection log line instead of dumping the HTML on every retry.
        """
        try:
            candle_limit = self.ohlcv_candle_limit(
                timeframe, candle_type=candle_type, since_ms=since_ms
            )
            if limit is not None and since_ms is None:
                # Latest-candles refresh asking for fewer than a full page. Not applied to
                # windowed (since_ms) requests: their `after` cursor is derived from the
                # page size, which must stay fixed while paging through history.
                candle_limit = max(1, min(candle_limit, limit))

            if candle_type == CandleType.FUNDING_RATE:
                data = await self._fetch_funding_rate_history(
                    pair=pair,
                    timeframe=timeframe,
                    limit=candle_limit,
                    since_ms=since_ms,
                )
            else:
                data = await self._fetch_blofin_ohlcv(
                    pair, timeframe, candle_type, since_ms, candle_limit
                )
            try:
                if data and data[0][0] > data[-1][0]:
                    data = sorted(data, key=lambda x: x[0])
            except IndexError:
                logger.exception("Error loading %s. Result was %s.", pair, data)
                return pair, timeframe, candle_type, [], self._ohlcv_partial_candle
            return (
                pair,
                timeframe,
                candle_type,
                data,
                self._ohlcv_partial_candle if candle_type != CandleType.FUNDING_RATE else False,
            )

        except ccxt.NotSupported as e:
            raise OperationalException(
                f"Exchange {self._api.name} does not support fetching historical "
                f"candle (OHLCV) data. Message: {e}"
            ) from e
        except (ccxt.DDoSProtection, ccxt.RateLimitExceeded) as e:
            raise DDosProtection(e) from e
        except (ccxt.OperationFailed, ccxt.ExchangeError) as e:
            if self._is_cloudflare_block(str(e)):
                raise DDosProtection(
                    f"BloFin OHLCV blocked by Cloudflare (403 challenge) for "
                    f"{pair} {timeframe} {candle_type} — retrying with backoff."
                ) from None
            raise TemporaryError(
                f"Could not fetch historical candle (OHLCV) data "
                f"for {pair}, {timeframe}, {candle_type} due to {e.__class__.__name__}. "
                f"Message: {e}"
            ) from e
        except ccxt.BaseError as e:
            raise OperationalException(
                f"Could not fetch historical candle (OHLCV) data for "
                f"{pair}, {timeframe}, {candle_type}. Message: {e}"
            ) from e

    # BloFin candle endpoints by candle type. ccxt only maps "market/candles";
    # the mark/index siblings are reachable via the generic request signer.
    _OHLCV_ENDPOINTS: dict = {
        CandleType.MARK: "market/mark-price-candles",
        CandleType.INDEX: "market/index-candles",
    }

    async def _fetch_blofin_ohlcv(
        self,
        pair: str,
        timeframe: str,
        candle_type: CandleType,
        since_ms: int | None,
        candle_limit: int,
    ) -> list:
        """
        Fetch OHLCV(-like) candles straight from BloFin's REST candle endpoints.

        ccxt's ``fetch_ohlcv`` is unusable here: it never sends the ``after``
        cursor (so only the most recent ~``limit`` candles come back, no history)
        and has no mark/index support. BloFin paginates with ``after`` = "candles
        strictly older than this timestamp", returned newest-first (descending).
        freqtrade's historic loop tiles forward in ``one_call``-sized windows, so
        each window's ``since`` becomes the upper bound ``after = since + one_call``
        to pull exactly ``[since, since + one_call)``. With ``since_ms`` None
        (fresh/latest refresh) we omit ``after`` and take the most recent candles.

        Row shapes: regular candles are
        ``[ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]`` (9 cols); mark and
        index candles are ``[ts, o, h, l, c, confirm]`` (6 cols, no volume).
        """
        api = self._api_async
        market = self._api.market(pair)
        request: dict = {
            "instId": market["id"],
            "bar": api.safe_string(api.timeframes, timeframe, timeframe),
            "limit": candle_limit,
        }
        if market.get("spot"):
            # Same row shape as swap candles; volCcy (col 6) is base volume for both.
            path = "spot/market/candles"
            request["instType"] = "SPOT"
        else:
            path = self._OHLCV_ENDPOINTS.get(candle_type, "market/candles")
        if since_ms is not None:
            one_call = candle_limit * timeframe_to_msecs(timeframe)
            request["after"] = since_ms + one_call

        response = await api.request(path, ["public"], "GET", request)
        rows = api.safe_list(response, "data", []) or []
        has_volume = candle_type not in (CandleType.MARK, CandleType.INDEX)
        candles: list = []
        for r in rows:
            # Volume in base currency is column 6 (volCcy). Column 5 (vol) counts contracts,
            # which is off by the contract size (x1000 for BTC) and not comparable between
            # pairs. Fall back to column 5 only when a reply carries no base volume.
            if not has_volume:
                volume = 0.0
            elif len(r) > 6:
                volume = float(r[6])
            elif len(r) > 5:
                volume = float(r[5])
            else:
                volume = 0.0
            candles.append(
                [
                    int(r[0]),
                    float(r[1]),
                    float(r[2]),
                    float(r[3]),
                    float(r[4]),
                    volume,
                ]
            )
        return candles

    def get_funding_fees(
        self, pair: str, amount: float, is_short: bool, open_date: datetime
    ) -> float:
        """
        Return the funding fees paid / received on a futures position since ``open_date``.

        ccxt's BloFin class declares ``fetchFundingHistory`` but the method only raises
        ``NotSupported``, so the base implementation never worked (every trade showed
        ``funding_fees = 0`` and logged "Could not update funding fees"). BloFin does
        expose the data: ``GET /api/v1/account/funding-fees`` (``begin``/``end`` in ms, at
        most 7 days apart, ``instId`` optional, ``fundingFee`` positive = received,
        negative = paid). We page through 7-day windows and sum ``fundingFee`` for the
        pair, which matches the sign convention of ccxt's funding history ``amount``.

        Dry-run simulates funding from funding rate x mark price (the same calculation
        backtesting uses), based on the mark-price candles and funding-rate history this
        adapter fetches itself - so dry-run profit includes funding like live and backtest.
        """
        if self.trading_mode != TradingMode.FUTURES:
            return 0.0
        try:
            if self._config.get("dry_run"):
                return self._fetch_and_calculate_funding_fees(pair, amount, is_short, open_date)
            return self._fetch_blofin_funding_fees(pair, open_date)
        except (TemporaryError, ExchangeError, ccxt.BaseError) as e:
            logger.warning("Could not update funding fees for %s: %s", pair, e)
            return 0.0

    _FUNDING_WINDOW_MS = 7 * 24 * 60 * 60 * 1000

    def _fetch_blofin_funding_fees(self, pair: str, open_date: datetime) -> float:
        """Sum of ``fundingFee`` for ``pair`` from ``open_date`` to now (7-day pages)."""
        inst_id = self.markets[pair]["id"]
        begin = dt_ts(open_date)
        end = dt_ts(dt_now())
        total = 0.0
        while begin < end:
            page_end = min(begin + self._FUNDING_WINDOW_MS, end)
            params = {"begin": str(begin), "end": str(page_end), "instId": inst_id, "limit": "1000"}
            response = self._api.request(
                "account/funding-fees", api=["private"], method="GET", params=params
            )
            self._log_exchange_response("funding_fees", response, add_info=params)
            for row in response.get("data") or []:
                if row.get("instId") == inst_id:
                    total += float(row.get("fundingFee") or 0.0)
            begin = page_end + 1
        return total

    def get_maintenance_ratio_and_amt(
        self, pair: str, notional_value: float
    ) -> tuple[float, float | None]:
        """
        Look up maintenance margin from our locally-built leverage tiers.

        The base implementation gates on ``exchange_has("fetchLeverageTiers")``
        and falls through to ``raise ExchangeError`` when the exchange does
        not advertise that capability. BloFin doesn't expose it (we synthesize
        tiers in :meth:`load_leverage_tiers`), so without this override every
        ``get_liquidation_price`` call would log "Unable to calculate
        liquidation price" and silently leave trades with no liquidation
        watchdog — a real risk in live futures trading.
        """
        if pair not in self._leverage_tiers:
            # Pair was filtered out at load time (wrong quote / non-future).
            # Use the conservative default so callers still get a usable value.
            return (self._DEFAULT_MAINT_MARGIN_RATE, None)

        pair_tiers = self._leverage_tiers[pair]
        for tier in reversed(pair_tiers):
            if notional_value >= tier["minNotional"]:
                return (tier["maintenanceMarginRate"], tier["maintAmt"])
        # minNotional=0 is guaranteed by load_leverage_tiers, so this is
        # unreachable in practice — but stay defensive.
        first = pair_tiers[0]
        return (first["maintenanceMarginRate"], first["maintAmt"])

    def dry_run_liquidation_price(
        self,
        pair: str,
        open_rate: float,
        is_short: bool,
        amount: float,
        stake_amount: float,
        leverage: float,
        wallet_balance: float,
        open_trades: list,
    ) -> float | None:
        """
        Compute an isolated-perpetual liquidation price for dry-run/backtest.

        Reference: BloFin "Risk Management → Liquidation" docs. The USDT-margined
        formula matches Bybit's USDT formula:

            Long:  liq = open_rate - (initial_margin - maintenance_margin) / amount
            Short: liq = open_rate + (initial_margin - maintenance_margin) / amount

        Extra margin top-ups are not modelled here — callers should treat the
        returned value as the liquidation price for the original collateral only.
        Inverse contracts are not supported.

        :param pair: Pair to calculate liquidation price for
        :param open_rate: Entry price of the position
        :param is_short: ``True`` for short positions
        :param amount: Position size in base currency (leverage already applied)
        :param stake_amount: Collateral in settle currency
        :param leverage: Leverage used for this position
        :param wallet_balance: Wallet/margin balance backing this position
        :param open_trades: Other open trades sharing the wallet (unused for isolated)
        """
        market = self.markets[pair]
        mm_ratio, _ = self.get_maintenance_ratio_and_amt(pair, stake_amount)

        if self.trading_mode != TradingMode.FUTURES or self.margin_mode != MarginMode.ISOLATED:
            raise OperationalException(
                "Freqtrade only supports isolated futures for leverage trading"
            )
        if market.get("inverse"):
            raise OperationalException("Freqtrade does not yet support inverse contracts")

        position_value = amount * open_rate
        initial_margin = position_value / leverage
        maintenance_margin = position_value * mm_ratio
        margin_diff_per_contract = (initial_margin - maintenance_margin) / amount

        if is_short:
            return open_rate + margin_diff_per_contract
        return open_rate - margin_diff_per_contract
