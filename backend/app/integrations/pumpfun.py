"""Pump.fun bonding-curve data read directly from Solana (no DexScreener dependency).

Facts used (pump-fun/pump-public-docs, read 2026-12-18):
- Pump program id 6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P; PumpSwap program id pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA.
- Bonding-curve PDA seeds ["bonding-curve", mint].
- BondingCurve account (after the 8-byte Anchor discriminator): virtual_token_reserves u64, virtual_sol_reserves u64,
  real_token_reserves u64, real_sol_reserves u64, token_total_supply u64, complete bool, then creator pubkey
  (an appended field: absent on old accounts, read as unknown).
- `complete` becomes true when real_token_reserves reaches 0; the token then migrates to PumpSwap.
- Initial real token reserves in the documented Global example: 793_100_000_000_000 (raw, 6 decimals).
- Bonding-curve protocol fee: 100 bps in the documented Global example. The creator fee rate is NOT documented in the pages
  read, so the curve fee used for cost estimates is a configurable assumption (TradingConfig.early_curve_fee_bps).

Trade activity is reconstructed from the curve account's recent transactions: the curve's lamport balance goes UP on a
buy and DOWN on a sell. Nothing is estimated when data is missing: missing values stay None and the caller rejects.
"""
from __future__ import annotations

import base64
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from solders.pubkey import Pubkey

from app.integrations.solana_rpc import SolanaRpc

PUMP_PROGRAM_ID = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPSWAP_PROGRAM_ID = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
INITIAL_REAL_TOKEN_RESERVES = 793_100_000_000_000
TOKEN_DECIMALS = 6
LAMPORTS = 1_000_000_000
_CURVE_FMT = struct.Struct("<QQQQQ?")
_ZERO_KEY = "11111111111111111111111111111111"


def bonding_curve_address(mint: str) -> str:
    pda, _ = Pubkey.find_program_address([b"bonding-curve", bytes(Pubkey.from_string(mint))], Pubkey.from_string(PUMP_PROGRAM_ID))
    return str(pda)


@dataclass(frozen=True)
class BondingCurve:
    address: str
    virtual_token_reserves: int
    virtual_sol_reserves: int
    real_token_reserves: int
    real_sol_reserves: int
    token_total_supply: int
    complete: bool
    creator: str | None = None

    @property
    def price_sol(self) -> float | None:
        """SOL per whole token (6 decimals) from the virtual reserves."""
        if self.virtual_token_reserves <= 0:
            return None
        return (self.virtual_sol_reserves / LAMPORTS) / (self.virtual_token_reserves / 10**TOKEN_DECIMALS)

    @property
    def progress_pct(self) -> float:
        sold = INITIAL_REAL_TOKEN_RESERVES - self.real_token_reserves
        return max(0.0, min(100.0, sold / INITIAL_REAL_TOKEN_RESERVES * 100))

    @property
    def real_sol(self) -> float:
        return self.real_sol_reserves / LAMPORTS

    def tokens_for_sol(self, sol_in: float, fee_bps: int) -> int:
        """Raw tokens a buy of `sol_in` SOL receives (constant product on virtual reserves, fee taken from the input)."""
        x = int(sol_in * LAMPORTS * (1 - fee_bps / 10_000))
        if x <= 0:
            return 0
        out = self.virtual_token_reserves * x // (self.virtual_sol_reserves + x)
        return min(out, self.real_token_reserves)

    def sol_for_tokens(self, tokens_raw: int, fee_bps: int, after_buy_of: tuple[int, int] | None = None) -> float:
        """SOL received for selling `tokens_raw`, net of fee, capped by the real SOL the curve holds.

        after_buy_of=(sol_in_lamports_net, tokens_out) evaluates the sell on the reserves right after our own buy."""
        vs, vt, rs = self.virtual_sol_reserves, self.virtual_token_reserves, self.real_sol_reserves
        if after_buy_of is not None:
            vs, vt, rs = vs + after_buy_of[0], vt - after_buy_of[1], rs + after_buy_of[0]
        if tokens_raw <= 0 or vt <= 0:
            return 0.0
        gross = vs * tokens_raw // (vt + tokens_raw)
        gross = min(gross, rs)
        return gross * (1 - fee_bps / 10_000) / LAMPORTS

    def roundtrip_cost_pct(self, sol_in: float, fee_bps: int) -> float | None:
        """% lost by buying `sol_in` SOL worth and selling it straight back (fees + curve impact). None if not executable."""
        tokens = self.tokens_for_sol(sol_in, fee_bps)
        if tokens <= 0 or sol_in <= 0:
            return None
        net_in = int(sol_in * LAMPORTS * (1 - fee_bps / 10_000))
        back = self.sol_for_tokens(tokens, fee_bps, after_buy_of=(net_in, tokens))
        if back <= 0:
            return None
        return (1 - back / sol_in) * 100


