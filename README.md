# Road Crew 0.2
A small-group convoy app: shared live locations, meeting point, and short voice messages. The glass UI works on the web and in a sideloadable Android app (Android 8.0/API 26 or newer). This is a personal-use project, not a public tracking service.

## Make your link live using your GitHub repository
GitHub stores the source. [GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages) is static and cannot run this Python server. Use a [Render web service](https://render.com/docs/web-services) or another host that supports Python, HTTPS, and long-lived HTTP responses.

1. Unzip the source and commit the **contents** of the source ZIP to the root of your GitHub repository. A private repo is fine; your public web address does not require public source.
2. In Render, create a **Blueprint** from that GitHub repository and deploy the provided `render.yaml`. This configuration requests one free web service, not paid infrastructure. Keep one instance because sessions live in memory. Render sets `PORT` and `RENDER_EXTERNAL_URL`; if you use a different host, set `ROAD_CREW_PUBLIC_ORIGIN` to your exact HTTPS origin with no trailing slash and configure a proxy that does not buffer SSE.
3. Copy your public HTTPS service URL. In Render's Environment tab, find the generated `ROAD_CREW_HOST_KEY`. Keep it private and out of GitHub and group chats. Anyone can open the web address, but only someone with the host key can create a convoy there. The startup guard rejects public listening without an HTTPS origin and a host key.
4. Open the URL in a browser or paste it into the Android app. Create a convoy with your host key. Send your invite only to friends you expect. Everyone must request entry and you must approve them. You can remove members or rotate the link. Copy invite is host-only.
5. Run a practice trip before relying on it. Verify live updates between two Android phones using mobile data; try stopping sharing, rejecting an invite, and leaving the app. Do not use this as an emergency location service.

[Render's free-tier idle policy](https://render.com/docs/free) can spin down a service after inactivity, and restarts erase all active sessions. Verify it is awake before a trip. For reliable service, run your own always-on HTTPS host or choose a non-sleeping plan yourself. No account, repo, paid plan, or public service is created automatically by this ZIP.

## Install the separate Android APK
1. Open the APK on Android 8 or newer and approve installation from the source you used if Android asks. Only install a copy you trust. Keep Android System WebView up to date.
2. Open **Road Crew** and enter your HTTPS server address or full convoy invite link. For an invite received in chat, you can open it directly in a browser, or copy it into the APK connection dialog. The APK is not tied to a domain and contains no passwords or signing private key.
3. In a joined convoy tap **Share live location**. When Android asks, choose **Precise** and **While using the app**. If Android location services are off, the app points to Settings. Give the GPS a clear view of the sky where possible; the app shows estimated accuracy and does not send weak or stale fixes.
4. The app uses Android location providers directly and keeps the display awake while sharing. **On Android, leaving the app or locking the screen stops sharing.** The app does not request background tracking. If the connection drops before a stop reaches the server, the last pin expires in about three minutes. Use controls while parked or have a passenger operate the app.

## Privacy and reliability
- Viewers open one authenticated push connection (SSE); the app does not poll positions. Each sharing phone sends the first acceptable fix, then updates on movement of roughly 20 m at least five seconds apart, or about every 45 seconds when a fresh stationary fix is available. Reconnects use increasing delays. Pins are marked last-known when stale and then removed.
- Joining never starts GPS. Speed is not sent by the provided app. Exact locations are visible only to approved convoy members and the hosting operator. Data is not end-to-end encrypted from the host. Only current location fixes are kept, not a trail. Locations are erased on stop or expiry, and voices expire after about 15 minutes. Trip data is memory-only and clears when the convoy ends or the server restarts.
- Street tiles are off by default. If you choose **Show streets**, OpenStreetMap receives the viewed map area. No microphone access until you tap record. The walkie-talkie sends up to ten-second clips, rather than providing an open microphone or continuous call.
- The backend checks host-only actions, expires pending requests, caps live streams/requests and records, and refuses unrouted or cross-origin browser requests. A public host can still receive unwanted traffic; use HTTPS, keep access secrets private, and keep host and dependencies updated. This is not an independent security audit.

## Run and test locally
`py -3 server.py` on Windows, or `python3 server.py` on Linux/macOS. Open http://127.0.0.1:8787/. The APK requires a reachable HTTPS host; the localhost browser test does not stand in for real-phone tests. No Python packages are required on Python 3.9+.

`python -m unittest -v` tests invite, approval, revocation, updates, and privacy. `node test-client.cjs` verifies update thresholds. Native source and `android/build-apk.sh` are provided for rebuilding; see the script for SDK and private signing requirements. The supplied APK was built and signed for sideloading; no Play Store publication or CarPlay/Android Auto support.

### Rebuild signing note
Android requires the same signing key to update an installed copy. If you build your own, keep your private signing key offline; changing the key requires uninstalling the other copy first.
