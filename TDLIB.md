# Telegram downloads

Use /login in your private chat with Meen. No separate setup is required.
The active Pyrogram account reads private channels it has access to.

When an existing TDLib user session matches the logged-in account, Meen can use
it for media downloads. Otherwise Meen tries TDLib for files visible to the bot.
Private files available only to the logged-in user download through Pyrogram
unless there is a matching TDLib session. A Pyrogram login does not create a
TDLib session. Use /logout to remove the login and any linked user session.

Uploads, stories, direct copies and thumbnails retain their existing paths.
