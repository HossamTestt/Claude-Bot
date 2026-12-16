"""Paper broker round trip on a liquid token using REAL Jupiter quotes (simulated fills only)."""
import asyncio, sys
sys.path.insert(0, ".")
from app.config import get_settings
from app.services import build_services
from app.schemas.config import TradingConfig

BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"

async def main():
    svc = build_services(get_settings()); cfg = TradingConfig()
    sol = await svc.jupiter.sol_price()
    px = (await svc.jupiter.prices([BONK]))[BONK]
    mid, dec = float(px["usdPrice"]), int(px["decimals"])
    print(f"SOL=${sol:.4f} BONK mid=${mid:.10f} decimals={dec}")
    b = await svc.paper_broker.buy(BONK, dec, 50.0, mid, sol, cfg)
    print("BUY ok=%s qty=%s fill=$%.10f fee=$%.5f slip=$%.4f impact=%.3f%% sig=%s route=%s err=%s" % (b.ok, b.filled_out_raw, b.fill_price_usd or 0, b.fee_usd, b.slippage_cost_usd, b.price_impact_pct or 0, b.signature, (b.quote or {}).get("route"), b.error))
    s = await svc.paper_broker.sell(BONK, dec, b.filled_out_raw, mid, sol, cfg)
    print("SELL ok=%s gross=$%.4f fee=$%.5f err=%s" % (s.ok, s.notional_usd or 0, s.fee_usd, s.error))
    print("round-trip P&L $%.4f (fees+spread+modelled slippage)" % ((s.notional_usd or 0) - s.fee_usd - b.notional_usd - b.fee_usd))
    await svc.aclose()
asyncio.run(main())
