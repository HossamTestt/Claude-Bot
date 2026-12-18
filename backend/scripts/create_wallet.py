"""Create the bot's dedicated trading wallet and print its PUBLIC address (the deposit address).

    python scripts/create_wallet.py            # creates secrets/trading-wallet.json
    python scripts/create_wallet.py path.json  # custom location

The secret key is written straight to the file (owner-only) and is NEVER printed. This is a brand-new
wallet: it is not your Phantom wallet and shares nothing with it. Back the file up somewhere safe -
if you lose it, funds in that wallet are unrecoverable.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine.wallet import WalletError, WalletSigner  # noqa: E402


def main() -> int:
    default = Path(__file__).resolve().parents[2] / "secrets" / "trading-wallet.json"
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    try:
        address = WalletSigner.generate_file(str(target))
    except WalletError as e:
        print(f"ERROR: {e}")
        return 1
    print(f"Wallet created: {target}")
    print(f"DEPOSIT ADDRESS (public): {address}")
    print()
    print("Next steps:")
    print(f"  1) Add to backend/.env:   WALLET_KEYPAIR_PATH={target}")
    print("  2) Add to backend/.env:   WITHDRAW_ADDRESS=<your own Phantom/exchange SOL address>")
    print("  3) Restart the bot, then send a SMALL test amount of SOL to the deposit address.")
    print("  4) BACK UP the wallet file offline. Never share it or commit it (secrets/ is git-ignored).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
