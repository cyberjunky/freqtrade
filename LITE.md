# Freqtrade Lite

`lite` is a slimmed-down branch of this fork. It was branched from `improvements` right after
merging upstream `develop` (merge commit `ef86a2909`, 2026-11-21). It drops subsystems that are not
needed to backtest, dry-run and trade, and makes those three more accurate, faster and more
stable. All exchanges are kept.

Fork-specific features that predate this branch (BloFin adapter, custom pairlists, rate-limit
backoff) are documented in [IMPROVEMENTS.md](IMPROVEMENTS.md). This file documents only what `lite`
changes on top of that.

**Status legend:** ✅ done · 📋 planned (not started)

---

## 1. Scope decisions

| Area | Decision |
| --- | --- |
| Exchanges | All kept, as upstream plus this fork's BloFin adapter. A first pass removed everything except BloFin, Hyperliquid and Kraken; that was reversed (see 2.5). |
| `strategy-updater` | Kept (removed at first, restored 2026-11-24, see 2.6). |
| Edge stubs | Removed. |
| FreqUI | Redesigned (see section 6). |
| FreqAI | Removed. |
| Plotting (`plot-dataframe`, `plot-profit`, plotly) | Removed. FreqUI charts are unaffected. |
| Hyperopt | Kept. |
| Telegram | Kept. |
| REST API, websocket and FreqUI | Kept. |
| Webhook and Discord notifications | Removed. |
| Producer/consumer mode | Removed. |
| Trading and backtest logic | May be redesigned where it is clearly more accurate. Every change that can alter results is listed in section 4. |

---

## 2. What was removed

### 2.1 FreqAI ✅

- **Code:** `freqtrade/freqai/`, `FreqaiModelResolver`, the two FreqAI example strategy templates.
- **CLI:** `list-freqaimodels`, `--freqaimodel`, `--freqaimodel-path`,
  `--freqai-backtest-live-models`.
- **Config:** the `freqai`, `freqaimodel` and `freqaimodel_path` keys are no longer in the schema.
  The `user_data/freqaimodels/` folder is no longer created.
- **Strategy interface:** `feature_engineering_expand_all`, `feature_engineering_expand_basic`,
  `feature_engineering_standard`, `set_freqai_targets`, `populate_any_indicators`,
  `load_freqAI_model` and `ft_bot_cleanup` (which only shut FreqAI down).
- **Other core:** `DataProvider.get_required_startup`, `Exchange.validate_freqai`, the FreqAI
  startup-candle bump and live-model timerange in backtesting, the correlated-pairlist expansion.
- **API:** the `/freqaimodels` endpoint and the `freqaimodel` / `freqai` fields on the backtest and
  pair-history requests. `ft_client.pair_history()` lost its `freqaimodel` parameter.
- **Packaging:** the `freqai` and `freqai_rl` extras, `requirements-freqai*.txt`, the FreqAI
  Dockerfiles, compose file, CI image builds and Renovate groups.
- **Docs and tests:** all `docs/freqai*.md`, `tests/freqai/` and the FreqAI test strategies.

Backtest result files written by older versions still load; the `freqaimodel` metadata keys are
simply no longer written.

### 2.2 Plotting ✅

- **Code:** `freqtrade/plot/`, the `plot-dataframe` and `plot-profit` commands and their options
  (`--indicators1`, `--indicators2`, `--plot-limit`, `--no-trades`, `--trade-source`, …),
  `RunMode.PLOT`, the `user_data/plot/` folder.
- **Packaging:** the `plot` extra (plotly), `requirements-plot.txt`, `docker/Dockerfile.plot` and
  the plot image builds in CI.
- **Docs:** `docs/plotting.md` and the plot command pages. Plotly cells were stripped from the
  strategy-analysis notebook.

**Kept:** the strategy `plot_config` and `plot_annotations` attributes and the `/plot_config` API,
because FreqUI draws its charts from them. Their documentation moved to `docs/freq-ui.md`.

### 2.3 Webhook and Discord ✅

- `freqtrade/rpc/webhook.py`, `freqtrade/rpc/discord.py` and their registration in the RPC manager.
- The `webhook` and `discord` config sections, their secret redaction and the old webhook-setting
  rename shim.
- `docs/webhook-config.md`.

### 2.4 Producer/consumer mode ✅

