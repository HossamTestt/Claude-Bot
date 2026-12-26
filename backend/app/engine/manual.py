"""Manual coin check and buy (Telegram: send a contract address, read the verdict, tap to buy).

The check runs the same rules the bot uses on its own: on-chain rules for a coin still on the Pump.fun bonding curve, DEX
rules for everything else. The result is advice. Only the facts that make a coin impossible to exit (mint or freeze
authority, transfer fee, restrictive Token-2022 extensions, a price that disagrees between sources) block a buy; a coin
that merely misses the bot's own entry rules can still be bought by an explicit tap.

A manual buy never enables LIVE: it executes through whichever broker the bot is already allowed to use (PAPER, or the
real one only if you authorized LIVE on the dashboard). It still honours the kill switch and the demo clock."""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.agents.risk import classify_dex_profile, dex_profile_filters, position_cap_usd
from app.db.models import (
    AnalysisResult,
    Opportunity,
    SecurityCheck,
    Token,
    TradeProposal,
)
from app.engine import lifecycle
from app.engine.launch import TrackedLaunch
from app.engine.lifecycle import State
from app.integrations.dexscreener import parse_pair
from app.schemas.agents import Candidate, SecurityReport
from app.schemas.config import SnipeProfile, Strategy, strategy_params

if TYPE_CHECKING:
    from app.agents.supervisor import Supervisor

FRESH_FOR = timedelta(minutes=10)
HARD_MARKERS = ("authority", "transfer fee", "restrictive", "disagrees", "curve read failed", "account not found")


@dataclass
class Analysis:
    mint: str
    symbol: str | None
    kind: str  # "CURVE" (still on the Pump.fun bonding curve) or "DEX"
    profile: SnipeProfile
    candidate: Candidate
    security: SecurityReport
    hard: list[str] = field(default_factory=list)  # reasons a buy is impossible
    soft: list[str] = field(default_factory=list)  # bot entry rules this coin does not meet
    summary: str = ""
    score: float | None = None
    at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def can_buy(self) -> bool:
        return not self.hard

    @property
    def sec_holders(self) -> int | None:
        return self.security.holder_count

    @property
    def fresh(self) -> bool:
        return datetime.now(UTC) - self.at < FRESH_FOR


def _split(issues: list[str]) -> tuple[list[str], list[str]]:
    hard = [i for i in issues if any(m in i.lower() for m in HARD_MARKERS)]
    return hard, [i for i in issues if i not in hard]


def _facts_hard(sec: SecurityReport) -> list[str]:
    f = sec.verified_facts or {}
    out: list[str] = []
    if "freeze_authority" not in f or f.get("freeze_authority"):
        out.append("freeze authority active or unverified")
    if "mint_authority" not in f or f.get("mint_authority"):
        out.append("mint authority active or unverified")
    if (f.get("transfer_fee_pct") or 0) > 0:
        out.append(f"transfer fee {f['transfer_fee_pct']}%")
    if f.get("restrictive_extensions"):
        out.append(f"restrictive Token-2022 extensions: {', '.join(f['restrictive_extensions'])}")
    return out


async def default_size_usd(sup: Supervisor, profile: SnipeProfile) -> float:
    broker = sup.execution_broker()
    pf, _ = await sup._portfolio(broker.mode if broker else sup.cfg.mode.value)
    sp = strategy_params(sup.cfg, Strategy.SNIPE, profile)
    return max(1.0, position_cap_usd(pf, sp, sup.cfg) or 0.0)


