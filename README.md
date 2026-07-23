# AI Discord Bot

A Discord bot powered by Claude (Anthropic API). Chat with it by mentioning it or
replying to its messages, or use slash commands like `/ask`.

## Features

- **Natural chat** — mention the bot (`@YourBot hey, what's up?`) or reply to one
  of its messages to keep a conversation going.
- **`/ask`** — ask a one-off question without needing an @mention.
- **`/reset`** — clear the conversation memory for the current channel.
- **`/persona`** — give the bot a custom personality/system prompt per channel.
- **`/persona_reset`** — restore the default personality.
- **`/help_ai`** — shows a help embed.
- **`!ping`** — basic prefix command to check the bot is alive and latency.
- Per-channel short-term memory (last N turns, configurable).
- Per-user cooldown to avoid spamming the API.
- Automatic splitting of long replies (Discord's 2000 char limit).

## 1. Create the Discord bot application

1. Go to https://discord.com/developers/applications and click **New Application**.
2. Under **Bot**, click **Add Bot**, then **Reset Token** to get your bot token
   (this is your `DISCORD_TOKEN`).
3. Still under **Bot**, enable **Message Content Intent** (required so the bot
   can read message text for mentions/replies).
4. Under **OAuth2 → URL Generator**, select the `bot` and `applications.commands`
   scopes, and under bot permissions select at least:
   - Send Messages
   - Read Message History
   - Use Slash Commands
   - Embed Links
5. Open the generated URL to invite the bot to your server.

## 2. Get an Anthropic API key

Sign up / log in at https://console.anthropic.com/ and create an API key. This
is your `ANTHROPIC_API_KEY`.

## 3. Install and configure

```bash
# (optional but recommended) create a virtual environment
python3 -m venv venv
source venv/bin/activate   # on Windows: venv\Scripts\activate

# install dependencies
pip install -r requirements.txt

# copy the env template and fill in your keys
cp .env.example .env
```

Edit `.env`:

```env
DISCORD_TOKEN=your_discord_bot_token_here
ANTHROPIC_API_KEY=your_anthropic_api_key_here
MODEL_NAME=claude-sonnet-5
MAX_HISTORY_TURNS=10
MAX_TOKENS=1024
COMMAND_PREFIX=!
COOLDOWN_SECONDS=2
```

## 4. Run it

```bash
python bot.py
```

You should see log output like:

```
2026-07-23 12:00:00 [INFO] ai-discord-bot: Logged in as YourBot#1234 (id: ...)
2026-07-23 12:00:00 [INFO] ai-discord-bot: Synced 6 slash command(s).
```

Slash commands can take a few minutes to appear the very first time (Discord
caches them); mention/reply based chat works immediately.

## Notes & customization

- **Memory is in-memory only** — it resets whenever the bot restarts, and is
  scoped per channel (not per user). For persistent memory or per-user
  threads, swap the `conversation_history` dict for a database (SQLite,
  Redis, etc.).
- **Model** — change `MODEL_NAME` in `.env` to use a different Claude model.
- **System prompt** — edit `DEFAULT_SYSTEM_PROMPT` in `bot.py`, or use
  `/persona` at runtime to change the bot's behavior per channel.
- **Rate limiting** — `COOLDOWN_SECONDS` throttles how often a single user can
  trigger a request; tune it based on your API rate limits and traffic.
- **Costs** — every AI reply is an Anthropic API call and will incur usage
  costs on your Anthropic account. Monitor usage in the Anthropic Console.

## Troubleshooting

- **Bot doesn't respond to mentions**: make sure "Message Content Intent" is
  enabled in the Discord Developer Portal (step 1.3 above), and that the bot
  has permission to read/send messages in the channel.
- **Slash commands don't show up**: wait a few minutes, or kick and re-invite
  the bot with the `applications.commands` scope.
- **`RuntimeError: DISCORD_TOKEN is not set`**: make sure `.env` exists (not
  just `.env.example`) and is in the same directory as `bot.py`.
