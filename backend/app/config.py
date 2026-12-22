"""Environment / infrastructure settings.

Secrets and infrastructure come from the environment (or a .env file).
Tunable *trading* parameters live in the database (see app/schemas/config.py)
so they can be changed from the dashboard without a restart.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- core ---
    environment: str = "development"
    database_url: str = "sqlite+aiosqlite:///./grokbot.db"
    api_key: SecretStr = Field(default=SecretStr(""), description="Bearer token for /api/v1")
    cors_origins: str = "http://localhost:3000"
    log_level: str = "INFO"
    log_json: bool = True
    supervisor_autostart: bool = True

    # --- market data ---
    dexscreener_base_url: str = "https://api.dexscreener.com"
    geckoterminal_base_url: str = "https://api.geckoterminal.com"
    pumpportal_ws_url: str = "wss://pumpportal.fun/api/data"
    rugcheck_base_url: str = "https://api.rugcheck.xyz"
    jupiter_base_url: str = "https://lite-api.jup.ag"
    jupiter_api_key: SecretStr = SecretStr("")
    jito_url: str = "https://mainnet.block-engine.jito.wtf"  # used only when jito_tip_sol is set
    solana_rpc_urls: str = "https://api.mainnet-beta.solana.com"
    # --- real-time on-chain discovery (logsSubscribe per program; see integrations/solana_logs.py) ---
    # Empty = derived from the first SOLANA_RPC_URLS entry (https -> wss). The public endpoint works but drops the
    # connection often (7 drops in 150 s when tested); a dedicated RPC provider's WebSocket URL is recommended.
    solana_ws_url: str = ""
    chain_discovery_enabled: bool = True
    chain_resolver_rps: float = 2.0  # getTransaction calls per second used to read discovered events
    discovery_alert_after_seconds: int = 120  # a WebSocket source down this long raises an alert

    presets_file: str = "presets.json"  # your named presets (engine/presets.py), relative to the backend folder

    # --- live trading gates ---
    live_trading_enabled: bool = False
    wallet_keypair_path: str = ""

    # --- deposits / withdrawals (native SOL on Solana mainnet) ---
    # Withdrawals can ONLY ever be sent to this address (your own wallet, e.g. Phantom). Empty = withdrawals disabled.
    withdraw_address: str = ""
    withdraw_via_telegram: bool = True  # Telegram needs a one-time code; set false to allow dashboard/API only

    # --- optional Telegram control & alerts bot ---
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_allowed_chat_ids: str = ""  # comma-separated; only these chats may use the bot
    # In a GROUP chat only these Telegram user ids may act (empty = groups cannot control the bot). Private chats: the
    # chat id is the user id, so TELEGRAM_ALLOWED_CHAT_IDS alone is enough.
    telegram_allowed_user_ids: str = ""

    # --- optional: read Telegram channels (integrations/telegram_reader.py) with a SEPARATE account ---
    telegram_api_id: str = ""  # from https://my.telegram.org
    telegram_api_hash: SecretStr = SecretStr("")
    telegram_reader_session: str = "../secrets/telegram-reader"  # written by scripts/telegram_login.py; gives full access to that account

    # --- optional AI advisory ---
    ai_advisor_enabled: bool = False
    ai_advisor_model: str = "claude-opus-5-5"

    @field_validator("log_level")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()

    @property
    def ws_url(self) -> str:
        if self.solana_ws_url.strip():
            return self.solana_ws_url.strip()
        first = (self.rpc_url_list or ["https://api.mainnet-beta.solana.com"])[0]
        return "wss://" + first.split("://", 1)[-1] if first.startswith("https://") else "ws://" + first.split("://", 1)[-1]

    @property
    def rpc_url_list(self) -> list[str]:
        return [u.strip() for u in self.solana_rpc_urls.split(",") if u.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [u.strip() for u in self.cors_origins.split(",") if u.strip()]

    @field_validator("withdraw_address")
    @classmethod
    def _valid_withdraw_address(cls, v: str) -> str:
        v = v.strip()
        if v:
            from solders.pubkey import Pubkey

            try:
                Pubkey.from_string(v)
            except Exception:
                raise ValueError("WITHDRAW_ADDRESS is not a valid Solana address") from None
        return v

    def validate_for_startup(self) -> None:
        key = self.api_key.get_secret_value()
        if len(key) < 32:
            raise RuntimeError(
                "API_KEY must be set to a random string of at least 32 characters "
                "(e.g. `python -c \"import secrets;print(secrets.token_urlsafe(48))\"`)."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