- `ExternalMessageConsumer`, `ProducerPairList` and the `external_message_consumer` config section.
- The consuming side of `DataProvider`: `get_producer_df`, `get_producer_pairs` and the external
  dataframe storage.
- `docs/producer-consumer.md`.

**Kept:** the server side of the API websocket (`/api/v1/message/ws`, analysed-dataframe and
whitelist messages), because FreqUI uses it for live updates.

### 2.5 Exchanges: removed, then restored ✅

A first pass deleted every exchange adapter except BloFin, Hyperliquid, Kraken and Kraken Futures.
That was reversed: all adapters, the generic ccxt fallback, the Binance helpers (public-data fast
download, bundled leverage tiers, margin-interest formula), `DelistFilter`, `proxy_coin`, the
new-config wizard and the exchange tests are back exactly as on `improvements`. No exchange
behaviour differs from `improvements` except for the changes listed in section 4.

**BloFin spot mode (`15e0d278b`).** The BloFin adapter also runs `trading_mode: spot`; futures
(isolated) stays the default. BloFin has a spot REST API, ccxt only lacked the wiring, so
`requirements.txt` installs ccxt from a fork (`cyberjunky/ccxt@blofin-spot`, 4.5.95 + spot) until
that is upstream. Spot and swap share instrument ids (`BTC-USDT`), so spot mode pins ccxt's
`defaultType` to spot: markets, tickers and the balance account resolve to spot. Orders are read
from the native spot order-detail endpoint and candles from `spot/market/candles`.

### 2.6 Legacy commands ✅

- **`strategy-updater`** (the interface v2 to v3 converter): removed at first, then restored
  from upstream `develop` on 2026-11-24. It is small (one module, one command, the
  `ast-comments` dependency) and still needed: Freqle converts old strategies with it.
- **Edge leftovers:** the hidden `edge` subcommand and the config check that only printed that
  Edge was removed.
- A dataframe `drop` call in backtesting whose result was discarded.

---

## 3. Migration notes

If you move an existing setup to `lite`:

- Remove `freqai`, `webhook`, `discord` and `external_message_consumer` sections from your config;
  the schema no longer accepts them.
- Remove `ProducerPairList` from `pairlists`.
- Strategies must not define the FreqAI hooks listed in 2.1. They are not called.
- Install without the `freqai`, `freqai_rl` and `plot` extras; they no longer exist.
- Strategy callbacks must not modify the `trade` object they receive (see B1 in 4.2).
- The vendored FreqUI (`frequi/`) still shows an "Enable FreqAI" option in its backtesting view.
  Do not use it; the endpoint behind it is gone. Removing the option needs a UI rebuild. 📋

---

## 4. Behaviour changes to trading and backtesting

The items come from a code audit of the remaining core. Each one was re-verified against the code
before it was changed. Items marked ✅ are implemented and covered by tests; 📋 items are not
started.

### 4.1 Accuracy (backtest vs dry-run vs live)