async def analyze_mint(sup: Supervisor, mint: str) -> Analysis:
    from solders.pubkey import Pubkey

    try:
        Pubkey.from_string(mint)
    except ValueError as e:
        raise ValueError("ده مش عنوان عملة سولانا صحيح.") from e
    cfg = sup.cfg
    chain = sup.svc.pumpfun
    curve = None
    if chain is not None:
        try:
            curve = await chain.curve(mint)
        except Exception:
            curve = None
    if curve is not None and curve.price_sol is not None and not curve.complete:
        size = await default_size_usd(sup, SnipeProfile.PUMP_FUN_EARLY_LAUNCH)
        known = sup.launches.launches.get(mint)
        t = TrackedLaunch(mint=mint, symbol=known.symbol if known else None, name=known.name if known else None,
                          creator_hint=known.creator_hint if known else None, seen_at=known.seen_at if known else datetime.now(UTC),
                          snapshot_price_sol=known.snapshot_price_sol if known else None,
                          snapshot_at=known.snapshot_at if known else None, pinned=True)  # pinned: no age / market-cap floor
        issues, summary, c, sec = await sup._launch_issues(t, size)
        if c is None or sec is None:
            raise ValueError("مقدرتش أقرا بيانات العملة من السلسلة: " + "; ".join(issues[:2]))
        hard, soft = _split(issues)
        ana = await sup.svc.analyst.analyse(c, sec, cfg, [])
        return Analysis(mint, c.symbol, "CURVE", SnipeProfile.PUMP_FUN_EARLY_LAUNCH, c, sec, hard, soft, summary, ana.score)

    pairs = await sup.svc.dex.pairs_for_mints([mint])
    pair = pairs.get(mint)
    md = parse_pair(pair, datetime.now(UTC)) if pair else None
    if pair is None or md is None or md.price_usd is None:
        raise ValueError("مش لاقي العملة دي في السوق (لا على الـ bonding curve ولا في أي pool). اتأكد من العنوان.")
    base = pair.get("baseToken") or {}
    c = Candidate(mint=mint, symbol=base.get("symbol"), name=base.get("name"), discovery_source="manual", market=md, signals=[])
    sec = await sup.svc.filter.check(c, cfg.filters)
    profile, why = classify_dex_profile(c, cfg, pinned=True)
    soft = dex_profile_filters(profile, c, sec, cfg, pinned=True) if profile else [f"no SNIPE profile: {why}"]
    soft = [*sec.reasons[:3], *soft] if sec.verdict.value != "PASS" else soft
    ana = await sup.svc.analyst.analyse(c, sec, cfg, [])
    return Analysis(mint, c.symbol, "DEX", profile or SnipeProfile.DEX_SCALPING, c, sec, _facts_hard(sec), list(dict.fromkeys(soft)),
                    "", ana.score)


def _money(v: float | None) -> str:
    if v is None:
        return "?"
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            return f"${v / div:.3g}{unit}"
    return f"${v:,.0f}"


def _chg(v: float | None) -> str:
    return "?" if v is None else f"{'🟢' if v >= 0 else '🔴'}{v:+.1f}%"


def _age(minutes: float | None) -> str:
    if minutes is None:
        return "?"
    if minutes < 60:
        return f"{minutes:.0f} د"
    if minutes < 48 * 60:
        return f"{minutes / 60:.1f} س"
    return f"{minutes / 1440:.0f} يوم"


def _flag(f: dict[str, Any], key: str) -> str:
    if key not in f:
        return "❓ مش معروف"
    return "⛔ مفتوح" if f.get(key) else "✅ مقفول"


def _social_label(url: str) -> str:
    u = url.lower()
    if "x.com/" in u or "twitter.com/" in u:
        return "X"
    if "t.me/" in u or "telegram." in u:
        return "Telegram"
    if "discord" in u:
        return "Discord"
    return "Website"


