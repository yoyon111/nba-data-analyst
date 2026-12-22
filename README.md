# NBA Data Analyst

A local web app for comparing NBA teams and players before a game. Pick an offense and a defense, enter the lineups, and see how they match up in areas like shooting, drives, and play types. You can save matchup tables and open them again later.

## Run it on Windows

1. Install Python 3.12 and open PowerShell in this folder.
2. Run these commands to install the dependencies and start the app.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install fastapi uvicorn python-dotenv readability-lxml trafilatura justext nba_api pandas curl_cffi pybaseball tzdata
   .\.venv\Scripts\python.exe -m uvicorn nba_chat_app_clean:app --host 127.0.0.1 --port 8010
   ```

3. Open [the app](http://127.0.0.1:8010) in your browser.

## AI and article search

If you want to use AI or article search, put the keys for the services you use in a local `.env` file. You can leave this file out if you just want the matchup tables.

```dotenv
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
BRAVE_API_KEY=
EXA_API_KEY=
```
