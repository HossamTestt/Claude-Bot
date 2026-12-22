"""Service container: builds integrations and agents from settings."""
from __future__ import annotations

from dataclasses import dataclass

from app.agents.analyst import AnalystAgent
from app.agents.executor import ExecutorAgent
from app.agents.filter import FilterAgent
from app.agents.logger import LoggerAgent
from app.agents.risk import RiskManager
from app.agents.scout import ScoutAgent
from app.engine.discovery import DiscoveryQueue
from app.config import Settings
from app.db.session import Database
from app.engine.brokers import PaperBroker
from app.engine.config_store import ConfigStore
from app.engine.funds import FundsManager
from app.engine.presets import PresetFile
from app.engine.safety import SafetyGate
from app.integrations.dexscreener import DexScreenerClient
from app.integrations.geckoterminal import GeckoTerminalClient
from app.integrations.http import HealthRegistry, HttpClient
from app.integrations.jito import JitoClient
from app.integrations.jupiter import JupiterClient
from app.integrations.pumpfun import PumpFunChain
from app.integrations.pumpportal import PumpPortalClient
from app.integrations.rugcheck import RugCheckClient
from app.integrations.solana_rpc import SolanaRpc
from app.engine.chain_discovery import ChainEventStore
from app.engine.discovery_health import DiscoveryHealth
from app.integrations.solana_logs import LogsSubscriber


@dataclass
class Services:
    settings: Settings
    db: Database
    health: HealthRegistry
    config: ConfigStore
    dex: DexScreenerClient
    gecko: GeckoTerminalClient
    pumpportal: PumpPortalClient
    rugcheck: RugCheckClient
    jupiter: JupiterClient
    rpc: SolanaRpc
    logger: LoggerAgent
    scout: ScoutAgent
    filter: FilterAgent
    analyst: AnalystAgent
    risk: RiskManager
    executor: ExecutorAgent
    paper_broker: PaperBroker
    http_clients: list[HttpClient]
    jito: JitoClient | None = None
    pumpfun: PumpFunChain | None = None
    funds: FundsManager | None = None
    discovery_health: DiscoveryHealth | None = None
    chain_events: ChainEventStore | None = None
    chain_logs: LogsSubscriber | None = None

    def __post_init__(self) -> None:
        self.presets = PresetFile(self.settings.presets_file)
        self.safety = SafetyGate(self)  # every buy goes through it (Supervisor._execute_entry)

    async def aclose(self) -> None:
        await self.pumpportal.stop()
        if self.chain_logs is not None:
            await self.chain_logs.stop()
        for c in self.http_clients:
            await c.aclose()


def build_services(settings: Settings, db: Database | None = None, transport=None) -> Services:  # noqa: ANN001
    db = db or Database(settings.database_url)
    health = HealthRegistry()
    dex_http = HttpClient("dexscreener", settings.dexscreener_base_url, health.get("dexscreener"), rate_per_sec=4, transport=transport)
    gecko_http = HttpClient("geckoterminal", settings.geckoterminal_base_url, health.get("geckoterminal"), rate_per_sec=0.4, max_retries=1, transport=transport)
    rug_http = HttpClient("rugcheck", settings.rugcheck_base_url, health.get("rugcheck"), rate_per_sec=2, transport=transport)
    jup_headers = {"x-api-key": settings.jupiter_api_key.get_secret_value()} if settings.jupiter_api_key.get_secret_value() else None
    jup_http = HttpClient("jupiter", settings.jupiter_base_url, health.get("jupiter"), rate_per_sec=1.5, headers=jup_headers, transport=transport)
    rpc_https = [
        HttpClient(f"solana_rpc#{i}", url, health.get("solana_rpc"), rate_per_sec=4, max_retries=1, transport=transport)
        for i, url in enumerate(settings.rpc_url_list)
    ]
    # no retries here: the broker sends the same signed transaction again by itself, which can never execute twice
    jito_http = HttpClient("jito", settings.jito_url, health.get("jito"), rate_per_sec=1, timeout=8, max_retries=0, transport=transport)
    advisor = None
    ai = health.get("claude_advisor", requires_credentials=True)
    ai.configured = settings.ai_advisor_enabled
    ai.status = "UNKNOWN" if settings.ai_advisor_enabled else "UNCONFIGURED"
    if settings.ai_advisor_enabled:
        from app.integrations.claude_advisor import ClaudeAdvisor

        advisor = _TrackedAdvisor(ClaudeAdvisor(settings.ai_advisor_model), ai)
    wallet_h = health.get("trading_wallet", requires_credentials=True)
    wallet_h.configured = bool(settings.wallet_keypair_path)
    wallet_h.status = "UNKNOWN" if wallet_h.configured else "UNCONFIGURED"

    logger = LoggerAgent(db)
    dex = DexScreenerClient(dex_http)
    gecko = GeckoTerminalClient(gecko_http)
    pumpportal = PumpPortalClient(health.get("pumpportal"), ws_url=settings.pumpportal_ws_url)
    rug = RugCheckClient(rug_http)
    jup = JupiterClient(jup_http)
    rpc = SolanaRpc(rpc_https)
    config = ConfigStore(db)
    dhealth = DiscoveryHealth(alert_after_seconds=settings.discovery_alert_after_seconds)
    pumpportal.source = dhealth.source("pumpportal", "websocket", "PumpPortal WebSocket: Pump.fun creations and migrations")
    queue = DiscoveryQueue(db)
    chain_events = ChainEventStore(db, rpc, queue, dhealth, rps=settings.chain_resolver_rps)
    chain_logs = LogsSubscriber(settings.ws_url, dhealth, chain_events.record) if settings.chain_discovery_enabled else None
    return Services(
        settings=settings, db=db, health=health, config=config, dex=dex, gecko=gecko, pumpportal=pumpportal, rugcheck=rug, jupiter=jup, rpc=rpc,
        logger=logger, scout=ScoutAgent(dex, logger, pumpportal=pumpportal, gecko=gecko, queue=queue, health=dhealth), filter=FilterAgent(rug, rpc, logger), analyst=AnalystAgent(advisor, logger),
        risk=RiskManager(logger), executor=ExecutorAgent(db, logger), paper_broker=PaperBroker(jup),
        http_clients=[dex_http, gecko_http, rug_http, jup_http, jito_http, *rpc_https], jito=JitoClient(jito_http), pumpfun=PumpFunChain(rpc),
        funds=FundsManager(settings, db, rpc, logger, config),
        discovery_health=dhealth, chain_events=chain_events, chain_logs=chain_logs,
    )


class _TrackedAdvisor:
    """Wraps the advisor to record integration health."""

    def __init__(self, inner, health) -> None:  # noqa: ANN001
        self.inner = inner
        self.health = health

    async def review(self, facts: dict) -> dict:
        import time

        t0 = time.monotonic()
        res = await self.inner.review(facts)
        if res.get("status") == "ok":
            self.health.ok(int((time.monotonic() - t0) * 1000))
        else:
            self.health.fail(str(res.get("error")))
        return res
