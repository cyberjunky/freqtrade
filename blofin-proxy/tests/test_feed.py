"""candle watcher: a failing REST reseed must not keep it from the WS feed."""

import asyncio

from blofin_proxy.cache import CandleBook
from blofin_proxy.feed import FeedManager


class FakeEx:
    def __init__(self, feed) -> None:
        self.feed, self.calls = feed, 0

    async def watch_ohlcv(self, symbol, timeframe):
        self.calls += 1
        if self.calls == 1:
            raise ConnectionError("ws dropped")
        self.feed._stopped = True  # end the loop after one good update
        return [[600000, 1, 2, 0.5, 1.5, 10]]


def test_failed_reseed_still_resumes_ws(monkeypatch):
    reseeds = []

    async def bad_reseed(inst_id, bar):
        reseeds.append((inst_id, bar))
        raise ValueError("'utf-8' codec can't decode byte 0x8b")

    async def no_sleep(_):
        return None

    book = CandleBook()
    feed = FeedManager(book, on_reseed=bad_reseed)
    feed._ex = FakeEx(feed)
    monkeypatch.setattr("blofin_proxy.feed.asyncio.sleep", no_sleep)
    asyncio.run(feed._watch_candles("BTC-USDT", "5m", "BTC/USDT:USDT", "5m"))
    assert reseeds == [("BTC-USDT", "5m")]
    assert book.rest_rows("BTC-USDT", "5m", 1)[0][0] == "600000"
