# Chrome article fallback

The NBA app uses this extension only when its normal article extractor cannot obtain full text. It opens the failed URL in a background Chrome tab, reads the article text visible in your current Chrome session, sends it to the local app at `127.0.0.1:8010`, and closes the tab. The app then applies the usual date, length, deduplication, and Luna checks.

## One-time setup

1. Keep the NBA app running and open `chrome://extensions` in Chrome.
2. Turn on **Developer mode**.
3. Click **Load unpacked** and select this `browser_extractor` folder.
4. Stay signed in to any publication you want the app to read. Keep Chrome open during article searches.
5. Refresh the NBA app page. Its **Chrome article fallback** status should change to **Connected** within about 30 seconds.

The extension needs permission to read article pages on any website because the fallback applies to every failed extraction. It only sends article text to the NBA app on your own computer. The `config.js` and `.token` files are generated locally by the app; do not share them.

Chrome may still be unable to read a page if your account cannot view it, the page is removed, or the site does not put its article text in the page. Such URLs remain marked as extraction failures.
