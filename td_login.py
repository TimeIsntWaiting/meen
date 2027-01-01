"""Run from the repository root as the same Ubuntu user as Meen."""
import argparse
import asyncio
from getpass import getpass
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile

# Import only the downloader. Importing devgagan starts the running bot's clients.
spec = importlib.util.spec_from_file_location(
    "td_download", Path(__file__).parent / "devgagan/core/td_download.py")
td = importlib.util.module_from_spec(spec)
spec.loader.exec_module(td)


async def main(sender):
    from config import API_ID, API_HASH
    if not sys.stdin.isatty():
        raise SystemExit("Run this in an interactive terminal on your own server.")
    parent = td.user_path(1).parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(dir=parent))
    instance = td.TDClient()
    saved = False
    try:
        print("Sign in to the Telegram account you use in Meen. Input is hidden.")
        account = await instance.authorize(API_ID, API_HASH, temp, prompt=getpass)
        destination = td.user_path(sender or account)
        if destination.exists():
            raise SystemExit("Already linked. Use /logout in Meen before replacing the session.")
        if sender and sender != account:
            answer = input(f"Link account {account} to Meen user {sender}? Type YES: ")
            if answer != "YES":
                return
        await instance.close()
        temp.rename(destination)
        saved = True
        print(f"TDLib ready for Meen user {sender or account}.")
    finally:
        if not saved:
            try:
                await instance.close(logout=True)
            finally:
                shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sender", type=int, help="Your Meen chat user ID if different from the signed-in account")
    args = parser.parse_args()
    if args.sender is not None and args.sender <= 0:
        parser.error("Expected a positive user ID")
    asyncio.run(main(args.sender))