| # | Status | Change | Effect on results |
| --- | --- | --- | --- |
| A1 | ✅ | **Backtest funding window.** A fill is stamped with its candle's open time but happens inside that candle, after a funding event at that timestamp. Backtest no longer charges that event to a position opened in that candle, and on a position adjustment or partial exit the event is charged once, on the size held when it settled. Previously it was charged again on the new size. | Backtest funding fees drop for trades opened on a funding timestamp and for strategies that adjust positions. In the repo's test data one position-adjustment trade went from −0.1467 to −0.1227 USDT, verified by hand against the raw funding events. Live and dry-run are unchanged. |
| A2 | ✅ | **Whole-number leverage.** BloFin, Hyperliquid and Binance only apply integer leverage. The strategy's leverage is now floored once (`Exchange.clamp_leverage`), and that value is used for order sizing and stored on the trade in live, dry-run and backtest. Previously 2.5x was sent to the exchange as 2x while the trade record and the backtest used 2.5x. | Strategies returning fractional leverage on BloFin, Hyperliquid or Binance now backtest at the floored value. Other exchanges are unaffected. |
| A3 | ✅ | **BloFin dry-run funding.** Dry-run now simulates funding from funding rate × mark price, as backtesting does. It used to report 0. | BloFin dry-run profit now includes funding. The simulation path is unit-tested but has not been run against the live BloFin API from this branch. |
| A6 | ✅ | **Dry-run stoploss fee.** A triggered stoploss is charged the taker fee. It was charged maker. | Slightly lower dry-run profit on stopped-out trades, matching live. |
| A7 | ✅ | **Liquidation before stoploss.** When the liquidation price sits between the entry and the stoploss (wide stop, high leverage), a candle that reaches both now exits as a liquidation at the liquidation price. It used to exit as a stoploss at a price the position could never have reached. | Backtests of over-leveraged setups show liquidations (and their worse price) where they previously showed ordinary stoploss exits. No change when the stop sits before the liquidation price. |
| A8 | ✅ | **BloFin candle volume in base currency.** The adapter read the contracts column as volume. One BloFin BTC contract is 0.001 BTC, so BTC volume was 1000 times too high, and volumes were not comparable between pairs with different contract sizes. It now reads the base-currency column (checked against the live API: 12,654 contracts = 12.654 BTC). | Anything using candle `volume` on BloFin changes: volume indicators, volume filters in strategies, and `VolumePairList` in lookback mode. **BloFin candle data downloaded before this fix has the old values; re-download it (`download-data --erase`) before comparing backtests.** |
| A9 | ↩️ | **Withdrawn (2026-11-24): same-candle `custom_stoploss` exit at the stop.** A9 booked a stop that `custom_stoploss` moved beyond the entry inside the entry candle at the stop itself, instead of upstream's "a tick past open". The stop is computed from the candle's best price, but a 5m candle does not show whether price came back to it *after* that high; a tight profit-locking stop (E0V1E: 0.1 % behind once +1 %) then books close to the candle high, where live exits soon after +1 %. E0V1E's League backtest went from +90.7 % to +140.6 % with A9; on 1m detail (2024) the same strategy makes +39.6 % against +54.7 % on 5m. Upstream's pessimistic price is back. | Strategies with a trailing `custom_stoploss` are again priced pessimistically for entry-candle exits (e.g. the ArcaneLiM2 port: about −0.3 % where its built-in trailing version exits at about +2.2 %); 1m detail runs show their realistic value. |
| A10 | ✅ | **Same-candle trailing exit with leverage.** When the built-in trailing stop (`trailing_only_offset_is_reached`) arms and triggers in the entry candle, the backtest assumes price reached `trailing_stop_positive_offset` and fell back `trailing_stop_positive`. Both are profit ratios, but only the trailing distance was divided by leverage: the offset was applied as a price move, so at 3x each such exit was booked at +1.67 % of price (+5 % profit) instead of +0.33 % (+1 %). The offset is now divided by leverage too. | Leveraged strategies with a tight built-in trailing stop lose most of their backtest profit. Found on EDTMA_Long_Short_..._np_April (3x, 1 % trail above +2 %): on upstream 2026.10 with 1m detail, 2024 showed +3,817 USDT, and about -1,228 with the same trades when an empty `custom_stoploss` made those exits use the pessimistic branch; its dry run made +85 where the backtest showed +377 for the same 5 weeks. Unleveraged strategies and `custom_stoploss` stops are unchanged. |
| A11 | ✅ | **Same-candle checks on the candle the entry filled in.** The same-candle pessimism (trailing exits, A10, and the ROI guard of #6261) applied only when the exit came in the candle the entry order was *placed* in (`trade_dur == 0`). A limit entry that rests and fills on a later candle got none: on its fill candle the trailing stop armed from the candle's high and the low then hit it, i.e. high after a fill at the low. Now the checks apply to the candle of the first entry fill. The ROI table timing still counts from the order placement, as live. | Strategies with resting limit entries (`custom_entry_price` / `adjust_entry_price` away from the market and an entry timeout of more than one candle) combined with a trailing stop, `custom_stoploss` or ROI. Probe: limit 4900, fill on the next candle (O 5000 H 5200 L 4850 C 4900), 1 % trail above +2 %: booked +5.06 % at 1x and +17.3 % at 3x, now +1 % (tests 62 and 63). |
| A12 | ✅ | **Same-candle trailing worst case anchored on the entry price, and capped.** The A10 formula and the pessimistic fallback started from the candle open instead of `trade.open_rate`. A limit entry filling below the open (above it for shorts) therefore got an exit priced from the wrong base, sometimes better than the trade's own stop and even outside the candle. Now the formula is anchored on the entry price, never better than the trade's stop and clamped to the candle's range. | Only `custom_entry_price` users. Probe: limit 4900 on O 5000 H 5060 L 4800: booked +3.06 %, now +1 % (test 64). Entries at the open are unchanged. |
| A13 | ✅ | **Custom prices as live.** Live limits `custom_entry_price` / `custom_exit_price` to `custom_price_max_distance_ratio` (default 2 %) from the proposed price; the backtest did not, so a strategy that entered 5 % below the market filled there in backtests and 2 % below it live. The backtest now applies the same limit. It also calls `custom_exit_price` for ROI exits, as live does for every limit exit. | `custom_entry_price` / `custom_exit_price` users. Test 65; tests 43-58, which test the candle clamps with prices further away, raise the ratio to 20 %. |
| A14 | ✅ | **custom_exit cannot see the rest of its candle.** In backtests `custom_exit` acts at the candle's open, but ran after `trade.max_rate` / `min_rate` (and the stop trailing from them) had been updated with that candle's high and low. A rule like "exit if the trade drew down 3 %" exited at the open on a drop that only came later in the candle. It now runs before the update; live is unchanged (it only ever sees traded prices). | Strategies whose `custom_exit` reads `trade.max_rate`, `trade.min_rate` or the trade's stop. `test_custom_exit_backtest_sees_only_the_open`. |
| A15 | 📋 | **Maintenance-margin tier looked up with the margin, not the position size (known, not fixed).** `get_maintenance_ratio_and_amt(pair, stake_amount)` expects the notional value but is called with `trade.stake_amount` (the margin) in `exchange.py`, `binance.py`, `bybit.py`, `bitget.py` and `blofin.py`. At 5x a 2,000 USDT stake is 10,000 notional; the lookup uses 2,000 and can pick a lower tier, which puts the estimated liquidation price about 0.1-0.5 % of price further away. Same code upstream. | Backtest and dry-run liquidation estimates for large leveraged positions only; live fetches the real position from the exchange. |
| A16 | ✅ | **Blofin failed to start.** `blofin.py` sets `ws_enabled: False` (a plain boolean); the per-stream normalization only ran when the config had `_ft_has_params`, so `Exchange.__init__` crashed with `TypeError: 'bool' object is not subscriptable`. `build_ft_has` now always normalizes `ws_enabled`. | Blofin (and any exchange class with a boolean `ws_enabled`) loads again for trade, download-data, list-pairs and backtesting. |
| A17 | ✅ | **Slow informative timeframe on a short frame no longer NaN.** `merge_informative_pair` attaches an informative candle at its close (a 1d candle at 23:59 on 1m) and then forward-fills; the rows before the first match are filled from the candle before it, but only if at least one row matched. A frame shorter than the informative timeframe can contain no close at all (a 1d informative on 1m when the analysed candles do not span 23:59 UTC): nothing matched, every informative column stayed NaN, and every condition on it was silently false. Now, if nothing matched, the last informative candle that closed before the frame starts is used, provided it is still the current one there; stale informative data stays NaN (`test_merge_informative_pair_no_overlap`). The `@informative` decorator uses the same path. Same code upstream. | Live and dry-run strategies that merge a slow timeframe (1d, 4h) onto a short frame. Found on cyberstobb (1m, 30-day 1d volume filter): no entry all day on 97 pairs, although the signal fired 314 times. Backtests are unaffected in practice (their frames span many days). `test_merge_informative_pair_no_close_in_window`. |
| A18 | ✅ | **`backtest()` honours its start and end date (`9433c5a05`).** It walked every pair from the first loaded row whatever `start_date` was given, so a window shorter than the loaded data replayed older candles as if they were current and force-closed at the end of the data. Rows are now cut to `[start_date, end_date]` and the data provider's index is offset by the rows dropped. | Callers that load more data than they backtest (Freqle's replay runner). The `backtesting` command and hyperopt pass the full range and are unchanged. |
| A19 | ✅ | **No silent gaps in BloFin candle downloads (`51d58af92`).** freqtrade fetches all history pages at once; a page that still fails after its retries is only logged as a warning and left out, so the file gets a hole of exactly one page (15 days of 15m candles) while the download reports success. A BTC/USDT spot download on 2026-12-01 had six such holes. The BloFin adapter now fetches every failed page, and every empty page between pages with data, again one at a time (3 attempts). A page that keeps failing stops the download with the dates it misses; one that stays empty is logged as an error. Empty pages before a pair's listing are normal and left alone. | BloFin backtests on downloaded data. **Data downloaded before this fix can have holes; re-download it (`download-data --erase`) before trusting a backtest on it.** `tests/exchange/test_blofin.py`. |
| A4 | Not changed | A resting limit order that the next candle gaps through never fills in backtest, while live it would fill at the open. Left as is: the current behaviour is the conservative one (it misses favourable fills), and filling at a different price than the order's would touch stake and cost bookkeeping. | — |
| A5 | Not changed | Backtest applies the higher of maker and taker fee to every order. Left as is: whether a limit order at the market price ends up maker or taker live is not knowable from candles, so the worst case is the honest assumption. | — |

