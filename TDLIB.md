# Telegram downloads

Use /login in a private chat with the bot. /session is an alias. Only use a
trusted deployment. The bot receives the login replies, including any two-step
password, and can read your account. It attempts to delete each reply. The
existing upload pipeline copies results to LOG_GROUP. Use /cancel during login
to stop. /logout clears local credentials and requests Telegram revocation.
Check Telegram Settings → Devices for any remaining sessions, especially after
a failed logout or a migration from Pyrogram.

Public posts accessible to the bot work without signing in. For other sources,
sign in with the same account you use to message the bot. Send a link directly
or use it as the starting message for /batch. Examples include

- Public post — https://t.me/example/42
- Private channel or supergroup — https://t.me/c/1234567890/42
- Basic group — tg://openmessage?chat_id=12345&message_id=42
- Personal chat — tg://openmessage?user_id=12345&message_id=42
- Saved Messages — tg://openmessage?user_id=me&message_id=42

Use the message ID from the signed-in account. The account must have access
to the source. Message IDs may have gaps.

## Deployment

Use a clean install of requirements.txt. The tdjson wheel runs in the bot
process. Keep ~/.local/share/meen on private persistent storage across restarts
and redeployments. Each user has a separate users/<Telegram ID> directory.
Only one bot process should open these databases. MongoDB stores the tdlib
marker in the existing session field. It cannot restore a lost TDLib database.

Pyrogram session strings and DEFAULT_SESSION are no longer download credentials.
Existing users must run /login again. Successful login replaces the old MongoDB
value. The optional STRING for premium uploads and SpyLib uploads are unchanged.

## Verification

Run python -m unittest discover -s tests -v with requirements installed.
Before deployment, use a test bot, a private log group and consenting accounts.
Verify code and two-step login, restart and download from each source above.
Check a batch, renamed video, caption, original and custom thumbnails, SpyLib
delivery and log copy. Log out one account and verify the other still works.