def describe(a: Analysis, size_usd: float) -> str:
    """The coin card, like the scanner bots show it: market, trading, holders, contract safety, socials, links."""
    c, m, f = a.candidate, a.candidate.market, a.security.verified_facts or {}
    e = html.escape
    where = "على الـ bonding curve (Pump.fun)" if a.kind == "CURVE" else f"على DEX ({e(m.dex_id or '?')})"
    title = f"{e(c.name)} ({e(a.symbol)})" if c.name and a.symbol and c.name != a.symbol else e(a.symbol or a.mint[:8])
    lines = [f"🔎 <b>{title}</b> · {where}", f"<code>{e(a.mint)}</code>", ""]
    lines.append(f"💵 السعر: ${m.price_usd:.8g} · 📊 الماركت كاب: {_money(m.market_cap_usd or m.fdv_usd)}" if m.price_usd
                 else f"📊 الماركت كاب: {_money(m.market_cap_usd or m.fdv_usd)}")
    lines.append(f"💧 السيولة: {_money(m.liquidity_usd)} · ⏳ العمر: {_age(c.age_minutes)}")
    lines.append(f"📈 التغير: 5د {_chg(m.price_change_m5)} · 1س {_chg(m.price_change_h1)} · 24س {_chg(m.price_change_h24)}")
    if m.volume_h1 is not None or m.volume_h24 is not None:
        lines.append(f"🔁 حجم التداول: 1س {_money(m.volume_h1)} · 24س {_money(m.volume_h24)}")
    if m.buys_h1 is not None and m.sells_h1 is not None:
        lines.append(f"🛒 شرا / بيع (1س): {m.buys_h1} / {m.sells_h1}" + (f" · 5د: {m.buys_m5} / {m.sells_m5}" if m.buys_m5 is not None else ""))
    holders = [f"👥 Holders: {a.sec_holders:,}" if a.sec_holders is not None else "👥 Holders: ?"]
    top10 = f.get("top10_holder_pct_ex_pools", a.security.top10_holder_pct)
    if top10 is not None:
        holders.append(f"Top 10: {top10:.1f}%")
    if f.get("creator_hold_pct") is not None:
        holders.append(f"المطوّر: {f['creator_hold_pct']:.1f}%")
    lines.append(" · ".join(holders))
    safety = [f"Mint: {_flag(f, 'mint_authority')}", f"Freeze: {_flag(f, 'freeze_authority')}"]
    if f.get("lp_locked_or_burnt_pct") is not None and a.kind != "CURVE":
        safety.append(f"LP محروق/مقفول: {f['lp_locked_or_burnt_pct']:.0f}%")
    lines.append("🔐 " + " · ".join(safety))
    if (f.get("transfer_fee_pct") or 0) > 0:
        lines.append(f"💸 ضريبة: {f['transfer_fee_pct']}%")
    if f.get("rugcheck_rugged"):
        lines.append("☠️ RugCheck بيقول إنها اتسرقت")
    if m.socials:
        lines.append("🌐 " + " · ".join(f'<a href="{e(u, quote=True)}">{_social_label(u)}</a>' for u in m.socials))
    else:
        lines.append("🌐 مفيش سوشيال ميديا")
    links = [f'<a href="https://dexscreener.com/solana/{a.mint}">DexScreener</a>', f'<a href="https://solscan.io/token/{a.mint}">Solscan</a>',
             f'<a href="https://birdeye.so/token/{a.mint}?chain=solana">Birdeye</a>']
    if a.kind == "CURVE" or (m.dex_id or "").lower() in ("pumpfun", "pumpswap"):
        links.append(f'<a href="https://pump.fun/coin/{a.mint}">Pump.fun</a>')
    lines.append("🔗 " + " · ".join(links))
    if a.score is not None:
        lines.append(f"🧮 سكور التحليل: {a.score:.0f}/100")
    if a.summary:
        lines.append(e(a.summary[:300]))
    if a.hard:
        lines.append("\n⛔ <b>مينفعش تتشترى</b> (مش هتقدر تخرج منها):\n" + "\n".join(f"• {e(x)}" for x in a.hard[:5]))
    elif a.soft:
        lines.append("\n⚠️ <b>مش مطابقة لقواعد البوت</b> (تقدر تشتري على مسؤوليتك):\n" + "\n".join(f"• {e(x)}" for x in a.soft[:6]))
    else:
        lines.append("\n✅ عدّت كل قواعد البوت.")
    lines.append(f"\nحجم الشراء الافتراضي: ${size_usd:,.2f}")
    return "\n".join(lines)


def manual_limit_issue(sup: Supervisor, a: Analysis, size_usd: float, pf: Any) -> str | None:
    """The risk limits a manual buy must respect. A manual buy waives the profile's entry rules (the user's own pick),
    and the size the user typed (only the cash check in manual_buy limits it), never the position, daily-trade or breaker
    limits. Returns the reason to refuse, or None."""
    cfg = sup.cfg
    sp = strategy_params(cfg, Strategy.SNIPE, a.profile)
    prof = a.profile.value
    breaker = sup.svc.risk.check_circuit_breakers(pf, cfg)
    if breaker:
        return f"التداول متوقف بسبب حد المخاطرة: {breaker}"
    if a.mint in pf.held_mints:
        return "عندك صفقة مفتوحة على العملة دي بالفعل."
    if pf.open_positions >= int(sp["max_open_positions"]):
        return f"وصلت لأقصى عدد صفقات مفتوحة ({int(sp['max_open_positions'])})."
    prof_cap = cfg.snipe_profile_max_open.get(prof)
    if prof_cap is not None and pf.profile_open.get(prof, 0) >= prof_cap:
        return f"وصلت لأقصى عدد صفقات مفتوحة لـ {prof} ({prof_cap})."
    if pf.trades_today >= cfg.max_daily_trades:
        return f"وصلت لحد الصفقات اليومي ({cfg.max_daily_trades})."
    return None


