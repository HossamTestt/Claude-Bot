"""Unit tests for PumpPortal WebSocket client and Scout integration."""
from __future__ import annotations

import pytest

from app.agents.scout import ScoutAgent
from app.integrations.http import HealthRegistry
from app.integrations.pumpportal import PumpPortalClient, parse_pumpportal_event
from app.schemas.config import TradingConfig


def test_parse_pumpportal_events() -> None:
    create_ev = parse_pumpportal_event({
        "signature": "sig1",
        "mint": "MintPump11111111111111111111111111111111111",
        "traderPublicKey": "Trader1",
        "txType": "create",
        "initialBuy": 1000000,
        "solAmount": 1.5,
        "marketCapSol": 32.4,
        "name": "PumpTest",
        "symbol": "PTST",
        "pool": "pump",
    })
    assert create_ev is not None
    assert create_ev["tx_type"] == "create"
    assert create_ev["source"] == "pumpportal_create"
    assert create_ev["symbol"] == "PTST"
    assert create_ev["market_cap_sol"] == 32.4

    mig_ev = parse_pumpportal_event({
        "mint": "MintMig111111111111111111111111111111111111",
        "txType": "migrate",
        "pool": "raydium",
    })
    assert mig_ev is not None
    assert mig_ev["tx_type"] == "migrate"
    assert mig_ev["source"] == "pumpportal_migrate"

    assert parse_pumpportal_event({"message": "Subscribed"}) is None


def test_pumpportal_ring_buffer_and_dedup() -> None:
    client = PumpPortalClient(HealthRegistry().get("pumpportal"), max_events=5)
    client.ingest_payload({"mint": "M1", "symbol": "A", "txType": "create"})
    client.ingest_payload({"mint": "M2", "symbol": "B", "txType": "migrate"})
    client.ingest_payload({"mint": "M1", "symbol": "A", "txType": "create"})

    events = client.recent_events()
    assert len(events) == 3
    assert events[0]["mint"] == "M1"
    mints = client.recent_mints()
    assert mints == [("M1", "pumpportal_create"), ("M2", "pumpportal_migrate")]


@pytest.mark.asyncio
async def test_scout_merges_pumpportal_mints() -> None:
    class FakeDex:
        async def latest_solana_mints(self):
            return [("DexMint1", "dexscreener_profiles")]

        async def pairs_for_mints(self, mints: list[str]):
            return {
                m: {
                    "baseToken": {"symbol": m[:4], "name": m},
                    "quoteToken": {"symbol": "SOL"},
                    "priceUsd": "0.001",
                    "liquidity": {"usd": 20000},
                    "volume": {"h1": 5000},
                    "txns": {"m5": {"buys": 1, "sells": 0}},
                }
                for m in mints
            }

    pp = PumpPortalClient(HealthRegistry().get("pumpportal"))
    pp.ingest_payload({"mint": "PumpCreate1", "symbol": "CRE", "txType": "create"})
    pp.ingest_payload({"mint": "PumpMigrate1", "symbol": "MIG", "txType": "migrate"})

    scout = ScoutAgent(FakeDex(), pumpportal=pp)  # type: ignore[arg-type]
    # Default: graduated_only=True -> only migrated Pump.fun movers + DexScreener
    cands = await scout.scan(TradingConfig(), skip_mints=set())
    by_mint = {c.mint: c for c in cands}
    assert set(by_mint) == {"DexMint1", "PumpMigrate1"}
    assert by_mint["PumpMigrate1"].discovery_source == "pumpportal_migrate"

    # With pump_graduated_only=False -> creations are also included
    cands_all = await scout.scan(TradingConfig(pump_graduated_only=False), skip_mints=set())
    assert {c.mint for c in cands_all} == {"DexMint1", "PumpCreate1", "PumpMigrate1"}