### 4.2 Performance

| # | Status | Change |
| --- | --- | --- |
| B1 | ✅ | **No trade copy per callback in backtest and hyperopt.** Live and dry-run still hand each strategy callback a deep copy of the trade to protect it from accidental modification. In backtesting that copy cost far more than the callback and was made per open trade per candle. **Consequence:** a callback that modifies `trade` now changes the real object in backtest, but still only a copy in live. Callbacks must treat `trade` as read-only. |
| B3 | ✅ | Total closed profit in backtest uses the running total instead of re-summing every closed trade on each entry check. |
| B5 | ✅ (part) | Removed the eagerly formatted debug messages on every stoploss update. |
| B4 | ✅ | The pair-lock check made for every backtest entry signal is one pass with early exit instead of building two filtered lists. Also fixed: `unlock_reason` in backtesting ignored the time it was given. |
| B2 | ✅ | **Live candle frame sized by need.** In dry-run and live the per-pair frame is now `startup_candle_count` + 500 candles, at least 1000, instead of the exchange page size (5000 on Hyperliquid, 1440 on BloFin). The strategy analyses the whole frame on every candle, so this cuts that work by about 80% on Hyperliquid and 30% on BloFin. A refresh now requests only the candles since the last one plus 5, not a full page per pair. `exchange.live_candle_limit` sets the frame size explicitly; larger frames are filled with paged calls (up to 5 pages, so 7200 candles on BloFin). The page size is only a per-request limit, not a ceiling. Exchanges with small pages (Kraken, 720) keep exactly what they had. Backtesting and `download-data` are unaffected. **Consequence:** a strategy whose indicators need more history than its `startup_candle_count` declares used to get away with it on Hyperliquid; declare the real value or set `live_candle_limit`. |
| B5 | 📋 (rest) | Repeated filled-order scans; full-history dataframe copy per `get_pair_dataframe` call. |

