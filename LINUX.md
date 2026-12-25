# Linux quick start

Install Python 3.12 and run:

```bash
chmod +x start.sh
./start.sh
```

The script uses uv when it is available. Otherwise, it creates .venv312
with Python 3.12 and installs requirements.txt with pip. It copies
.env.example to .env on the first run, then starts the application.

To run the Telegram bot, set FM_TELEGRAM_BOT_TOKEN and
FM_NOTIFICATIONS__AUTHORIZED_USER_IDS in .env. Without a bot token the
application initializes the local database and exits.
