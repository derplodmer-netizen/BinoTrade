"""AssetScanner: which instrument to analyse and, if a signal exists, which one to trade.

Candidates come only from the broker catalog (never invented). Filters: tradable now, payout reported by the
broker and >= the payout floor (MIN_ASSET_PAYOUT), expiry allowed by the pair, not disabled by the admin.
Among the best payouts (top payout - 2 points, at most `depth` pairs) the strongest real signal wins.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from ..brokers.base import AssetInfo, BrokerAdapter, BrokerError
from .signal_engine import NoSignal, OptionSignal, analyze_option

log = logging.getLogger("trading.scanner")

HTF_LIMIT = 120
LTF_LIMIT = 120


@dataclass(frozen=True)
class ScanResult:
    asset: AssetInfo
    signal: OptionSignal


def filter_assets(assets: list[AssetInfo], *, min_payout: int, expiry_sec: int,
                  disabled: tuple[str, ...] | set[str] = (), only: list[int] | None = None,
                  signals: bool = False) -> list[AssetInfo]:
    """signals=True: official (non-OTC) pairs count too. The bot only trades OTC pairs, but a signal is opened by
    the user himself, so "not_otc" does not rule a pair out (open / payout / expiry are still checked below)."""
    out = []
    for a in assets:
        if only and a.asset_id not in only:
            continue
        tradable = a.tradable or (signals and getattr(a, "reason", None) == "not_otc")
        if str(a.asset_id) in disabled or not tradable or not a.open:
            continue
        if a.payout is None or a.payout < min_payout:
            continue
        if not a.min_expiry <= expiry_sec <= a.max_expiry:
            continue
        out.append(a)
    return sorted(out, key=lambda a: (-(a.payout or 0), a.asset_id))


class AssetScanner:
    def __init__(self, depth: int = 10) -> None:
        self.depth = depth

    async def analyze(self, adapter: BrokerAdapter, asset: AssetInfo, expiry_sec: int,
                      now_ms: int) -> OptionSignal | NoSignal:
        htf = await adapter.candles(asset.asset_id, "1m", HTF_LIMIT)
        ltf = await adapter.candles(asset.asset_id, "5s", LTF_LIMIT)
        return analyze_option(asset.symbol, htf, ltf, expiry_sec, now_ms)

    async def best(self, adapter: BrokerAdapter, candidates: list[AssetInfo], expiry_sec: int,
                   now_ms: int) -> tuple[ScanResult | None, dict[str, list[str]], int]:
        """(best signal or None, reasons per symbol without a signal, number of data errors)."""
        if not candidates:
            return None, {}, 0
        top = candidates[0].payout or 0
        pool = [a for a in candidates if (a.payout or 0) >= top - 6][: self.depth]
        results = await asyncio.gather(*(self.analyze(adapter, a, expiry_sec, now_ms) for a in pool),
                                       return_exceptions=True)
        best: ScanResult | None = None
        best_rank = -1.0
        reasons: dict[str, list[str]] = {}
        errors = 0
        for a, res in zip(pool, results):
            if isinstance(res, BrokerError):
                errors += 1
                reasons[a.symbol] = [f"Котировки недоступны: {res}"]
                continue
            if isinstance(res, BaseException):
                raise res
            if isinstance(res, NoSignal):
                reasons[a.symbol] = res.reasons
                continue
            rank = res.strength + 0.5 * ((a.payout or 0) - top)   # a 2-point lower payout costs 1 strength point
            if rank > best_rank:
                best, best_rank = ScanResult(a, res), rank
        if best is None:
            log.info("scan without signal: %s", {k: v[0] for k, v in reasons.items()})
        return best, reasons, errors