def decode_bonding_curve(address: str, data: bytes) -> BondingCurve | None:
    if len(data) < 8 + _CURVE_FMT.size:
        return None
    vt, vs, rt, rs, supply, complete = _CURVE_FMT.unpack_from(data, 8)
    creator = None
    off = 8 + _CURVE_FMT.size
    if len(data) >= off + 32:
        key = str(Pubkey.from_bytes(data[off:off + 32]))
        creator = None if key == _ZERO_KEY else key
    return BondingCurve(address, vt, vs, rt, rs, supply, bool(complete), creator)


@dataclass
class LaunchFlow:
    """Trade activity reconstructed from the curve's recent transactions."""
    sampled: int = 0  # successful transactions parsed
    buys: int = 0
    sells: int = 0
    buy_sol: float = 0.0
    sell_sol: float = 0.0
    unique_buyers: int = 0
    unique_sellers: int = 0
    creator_sold: bool | None = None  # None = creator unknown
    top_buyer_volume_pct: float | None = None
    round_trip_wallet_pct: float | None = None
    bundle_buys: int | None = None  # None = sample does not reach the creation slot
    reaches_launch: bool = False
    first_block_time: int | None = None
    last_block_time: int | None = None

    @property
    def txns(self) -> int:
        return self.buys + self.sells


@dataclass
class HolderStats:
    top10_pct: float
    top1_pct: float
    creator_pct: float | None
    accounts_seen: int


@dataclass
class LaunchObservation:
    mint: str
    curve: BondingCurve
    flow: LaunchFlow | None
    holders: HolderStats | None
    creator: str | None
    age_minutes: float | None
    momentum_pct: float | None  # curve price change across the observation window
    observed_seconds: float
    sol_price_usd: float
    errors: list[str] = field(default_factory=list)
    activity_checked: bool = True  # False = the cheap curve checks already failed, trades/holders were not fetched

    @property
    def price_usd(self) -> float | None:
        p = self.curve.price_sol
        return p * self.sol_price_usd if p else None


