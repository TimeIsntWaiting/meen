# Private channel downloads

Run Meen with your usual Pyrogram login. The optional TDLib user session is separate.
Only use it on your own trusted Ubuntu host, under the same Linux account, home directory
and virtual environment as the running bot. From the updated repository root run

```bash
python3 -m pip install tdjson==1.8.73
python3 td_login.py
```

Sign in to the same Telegram account Meen uses to read private channels. Type the
phone, code and optional two-step password only into your local terminal.
If your Telegram ID for chatting with Meen differs from your source account ID,
run `python3 td_login.py --sender YOUR_MEEN_USER_ID` instead. Each user needs
their own authorization. Never share shell access or send credentials to an operator.
Restart Meen after installing the updated code. An existing updated process
detects a newly linked account on the next request.

The session database under `~/.local/share/meen/users/` grants account access.
Keep it private and out of source control. Use Meen's `/logout` to remove the
link and check Telegram Settings → Devices to terminate any remaining Meen session.
The shared DEFAULT_SESSION alone does not enable personal TDLib downloads.

For a private channel post, Meen first reads the message with the existing login.
It checks the linked TDLib account ID, looks up the post and verifies the media.
On failure it falls back to Pyrogram. Unlinked users keep the bot and Pyrogram paths.
Look for "TDLib downloaded" in INFO logs to confirm a transfer. Set
`MEEN_DOWNLOAD_BACKEND=pyrogram` to disable TDLib. Stories, direct copies,
thumbnails and uploads retain their existing paths.
