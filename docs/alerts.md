# Alerts

buckclips can tell you when a video's clips are ready, when a run fails, and when a live session ends. It's most useful with [Autopilot](app-guide.md): new uploads get clipped while you're away, and the alert lands on your phone.

Three channels, each optional. Set them up in **Settings → Alerts**, where **Send test** checks that a message arrives. Values saved there go into your system keychain (Keychain on macOS), never a file. Environment variables (in `.env`) work too and win over saved values.

| Channel | What you get | Variables |
|---|---|---|
| Discord | A message in a channel of your server | `BUCKCLIPS_DISCORD_WEBHOOK_URL` |
| Telegram | A message from your own bot | `BUCKCLIPS_TELEGRAM_BOT_TOKEN`, `BUCKCLIPS_TELEGRAM_CHAT_ID` |
| Webhook | A JSON POST to any URL (n8n, Zapier, Make, a script) | `BUCKCLIPS_WEBHOOK_URL`, `BUCKCLIPS_WEBHOOK_SECRET` (optional) |

Alerts are sent by the local app (`buckclips serve`) when a clipping run or a live session finishes. A run that ends without clips (for example one stopped at an early stage) sends nothing; a cancelled job sends nothing.

## Discord

In Discord: **Server Settings → Integrations → Webhooks → New Webhook**, pick the channel, then **Copy Webhook URL**. Paste it in Settings.

## Telegram

1. Talk to [@BotFather](https://t.me/BotFather), send `/newbot` and copy the token it gives you.
2. Send any message to your new bot.
3. Open `https://api.telegram.org/bot<token>/getUpdates` in a browser. Your chat ID is the `chat.id` number in the reply. For a group, add the bot to it and use the group's (negative) ID.

## Webhook

buckclips POSTs JSON to your URL with these headers:

- `X-Buckclips-Event`: `clips_ready`, `run_failed` or `live_ended`.
- `X-Buckclips-Signature`: `sha256=<hex>`, the HMAC-SHA256 of the raw body with your secret, when `BUCKCLIPS_WEBHOOK_SECRET` is set. Compare it with a constant-time check before trusting the request.

The body:

```json
{
  "event": "clips_ready",
  "title": "Ranked grind day 3",
  "project": "youtube-abc123-1f2e3d4c",
  "clip_count": 5,
  "clips": [{ "title": "No way he hit that", "score": 0.91, "url": null }],
  "url": "http://127.0.0.1:8765/project/?id=youtube-abc123-1f2e3d4c",
  "error": null,
  "hint": null,
  "headline": "Clips ready: 5 clips from Ranked grind day 3",
  "sent_at": 1797455861
}
```

`clips` lists the best three clips, highest score first. `error` and `hint` are set for `run_failed`. Your server should answer with a 2xx status within 10 seconds.

## Privacy

Alerts go only to the URLs you set up. They carry titles and links, never your video files or API keys. The webhook URLs and bot token are treated as secrets: they are kept out of logs and never shown again after saving (Settings shows their last four characters).
