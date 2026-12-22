"""Log the channel-reading Telegram account in, once. Run it yourself, in the backend folder:

    .venv\\Scripts\\python scripts\\telegram_login.py

Use a SEPARATE Telegram account, not your main one: the session file written here gives full access to the account. It is
kept in the git-ignored secrets folder; never share it. Needs TELEGRAM_API_ID and TELEGRAM_API_HASH in backend/.env
(from https://my.telegram.org). You are asked for the phone number, the code Telegram sends and the 2-step password if
there is one; none of them is stored. The bot picks the login up by itself within seconds.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402


async def main() -> int:
    from telethon import TelegramClient

    s = get_settings()
    api_id, api_hash = s.telegram_api_id.strip(), s.telegram_api_hash.get_secret_value()
    if not api_id.isdigit() or not api_hash:
        print("Put TELEGRAM_API_ID and TELEGRAM_API_HASH in backend/.env first (https://my.telegram.org > API development tools).")
        return 1
    target = Path(s.telegram_reader_session).with_suffix(".session")
    target.parent.mkdir(parents=True, exist_ok=True)
    new = target.with_name(target.stem + "-new.session")  # moved into place at the end: the bot never opens half a login
    new.unlink(missing_ok=True)
    print("Log in with the SEPARATE Telegram account that reads the channels.")
    client = TelegramClient(str(new.with_suffix("")), int(api_id), api_hash)
    try:
        await client.start()
        me = await client.get_me()
    finally:
        await client.disconnect()
    os.chmod(new, 0o600)
    try:
        os.replace(new, target)
    except PermissionError:
        print(f"The bot is using the old login. Close the bot, then rename {new.name} to {target.name} in {target.parent}.")
        return 1
    print(f"Logged in as {me.first_name or me.id}. Saved: {target.resolve()}")
    print("Now join the channels with this account in Telegram, and add them in the bot: Settings > Source: Telegram channels.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
