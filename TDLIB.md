# Telegram downloads

Use /login or /session in a private chat to connect any Telegram account
(your main account or a secondary account) without an /approve step:

1. Enter your phone number with country code (for example, +919876543210).
2. Enter your Telegram login code (spaces are stripped, so `1 2 3 4 5` works).
3. If two-step verification is enabled, enter your password. The bot deletes
   your password message after reading it.

Send /cancel during login to abort. Only authorize a trusted deployment, as
this gives the bot access to the logged-in Telegram account and the upload
pipeline copies results to LOG_GROUP. Saved Messages and private links use the
connected account, while uploads still go to your bot chat or configured
destination. Use /logout to remove the local session and request revocation.
Check Telegram Settings → Devices for any remaining sessions, especially after
a failed logout or a migration from Pyrogram. To switch accounts, run /logout
then /login.

Public posts accessible to the bot work without signing in. Send a link directly
or use it as the starting message for /batch. Examples include

- Public post — https://t.me/example/42
- Private channel or supergroup — https://t.me/c/1234567890/42
- Basic group — tg://openmessage?chat_id=12345&message_id=42
- Personal chat — tg://openmessage?user_id=12345&message_id=42
- Saved Messages — tg://openmessage?user_id=me&message_id=42

Batch results show sent, skipped, failed and remaining items. Missing messages
and text disabled in settings count as skipped. Use /cancel during input or
between transfers. The current transfer can finish before the batch stops.

Use the message ID from the signed-in account. The account must have access
to the source. Message IDs may have gaps.

## Upload options

Under /settings → Upload Method, select Pyrogram, ShuklaLib
(Telethon) or TDLib (default). TDLib uses the bot token for uploads. The bot must have
permission to post in both the destination and LOG_GROUP. Larger files still
use the existing premium or split-file path. A rate limit on a TDLib send
stops the batch. Check delivery before manually retrying an interrupted send.

Forced subscription is removed. No CHANNEL_ID is needed.
Review [Telegram Bot Developer Terms](https://telegram.org/tos/bot-developers)
and [API guidance](https://core.telegram.org/api/obtaining_api_id).
Use your own API ID and send only authorized content to consenting recipients.

## Deployment

Use a clean install of requirements.txt. The tdjson wheel runs in the bot
process. Keep ~/.local/share/meen on private persistent storage across restarts
and redeployments. Each user has a separate users/<Telegram ID> directory.
Only one bot process should open these databases. MongoDB stores the tdlib
marker in the existing session field and the connected user ID in td_account_id. It cannot restore a lost TDLib database.

Pyrogram session strings and DEFAULT_SESSION are no longer download credentials.
Existing users must run /login again. Successful login replaces the old MongoDB
value. The optional STRING for premium uploads and ShuklaLib uploads are unchanged.

## Troubleshooting

- For a peer error, check the destination in /settings. Use a signed numeric
  chat ID and an optional /topic number. Confirm that the bot can post there.
  For LOG_GROUP use the numeric group ID or a public channel username.
- The startup index check retries temporary MongoDB connection and DNS errors
  after 2, 5 and 10 seconds. If lookup keeps failing, check the cluster status,
  the hostname in MONGO_DB and the server DNS resolver before restarting.

## Verification

Run python -m unittest discover -s tests -v with requirements installed.
Before deployment, use a test bot, a private log group and consenting accounts.
Verify phone, code (with spaces), and optional 2FA password login, restart and download from each source above.
Check a batch, renamed video, caption, original and custom thumbnails, all three upload methods
for delivery and log copy. Log out one account and verify the other still works.
