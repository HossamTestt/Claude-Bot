"""Dedicated trading-wallet signer. The secret never leaves this object.

- Loaded from a Solana CLI keypair JSON file (64-byte array) at WALLET_KEYPAIR_PATH.
- repr/str are redacted; there is intentionally no method that returns the secret.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction


class WalletError(Exception):
    pass


class WalletSigner:
    __slots__ = ("_kp",)

    def __init__(self, kp: Keypair) -> None:
        self._kp = kp

    @classmethod
    def from_file(cls, path: str) -> WalletSigner:
        p = Path(path)
        if not path or not p.is_file():
            raise WalletError("WALLET_KEYPAIR_PATH not set or file missing")
        if os.name != "nt" and (p.stat().st_mode & 0o077):
            raise WalletError("keypair file permissions too open; run: chmod 600 <file>")
        try:
            raw = json.loads(p.read_text())
            if not (isinstance(raw, list) and len(raw) == 64):
                raise ValueError
            kp = Keypair.from_bytes(bytes(raw))
        except Exception:
            # `from None` so the secret bytes never appear in a chained traceback
            raise WalletError("keypair file is not a valid 64-byte Solana keypair JSON") from None
        return cls(kp)

    @property
    def pubkey(self) -> Pubkey:
        return self._kp.pubkey()

    def sign(self, tx: VersionedTransaction) -> VersionedTransaction:
        return VersionedTransaction(tx.message, [self._kp])

    def sign_message(self, msg: Message) -> VersionedTransaction:
        """Sign a message that WE built (e.g. a SOL transfer). The secret still never leaves this object."""
        return VersionedTransaction(msg, [self._kp])

    @staticmethod
    def generate_file(path: str) -> str:
        """Create a brand-new dedicated trading wallet at `path` and return its PUBLIC address.

        Refuses to overwrite an existing file. The file is created owner-only (0600 on POSIX). Only the
        public address is returned/printed; the secret is written straight to disk and never shown.
        """
        p = Path(path)
        if p.exists():
            raise WalletError(f"{p} already exists - refusing to overwrite an existing wallet")
        p.parent.mkdir(parents=True, exist_ok=True)
        kp = Keypair()
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(list(bytes(kp))))
        return str(kp.pubkey())

    def __repr__(self) -> str:
        return f"WalletSigner(pubkey={self.pubkey}, secret=[REDACTED])"

    __str__ = __repr__

    def __reduce__(self):  # prevent pickling the secret
        raise TypeError("WalletSigner cannot be serialized")