async def manual_buy(sup: Supervisor, a: Analysis, size_usd: float, by: str = "TELEGRAM") -> dict[str, Any]:
    """Open a position on an analysed coin. Raises ValueError with a plain reason when it must not happen."""
    cfg = sup.cfg
    if a.hard:
        raise ValueError("العملة دي مينفعش تتشترى: " + "; ".join(a.hard[:2]))
    if not a.fresh:
        raise ValueError("التحليل قديم (أكتر من 10 دقايق). ابعت العنوان تاني.")
    if sup.svc.risk.halted:
        raise ValueError(f"التداول متوقف: {sup.svc.risk.halt_reason}")
    broker = sup.execution_broker()
    if broker is None:
        raise ValueError("مفيش broker مسموح دلوقتي (LIVE مش متفعّل من الداشبورد).")
    if broker.mode == "PAPER" and sup.demo_time_up():
        raise ValueError("وقت الديمو خلص.")
    pf, _ = await sup._portfolio(broker.mode)
    if not 1.0 <= size_usd:
        raise ValueError("أقل مبلغ 1 دولار.")
    if size_usd > pf.cash_usd:
        raise ValueError(f"الكاش المتاح ${pf.cash_usd:,.2f} بس.")
    limit = manual_limit_issue(sup, a, size_usd, pf)
    if limit:
        raise ValueError(limit)
    async with sup.svc.db.session() as s:
        tok = (await s.execute(select(Token).where(Token.mint == a.mint))).scalars().first()
        if tok is not None:
            pending = (await s.execute(select(TradeProposal.id).where(TradeProposal.token_id == tok.id, TradeProposal.status == "PENDING"))).first()
            if pending:
                raise ValueError("فيه طلب تنفيذ معلّق على العملة دي. استنى لحظة.")

    token_id, snap_id, opp_id = await sup._persist_candidate(a.candidate)
    sec = a.security
    ana = await sup.svc.analyst.analyse(a.candidate, sec, cfg, [])  # before the session: it records an agent run on its own connection
    async with sup.svc.db.session() as s:
        chk = SecurityCheck(token_id=token_id, verdict=sec.verdict.value, reasons=sec.reasons, risk_indicators=sec.risk_indicators,
                            verified_facts=sec.verified_facts, unavailable=sec.unavailable, sources=sec.sources)
        s.add(chk)
        await s.flush()
        tok = await s.get(Token, token_id)
        if tok is not None and sec.verified_facts.get("decimals") is not None:
            tok.decimals = int(sec.verified_facts["decimals"])
        opp = await s.get(Opportunity, opp_id)
        opp.security_check_id = chk.id
        await lifecycle.transition(s, opp, State.FILTER_PASSED, "MANUAL", {"manual": True, "soft_issues": a.soft[:8]})
        ar = AnalysisResult(token_id=token_id, snapshot_id=snap_id, score=ana.score, tier=ana.tier.value, confidence=ana.confidence,
                            factors={f.name: f.model_dump() for f in ana.factors}, explanation=ana.explanation, warnings=ana.warnings,
                            ai_review=ana.ai_review)
        s.add(ar)
        await s.flush()
        opp.analysis_id, opp.score, opp.tier = ar.id, ana.score, ana.tier.value
        await lifecycle.transition(s, opp, State.ANALYZED, "MANUAL", {"score": ana.score})
        await lifecycle.transition(s, opp, State.OPPORTUNITY, "MANUAL", {"manual": True})
        await lifecycle.transition(s, opp, State.RISK_APPROVED, by, {"size_usd": size_usd, "manual": True})
        prop = TradeProposal(opportunity_id=opp_id, token_id=token_id, side="BUY", mode=broker.mode, size_usd=size_usd, reason="MANUAL_ENTRY",
                             status="PENDING", risk_decision={"strategy": Strategy.SNIPE.value, "profile": a.profile.value, "manual": True,
                                                              "status": "APPROVED", "size_usd": size_usd})
        s.add(prop)
        await s.flush()
        prop_id = prop.id
    sup._entry_reason[a.mint] = "شراء يدوي من تيليجرام" + (f" · {a.summary[:120]}" if a.summary else "")
    await sup.svc.logger.log("INFO", "SUPERVISOR", "manual_buy", f"{a.symbol or a.mint[:8]}: manual buy ${size_usd:.2f} requested from Telegram",
                             {"mint": a.mint, "mode": broker.mode, "soft_issues": a.soft[:8]})
    ok = await sup._execute_entry(prop_id, a.candidate, by=by)
    return {"ok": ok, "mode": broker.mode, "size_usd": size_usd, "reasons": [] if ok else sup.safety_skips.get(a.mint, [])}
