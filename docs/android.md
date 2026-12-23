# Android app

A native app (Kotlin, Jetpack Compose) for the things you do on the go: file new documents, work through to-dos, browse folders, search, view, share and print documents, and send photos or PDFs from other apps to DocNest. Setup and administration stay in the web app.

The app keeps no documents on the phone. It loads everything from your DocNest server when you open it; see [security.md](security.md#phones).

## Install and pair

1. Download `docnest-vX.Y.Z.apk` from the GitHub release and install it (allow "install unknown apps" for your browser or file manager once). Android 11 or newer, with a screen lock set.
2. In the web app open **Settings → Phones → Pair a phone**.
3. In the app tap **Scan QR code** (or **Enter the code instead**), check the server name, tap **Pair** and confirm with your fingerprint or screen lock.

Updates are installed the same way. They keep the pairing because every release is signed with the same key.

## Using it

- **Inbox**: each new document shows its date, sender and type, so you can check them at a glance, plus the folder DocNest suggests and why. **Approve** files it there and marks it done. **Edit** corrects the title, date, sender (a known one or a new one) and type. Without a suggestion, **Choose folder** files it, and **✓** marks it done where it is. The ⋮ menu can reject the suggestion, keep the document as a to-do, or approve and keep it as a to-do. A banner shows while documents are still being processed.
- **Todos**: tick a document off, with Undo.
- **Folders**: in the web app's colors. Sort by date added, document date or name, either direction. **Upload** picks files from the phone into the folder you are in. Long-press a document to select several, then move, share, save to the device, mark done or todo, send back to the inbox, or star them.
- **Search**: the round button at the bottom right of Inbox, Todos and Folders opens full-text search with filters Inbox / Todo / Important.
- **Document**: pinch to zoom, star, share to another app, print, move, change status, **Edit details**.
- **Paper originals**: a line above each document's pages says where its paper original lies ("Schrank / Ordner 2026 · 3 of 40 from the top"). Tap it for the binder picture, how deep the sheet lies, which documents lie on top of and under it, and to put it away elsewhere or say there is no paper original. **Folders → Paper originals** puts everything scanned since last time away in one go, as in the web app: untick the folder piles or single documents you are keeping back, pick or create the location, and the rest goes on top of its stack.
- **Processing**: Settings → Processing (or the inbox banner) shows what is processing, waiting and recently finished, like the web app's queue.
- **Notifications**: a new document shows up as a notification with its title and sender as soon as DocNest has read it, also while the app is closed. Tap it to open the document and file it, or swipe it away: the document stays in the inbox. See [below](#notifications).
- **Share to DocNest** from any app (PDFs and images). Several photos can be combined into one document. Uploaded documents go through the normal processing and appear in the inbox.

**Save to device** is the one way a document ends up stored on the phone: it writes the PDFs into a folder you pick, as a download from the web app would. Everything else stays in memory only.

## Notifications

The first time you open the app after pairing, Android asks two things: whether DocNest may send notifications, and whether it may always run in the background. Allow both. The second one matters on phones that put apps to sleep when you have not opened them for a few days (Samsung, Xiaomi and others); DocNest does no work in the background. There is nothing to set up on the server.

They arrive the way WhatsApp's and your email app's do: Google Play services keep one connection open for the whole phone and wake DocNest when a message comes, even from deep sleep and after a restart. The DocNest server uses the Web Push standard for this, so no Firebase project or Google account is involved. The content is encrypted for your phone; Google cannot read it.

- **Settings → Notifications** in the app shows whether the phone is connected, opens Android's settings for sound and lock screen, and sends a test notification.
- If the phone is off or offline, the notification waits for up to 28 days. If your server has no internet, it keeps trying for about a day.
- Documents that arrive within a minute of each other ring once. A document that could not be read is announced too. Reprocessing old documents is not.
- With AI analysis on, a document is announced when the model has read it, so it waits as long as the model is unreachable.
- Filing a document in the web app takes its notification back the next time you open the app.
- Nothing arrives after you *force stop* the app in the Android settings, until you open it again (Android does this to every app), or once the phone was signed out: that happens after 30 days without opening the app (`DOCNEST_MOBILE_IDLE_DAYS`).
- The phone needs Google Play services, and the server needs outgoing HTTPS to `fcm.googleapis.com`.

## Build

```sh
cd android
./gradlew assembleDebug          # app/build/outputs/apk/debug/app-debug.apk (screenshots allowed, http to localhost/10.0.2.2)
./gradlew testDebugUnitTest
```

The SDK path goes into `android/local.properties` (`sdk.dir=...`). To test against a local stack on the emulator, run `adb reverse tcp:8000 tcp:8000` and pair with `http://localhost:8000`. Only debug builds allow plain http.

## Release signing

`release.yml` builds `assembleRelease` for every `vX.Y.Z` tag and attaches the APK to the GitHub release. The version code is `X·1 000 000 + Y·1 000 + Z`. It needs these repository secrets:

| Secret | Value |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | `base64 -w0 release.jks` |
| `ANDROID_KEYSTORE_PASSWORD` | keystore password |
| `ANDROID_KEY_ALIAS` | key alias |
| `ANDROID_KEY_PASSWORD` | key password |

Local release builds read the same values from `android/keystore.properties` (`storeFile`, `storePassword`, `keyAlias`, `keyPassword`; git-ignored) or from `DOCNEST_KEYSTORE*` environment variables. **Back up the keystore.** Without it, a new app cannot update the installed one, and every phone has to uninstall and pair again.