def flow_from_transactions(txs: list[dict[str, Any]], curve: str, creator: str | None, reaches_launch: bool) -> LaunchFlow:
    """Classify each transaction by the curve's lamport delta (+ buy / - sell); trader = fee payer."""
    flow = LaunchFlow(reaches_launch=reaches_launch)
    buy_vol: dict[str, float] = defaultdict(float)
    sellers: set[str] = set()
    first_slot: int | None = None
    slot_buys: list[tuple[int, str]] = []
    for tx in txs:
        meta = tx.get("meta") or {}
        if meta.get("err") is not None:
            continue
        keys = [k["pubkey"] if isinstance(k, dict) else k for k in ((tx.get("transaction") or {}).get("message") or {}).get("accountKeys") or []]
        if curve not in keys or not keys:
            continue
        i = keys.index(curve)
        pre, post = meta.get("preBalances") or [], meta.get("postBalances") or []
        if i >= len(pre) or i >= len(post):
            continue
        delta = (post[i] - pre[i]) / LAMPORTS
        trader = keys[0]
        slot = tx.get("slot")
        bt = tx.get("blockTime")
        flow.sampled += 1
        if bt is not None:
            flow.first_block_time = bt if flow.first_block_time is None else min(flow.first_block_time, bt)
            flow.last_block_time = bt if flow.last_block_time is None else max(flow.last_block_time, bt)
        if isinstance(slot, int):
            first_slot = slot if first_slot is None else min(first_slot, slot)
        if delta > 0:
            flow.buys += 1
            flow.buy_sol += delta
            buy_vol[trader] += delta
            if isinstance(slot, int):
                slot_buys.append((slot, trader))
        elif delta < 0:
            flow.sells += 1
            flow.sell_sol += -delta
            sellers.add(trader)
    flow.unique_buyers = len(buy_vol)
    flow.unique_sellers = len(sellers)
    if creator:
        flow.creator_sold = creator in sellers
    if flow.buy_sol > 0:
        flow.top_buyer_volume_pct = max(buy_vol.values()) / flow.buy_sol * 100
    traders = set(buy_vol) | sellers
    if traders:
        flow.round_trip_wallet_pct = len(set(buy_vol) & sellers) / len(traders) * 100
    if reaches_launch and first_slot is not None:
        flow.bundle_buys = sum(1 for s, w in slot_buys if s == first_slot and w != creator)
    return flow


class PumpFunChain:
    """On-chain reads for bonding-curve tokens through the configured Solana RPC endpoints."""

    def __init__(self, rpc: SolanaRpc) -> None:
        self.rpc = rpc

    async def curve(self, mint: str) -> BondingCurve | None:
        addr = bonding_curve_address(mint)
        res = await self.rpc.call("getAccountInfo", [addr, {"encoding": "base64", "commitment": "confirmed"}])
        val = (res or {}).get("value")
        if not val:
            return None
        if val.get("owner") not in (None, PUMP_PROGRAM_ID):
            return None
        raw = val.get("data")
        if not isinstance(raw, list) or not raw:
            return None
        return decode_bonding_curve(addr, base64.b64decode(raw[0]))

    async def flow(self, curve: BondingCurve, creator: str | None, sample: int) -> LaunchFlow:
        sigs = await self.rpc.call("getSignaturesForAddress", [curve.address, {"limit": sample, "commitment": "confirmed"}]) or []
        txs: list[dict[str, Any]] = []
        for s in sigs:
            if s.get("err") is not None:
                continue
            tx = await self.rpc.get_transaction(s["signature"])
            if tx:
                tx.setdefault("slot", s.get("slot"))
                txs.append(tx)
        # fewer signatures than asked for = we saw the curve's whole history, back to the creation slot
        return flow_from_transactions(txs, curve.address, creator, reaches_launch=len(sigs) < sample)

    async def holders(self, mint: str, curve: BondingCurve, creator: str | None) -> HolderStats | None:
        res = await self.rpc.call("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}])
        accts = (res or {}).get("value") or []
        if not accts or curve.token_total_supply <= 0:
            return None
        addrs = [a["address"] for a in accts]
        info = await self.rpc.call("getMultipleAccounts", [addrs, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        owners: list[str | None] = []
        for v in (info or {}).get("value") or []:
            parsed = ((v or {}).get("data") or {}).get("parsed") if isinstance((v or {}).get("data"), dict) else None
            owners.append(((parsed or {}).get("info") or {}).get("owner"))
        if len(owners) != len(accts):
            return None
        held: list[float] = []
        creator_amt = 0
        for a, owner in zip(accts, owners, strict=True):
            if owner is None:
                return None  # cannot tell a wallet from the curve's own account: don't guess
            if owner == curve.address:
                continue
            amt = int(a["amount"])
            held.append(amt / curve.token_total_supply * 100)
            if creator and owner == creator:
                creator_amt += amt
        held.sort(reverse=True)
        return HolderStats(top10_pct=sum(held[:10]), top1_pct=held[0] if held else 0.0,
                           creator_pct=(creator_amt / curve.token_total_supply * 100) if creator else None,
                           accounts_seen=len(held))
