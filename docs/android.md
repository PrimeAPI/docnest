# Android app

A native app (Kotlin, Jetpack Compose) for the things you do on the go: file new documents, work through to-dos, browse folders, search, view, share and print documents, and send photos or PDFs from other apps to DocNest. Setup and administration stay in the web app.

The app keeps no documents on the phone. It loads everything from your DocNest server when you open it; see [security.md](security.md#phones).

## Install and pair

1. Download `docnest-vX.Y.Z.apk` from the GitHub release and install it (allow "install unknown apps" for your browser or file manager once). Android 11 or newer, with a screen lock set.
2. In the web app open **Settings → Phones → Pair a phone**.
3. In the app tap **Scan QR code** (or **Enter the code instead**), check the server name, tap **Pair** and confirm with your fingerprint or screen lock.

Updates are installed the same way. They keep the pairing because every release is signed with the same key.

## Using it

- **Inbox**: each new document with DocNest's proposed folder. **Approve** files it and marks it done. **Other folder** files it somewhere else, and **✕** rejects the proposal. The ⋮ menu can approve and keep the document as a to-do.
- **Todos**: tick a document off, with Undo.
- **Folders** and **Search**: full-text search with filters Inbox / Todo / Important.
- **Document**: pinch to zoom, star, share to another app, print, move, change status.
- **Share to DocNest** from any app (PDFs and images). Several photos can be combined into one document. Uploaded documents go through the normal processing and appear in the inbox.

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