### 4.3 Stability

| # | Status | Change |
| --- | --- | --- |
| C1 | ✅ | **The bot loop survives unexpected errors.** An unhandled exception in one iteration (for example a pricing error while replacing an order) used to end the process and leave open positions unmanaged. It is now logged, the loop retries after the normal retry timeout, and after 5 consecutive failures trading is stopped with a notification (same as an `OperationalException`; `/start` resumes). The database session is rolled back only for database errors, so a pending record of an order that already exists on the exchange is not discarded. |
| C2 | ✅ | **Retries wait.** A retry after a temporary exchange error now waits a short, growing, jittered delay (about 0.25–1.25 s) instead of firing immediately. BloFin's leverage preparation no longer nests two retry layers (previously up to 25 calls for one failing order). |
| C3 | ✅ | **No untracked entries.** The fee and funding lookups (network calls that can fail) now run before the entry order is placed. Previously they ran between placing the order and saving the trade, so a failure there left a position on the exchange that the bot had no record of. |
| C4 | Not changed | The on-exchange stoploss is cancelled before `confirm_trade_exit` is asked and the exit order placed. Left as is: on spot the stoploss locks the balance the exit amount is computed from, so it has to be cancelled first, and if the exit is denied the stoploss is re-placed on the next loop a few seconds later. |
| C5 | Not changed | The dry-run order store keeps every order for the life of the process. Left as is: dropping closed orders would make a later lookup rebuild them from the database and re-run the fill simulation, which can change a fill that already happened. The memory cost is one small record per order. |
| C6 | ✅ | **Strategies with uncopyable parameters load again.** Upstream gives each strategy instance its own copy of the class-level hyperopt parameters (`_ft_copy_parameters`, so a value set on one strategy does not leak into another that shares a base class), with `deepcopy`. A parameter holding something that cannot be deep-copied made the strategy fail to load at all, in every mode: `CategoricalParameter([ta.SMA, ta.EMA])` (TA-Lib functions hold a thread-local: `cannot pickle '_thread._local' object`) or `CategoricalParameter(ma_types.keys())` (`cannot pickle 'dict_keys' object`). The same in `ft_load_hyper_params`, which deep-copied `buy_params` / `sell_params` (discordsocialist holds `ta.SMA` there). Both now copy what can be copied, give a parameter object its own shallow copy (its value doesn't leak), and share the rest: a copied function would no longer equal itself and a `CategoricalParameter` would reject it. | Found on 46 public League strategies (the SMAOffset family, discordsocialist, ..) right after the sandbox moved to lite; with upstream 2026.10 they loaded. `tests/strategy/test_hyper_copy_parameters.py`. |
| C7 | ✅ | **In-memory SQLite works again (`ed06a8396`).** The wider SQLite connection pool (see [IMPROVEMENTS.md](IMPROVEMENTS.md)) was applied to every `sqlite:///` URL. An in-memory database written as one (`sqlite:///:memory:`, or `sqlite:///file:x?mode=memory&cache=shared&uri=true` as Freqle's replay runner uses) gets SQLAlchemy's `SingletonThreadPool`, which refuses `max_overflow` / `pool_timeout`: `init_db` raised a `TypeError` and every Freqle replay failed. Those URLs now keep their default pool. | Freqle replays and anything else using an in-memory database. |

### 4.4 Legacy code 📋

Remaining candidates, to be removed only where nothing kept depends on them: strategy interface
v2 compatibility shims, deprecated-setting handling, legacy backtest-result loaders, deprecated
`/forcebuy` and `/forcesell` API routes. (The Edge stubs are done, see 2.6; `strategy-updater` stays.
The Bybit/OKX funding-timeframe migration and the margin-interest code stay, because those
exchanges are kept.)

---

### 4.5 Keeping up with upstream

`lite` follows upstream `develop` by merging it, never rebasing (merge commits so far:
`ef86a2909` 2026-11-21, `da1456386` 2026-11-24). `scripts/lite-sync.sh` fetches upstream,
merges without committing and lists the three things to check first:

- **Removed code coming back.** Upstream changes to FreqAI, plotting, webhook/Discord,
  producer/consumer or Edge are not taken; new files in those areas are
  `git rm`-ed from the merge.
- **Lite's accuracy fixes.** Upstream changes to the files of A1-A19 (`backtesting.py`,
  `interface.py`, `trade_model.py`, `freqtradebot.py`, `exchange.py`, `blofin.py`,
  `strategy_helper.py`) are
  read against the fix:
  the merge has to keep it, and an upstream rewrite of the same logic is ported onto it, not
  taken as is.
- **Dependencies.** Version bumps come with the merge; a new dependency is only taken when the
  code that needs it is.

Then the tests (`tests/optimize` and `tests/strategy` at least), commit, push. Freqle's runner
image pins a `lite` commit (`docker/runner.Dockerfile`, `LITE_COMMIT`) and moves to a new one
only together with a League re-run.

## 5. Verification

A local virtualenv (`.venv`, Python 3.14) runs the test suite and `ruff`. Run the suite with
`PYTHONPATH=ft_client` so the REST client tests import.

- **Full suite with the removals, the restored exchanges and the ✅ changes in section 4:**
  4785 passed, 3 failed, 23 skipped. The three failures are environmental: `test_startup_time`
  needs the `freqtrade` executable on `PATH`, and the two `test_pip_audit` tests need `pip_audit`
  installed.
- **Lint:** `ruff check` reports 19 findings, all of which were already present on `improvements`
  in `blofin.py`, `hyperliquid.py` and `test_blofin.py` (mostly line length).
- **Tests added or updated for section 4:** funding window (`test_calculate_funding_fees`,
  `test_backtest_one_detail_futures`, `test_backtest_one_detail_futures_funding_fees`), leverage
  (`test_clamp_leverage`), BloFin dry-run funding, dry-run stoploss fee, liquidation before
  stoploss (`test_ft_stoploss_reached`), entry lookups before the order
  (`test_execute_entry_lookup_failure_places_no_order`), retry delay
  (`test_retrier_delays_temporary_errors`), bot-loop errors
  (`test_worker_process_running_unexpected_error`).
  Also: live candle frame (`test__live_candle_counts`, `test_refresh_latest_ohlcv_live_frame`),
  BloFin candle volume (`test_blofin_candle_volume_is_base_currency`), same-candle custom
  stoploss exit (`test_backtest_results` cases 36-38).

Not verified from this branch: a real dry-run or live session. The only live-API check made was
reading two public BloFin candles to confirm which column holds base-currency volume.

---

## 6. FreqUI redesign ✅

The vendored FreqUI (`frequi/`, installed with `freqtrade install-ui --local`) was restructured and
restyled after this fork's Home Assistant Freqtrade app. All existing features are still reachable;
data handling (stores, API calls) is reused, not rewritten.

**Look.** One set of design tokens in `frequi/src/styles/tokens.css`, mapped into the PrimeVue
theme and the chart colours, in dark (default) and light, switchable auto / light / dark:

- Slate backgrounds, panels with a 1px border and no shadow, blue accent.
- IBM Plex Sans for text and IBM Plex Mono for every number, bundled so they work offline.
- Compact 13px density.

**Rules applied everywhere:**

- Profit and loss always carry a sign as well as a colour.
- Live bots carry an amber LIVE badge, dry-run bots a grey DRY-RUN badge.
- Start, stop, pause, reload, force entry and exit, deleting trades and cancelling orders all
  ask for confirmation first.

**Structure:**

- **Top bar:** Overview, one tab per configured bot, and a Tools menu (Backtesting, Pairlist config,
  Download data, Logs, Settings); theme switch, clock, login on the right.
- **Status bar** at the bottom: bots reachable, WebSocket state, bot / UI / API versions.
- **Overview:** Live / Dry-run / All scope, KPI tiles (open trades, open P&L, P&L today, closed P&L,
  win rate, balance), a searchable bots table, balance and profit-per-day charts, open trades across
  bots, cumulative profit and recent activity.
- **Bot page** (`/bot/<id>/<section>`): header with state, mode, strategy and the bot controls, and
  sections Summary, Chart, Trades, Performance, Balance and Bot (status and config, trading rules,
  locks, pairlist, log).
- The draggable grid layouts are replaced by fixed responsive grids; on a phone everything stacks to
  one column and wide tables scroll inside their own box.
- Old paths (`/trade`, `/graph`, `/dashboard`, `/balance`, `/open_trades`, `/trade_history`,
  `/pairlist`) redirect to the matching new page.

**Removed:** the "Enable FreqAI" backtest option and the `/freqaimodels` call (the backend no longer
has FreqAI).

**Checks:**

- Type-check, lint (0 errors; 2 warnings that were already in the custom candle tooltip code), and
  the production build all pass.
- Unit tests: 49 of 49 pass.
- End-to-end tests (Microsoft Edge): 18 of 19 pass. The remaining test compares chart images
  against reference screenshots that only exist for Linux, so it cannot pass on Windows.
- Two end-to-end assertions were made locale-independent. Numbers follow the system number format,
  so this machine (`en-NL`) shows `8070,5` where the Linux CI shows `8070.5`.

**Not verified:** the UI against a real running bot. All checks and screenshots used the mocked API
of the end-to-end tests.

**Candle chart (TradingView Lightweight Charts 5.3).** Replaces the ECharts candle chart
(`55a0ff1b0`):

- A real price scale with the last price, crosshair price and time labels, a TradingView-style time
  axis, and volume coloured per candle.
- The `plot_config` subplots get their own panes (resizable), each with a legend showing the values
  at the hovered candle. `main_plot` and subplot series are drawn as line, bar (histogram) or
  scatter; `width` and `opacity` are honoured. Boolean columns (signal and filter flags) are
  plotted as 1 / 0, as the ECharts chart did; at first the new chart skipped them silently.
- Click an indicator in a legend to switch it off or on, or a pane's name for all its indicators;
  the choice is kept in the browser.
- Each bot's chart uses its own strategy's `plot_config` by default: the plot-config selector's
  first entry, `strategy`. A saved plot config is used only when picked by name (before, a saved
  `default` config won for every bot, so a config made for one strategy left the others empty).
  Editing `strategy` and saving stores the result as a new config, `custom`.
- Entry and exit signals are markers with their tags. Trades are markers at the fill price (entry,
  adjustments, exit with its profit); an open trade gets price lines for entry, stop-loss,
  liquidation and the current rate.
- UTC or local time, price scale left or right, Heikin Ashi, up/down colours, dark and light theme,
  jump to a trade.
- Not drawn: `fill_to` areas and plot annotations (no equivalent in the library).
- The candles are fetched again when the strategy's plot config needs other columns. It arrives
  after the first candle request, so its indicators used to be missing until a manual refresh.

**From the Home Assistant app 0.2.x** (`dec85eb7a`):

- **Leverage:** a Leverage column (amber from 5x, red from 10x), the position (stake × leverage)
  under the stake, and for open trades the liquidation price with its distance from the current
  price. A Leverage tile on a futures bot's summary and on the overview: average and highest
  leverage, total position and the nearest liquidation.
- A profit bar in each open trade; win rate per pair and per entry tag, with a bar.
- Empty open trades say why: watching for an entry, paused, stopped, reloading or not reachable. A
  stopped bot with open trades gets a red notice (nothing manages them).
- A bot's page has a line with the API, the age of the data and the WebSocket state; it opens to
  the exact times, and opens by itself when the data is stale.
- Overview notices, one per kind of trouble (login, offline, no updates, stopped with open trades);
  past 3 bots the rest is counted.
- From 6 bots on: a filter under every column of the bots table (text, or `>0`, `<=5`, `10..50` on
  numbers) and saved views (search, filters, sort) in the browser. The tiles and charts follow the
  bots that are left.
- Tiles: long amounts shrink instead of being cut off, captions wrap, and an incomplete last row
  no longer shows a block of divider colour.

---

## 7. Bot comparison ✅

Compare bots on one timeline, against the market, on the Overview page.

**Backend:**

- **Hourly wallet history.** `record_wallet_state` runs every hour at :07 instead of daily at 00:07,
  and stores one snapshot per hour (a second one in the same hour replaces it).
- **Hourly rebuild.** The wallet-history migration rebuilds the period before snapshots existed from
  the trades plus **1h** candles (upstream: 1d). A database that already has upstream's daily rebuild
  (`wallet_history_migration` = 1) gets it redone hourly once, up to the date snapshots began;
  measured rows are kept. The flag is now 2.
- **`GET /api/v1/market_reference?days=N`** (1–365, default 30): hourly closes of a fixed basket,
  BTC ETH SOL XRP ADA DOGE LINK LTC against the stake currency, from the bot's own exchange. Pairs
  the exchange doesn't list are left out. Cached for 10 minutes.
- API version 2.52.

**FreqUI:** the daily "Balance" chart on the Overview page is replaced by a **Bot comparison** panel:

- Every selected bot on one time axis, each starting at 0 at the first moment all of them have data
  in the visible window (7d / 30d / 90d / all, or zoomed).
- % of the bot's starting capital, or stake currency when all bots use the same one.
- Curve including open positions (wallet history), or closed trades only.
- Market reference on the right axis: the basket (equal start weights, weights drift, no costs) or
  BTC, rebased at the same moment.
- Info line: 24h change of the reference with direction (up from +1%, down from −1%, sideways in
  between), BTC 24h, how many basket coins rose over 24h, and realised volatility (spread of the last
  24 hourly basket returns, scaled to a day).
- The calculations are in `frequi/src/utils/charts/botCompare.ts`.

**Checks:**

- Backend: the wallet, migration, API server and bot tests pass (697), including new tests for
  hourly snapshots, redoing a daily rebuild and the endpoint.
- FreqUI: type-check, lint, unit tests (58, 6 new) and build pass. End-to-end (Edge): 17 of 19 pass;
  the two chart-page tests time out with and without this change.
- Against a real dry-run bot (Binance futures): `/market_reference` returned all 8 pairs, and the
  panel rendered with 10 days of history written into the test database.

**Not verified:** several real bots side by side, and wallet history recorded by a bot over hours.
