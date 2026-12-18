from __future__ import annotations

import json
import pickle

import pytest
from solders.keypair import Keypair

from app.config import Settings
from app.engine.wallet import WalletError, WalletSigner
from app.logging_setup import redact


def test_redacts_keypair_arrays_base58_secrets_and_tokens():
    kp = Keypair()
    arr = json.dumps(list(bytes(kp)))
    b58 = str(kp)  # base58 secret (88 chars)
    text = f"key={arr} secret {b58} Authorization: Bearer abc.def api_key=supersecret sk-ant-api03-XYZ"
    out = redact(text)
    assert arr not in out and b58 not in out and "abc.def" not in out and "supersecret" not in out and "sk-ant-api03" not in out
    # public keys (32–44 chars) are not redacted
    assert str(kp.pubkey()) in redact(f"wallet {kp.pubkey()}")


def test_wallet_signer_never_exposes_secret(tmp_path):
    kp = Keypair()
    f = tmp_path / "kp.json"
    f.write_text(json.dumps(list(bytes(kp))))
    f.chmod(0o600)  # POSIX permission gate (no-op on Windows)
    w = WalletSigner.from_file(str(f))
    assert "REDACTED" in repr(w) and str(kp) not in repr(w) and str(kp) not in str(w)
    with pytest.raises(TypeError):
        pickle.dumps(w)
    assert not any("secret" in n.lower() for n in dir(w) if not n.startswith("_"))


def test_wallet_rejects_bad_files(tmp_path):
    with pytest.raises(WalletError):
        WalletSigner.from_file("")
    bad = tmp_path / "bad.json"
    bad.write_text("[1,2,3]")
    with pytest.raises(WalletError) as e:
        WalletSigner.from_file(str(bad))
    assert "[1,2,3]" not in str(e.value)


def test_startup_requires_strong_api_key():
    with pytest.raises(RuntimeError):
        Settings(_env_file=None, api_key="short").validate_for_startup()
    Settings(_env_file=None, api_key="k" * 40).validate_for_startup()


def test_live_trading_disabled_by_default():
    s = Settings(_env_file=None)
    assert s.live_trading_enabled is False and s.wallet_keypair_path == ""
