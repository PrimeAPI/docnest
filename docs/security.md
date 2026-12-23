# Security model

DocNest assumes every document is sensitive (contracts, tax notices, bank statements, health letters). This page describes what is protected, how, and where the limits are.

## Threat model

| Attacker has… | Protected? |
|---|---|
| A copy of the database or a DB backup | **Yes.** Document text, titles, extracted values (amounts, IBANs, reference numbers), original file names, scanner metadata and thumbnails are encrypted. The search index contains only keyed hashes. |
| The `data` volume (intake) or `proton` volume | **Yes.** Intake files and the Proton session are encrypted with keys derived from the master key, which is not stored in either volume. (After an import, the data volume holds the exported instance's master key, encrypted with the server's own `secrets/master_key`.) |
| An instance export (ZIP) | **Only with its password.** The ZIP is AES-256 encrypted and contains the master key and the Proton session, so the password must be strong (enforced: the account password policy). Exports are deleted from the server after 6 hours at most. |
| A stolen scanner / its token | **Limited.** The token can upload documents and read the processing status of its *own* uploads. It cannot list, search, read or download anything. Revoke it in Settings → Scanners. |
| A user's password | **No access** without the second factor. |
| The running container (code execution as the app user) | **No.** The app must be able to read documents to work. Keep the host and image updated. |
| Database **and** master key | **No.** Keep the master key separate from backups. |

Importing an export into a new instance that has no users yet needs a setup code that only the server's operator can read (`docnest import-code`), so nobody who merely reaches a fresh server can take it over with an export of their own. On an instance with users, only a signed-in user who recently confirmed the password can export or import.

## Cryptography

- **Master key** — a Docker secret (`secrets/master_key`, ≥ 32 random bytes). Never stored in the database, image or logs.
- **Sub-keys** — derived with HKDF-SHA256 per purpose (`content`, `files`, `index`, `tokens`, `totp`), with a key version for future rotation.
- **Values** — AES-256-GCM with random nonces. The associated data binds each ciphertext to its document and field (`title:<uuid>`), so values cannot be swapped between rows.
- **Files** — chunked AES-256-GCM (1 MiB chunks) with a per-file key (HKDF with a random salt); chunk index and a final-chunk flag are authenticated, so truncation and reordering are detected.
- **Dedupe** — uploads are compared by an HMAC of the file, not a plain SHA-256.

## Searchable without readable text (SEC01)

Each word is normalized (case folding, umlauts `ä→ae`), stemmed (German and English Snowball) and expanded into prefixes (3–15 characters) and compound-word tails. Every variant is stored only as `HMAC-SHA256(index_key, kind ‖ term)` truncated to 64 bits, together with the term frequency. A query is hashed the same way; ranking is a BM25-style score computed in PostgreSQL. Result snippets are created in memory from the decrypted text of the current result page only.

**Known leakage:** someone with only the database sees how many (hashed) terms each document has and which documents share terms. They cannot read the terms. This trade-off is what makes fast server-side search possible.

The classifier that learns from your corrections uses the same hashed terms as features, so the trained model contains no plaintext either.

## Authentication (SEC02, SEC03)

- Passwords are hashed with **Argon2id**; policy: ≥ 12 characters, three character classes or a 20+ character passphrase, common and numeric passwords rejected.
- A **second factor is mandatory**: passkeys / security keys (WebAuthn, phishing-resistant, recommended) or TOTP. SMS is not supported. Accounts without a second factor can only enroll one.
- **Recovery codes** (10, single use, stored as keyed hashes).
- **Brute-force protection** — per account and per IP, persistent in the database; lockout after repeated failures (default 5 per account / 20 per IP, 15 minutes). TOTP codes cannot be replayed.
- **Sessions** — server-side, `__Host-` cookie, `Secure`, `HttpOnly`, `SameSite=Strict`; a signed-in browser stays signed in while it is used (the cookie survives closing the browser) and is signed out after one week without use or five weeks after signing in, whichever comes first — both enforced server-side; sensitive actions (password, second factors, recovery codes) ask for the password again regardless; the session ID is rotated at login; logout and “sign out other sessions” invalidate server-side. Changing the password ends all other sessions.
- **Re-authentication** — creating scanner tokens, managing second factors and similar actions require the password again if the last sign-in is older than 10 minutes.
- **CSRF** protection on every state-changing request.

## Document sharing

Creating, listing and revoking share links requires a fully authenticated session. The public read-only `/api/v1/shares/` endpoints accept a separate random UUIDv4 capability for one document; the document's UUID alone grants no access. Share UUIDs are encrypted at rest and looked up by SHA-256 digest. Links optionally require a passphrase stored with Argon2id. Passphrase submissions require CSRF protection and have persistent per-share/IP and per-IP failure limits (5 and 20 attempts respectively per 15 minutes).

A successful passphrase grants that browser session access to only that share for twelve hours, without authenticating it to the archive. Every request checks that the share still exists, its document is not trashed, and the requested original/OCR permissions are enabled. Revocation removes the share immediately. Share responses disable caching, referrer transmission and indexing; raw PDFs retain the normal sandboxing headers. Audit entries record creation, revocation, unlocking and failed attempts without recording link secrets or passphrases.

Recipients can retain downloaded documents. Hiding pages in Enhanced does not remove them from the original or the separately stored OCR text; these permissions are explicitly selectable in the Share dialog.

## Scanner separation (SEC04)

The upload API (`/api/upload/v1/`) and the web API (`/api/v1/`) use different authentication classes: scanner bearer tokens are never accepted on the web API, and session cookies are never accepted on the upload API. Tokens are 256-bit random secrets stored as SHA-256 hashes, scoped (`upload`, `upload:status`), revocable, optionally IP-restricted, and failed token attempts are rate-limited per IP.

## Phones

The Android app uses its own API (`/api/mobile/v1/`) and its own credential. Phone tokens are never accepted on the web or upload API, and session cookies are never accepted on the phone API.

- **Pairing.** A phone is paired with a one-time 10-character code that is valid for 120 seconds. Creating the code requires a fully authenticated session and a recent password entry. The code is stored only as a SHA-256 hash, works once, and failed attempts are rate-limited per IP. The code is shown as a QR code holding the server address, and the app shows the server's host name before it pairs.
- **Token.** Pairing returns a 256-bit bearer token. The server stores it as a SHA-256 hash. The token expires after 30 days without use (`DOCNEST_MOBILE_IDLE_DAYS`), and it is revoked when the user changes their password or signs the phone out under Settings → Phones. Each phone is listed there with its last use and IP. Audit entries made from a phone carry `m<device id>`.
- **On the phone.** The token is encrypted with an Android Keystore key (StrongBox where available). The key can only be used right after biometric or screen-lock authentication, and it is invalidated when a new fingerprint is enrolled. The app asks for that authentication on every start and a minute after it was left. The app never writes documents to storage itself: PDFs are held in memory (`memfd`), and handed to other apps (share, print) as an in-memory file. The only exception is "Save to device", where the user explicitly picks a folder to export to, like a download from the web app. The HTTP client has no cache, backups are disabled, screenshots and the app switcher preview are blocked, and only HTTPS with system certificates is allowed.
- **Notifications.** A new document's title and sender are sent to paired phones through Google's push service, encrypted for the one phone (Web Push, RFC 8291). The phone's private key never leaves it. Google sees that, when and to which phone a message was sent, but not what it says. The server signs with a key derived from the master key and only ever contacts `https://fcm.googleapis.com/fcm/send/`. The app shows title and sender while it is locked, because it cannot ask for your fingerprint first; Android's lock screen setting for sensitive notifications hides them there. Unpairing or revoking a phone ends its notifications.
- **Scope.** A phone can read documents, change folder, status and star, and upload. It cannot delete documents, change settings or manage accounts.

An app that receives a shared document, or a print service, may keep its own copy. That is outside DocNest's control.

## Least privilege (SEC05)

- The container runs as UID 10001 with a read-only root filesystem, no Linux capabilities and `no-new-privileges`.
- PostgreSQL is reachable only on an internal Docker network.
- The optional Ollama container (AI analysis) publishes no ports and keeps nothing but the downloaded models. Settings → System can instead point all AI features at another Ollama server (overriding `DOCNEST_OLLAMA_URL`); it receives document contents. Use a trusted server and network, or HTTPS through a reverse proxy. Automatic document analysis limits both images and OCR text to the first pages selected in Settings; the assistant and archive reviews use their own task-specific context.
- The application database user is not a superuser.
- Interactive API docs are disabled in production.

## Transport (SEC06)

DocNest expects TLS termination at your reverse proxy and refuses `http://` base URLs except for `localhost`. Cookies are `Secure`; HSTS is sent in production. Proton Drive traffic uses HTTPS (and Proton's end-to-end encryption).

## Temporary files (SEC07)

Uploaded files go straight to the encrypted intake. Plaintext copies needed for OCR or for viewing/downloading exist only in per-job directories under `/tmp`, which is a RAM-backed `tmpfs` with mode 0700, and are deleted when the job or response ends. A sweeper removes leftovers after crashes.

## Logs (SEC08)

Logs are structured JSON. Document text is never passed to the logger (enforced by tests that run the full pipeline and search the captured logs for document words). A redaction filter additionally masks anything that looks like a password, token, cookie or key. Gunicorn access logs are disabled because URLs contain search queries. The Proton CLI log level is `WARNING`. The optional debug log (`DOCNEST_DEBUG_LOG`, off by default) follows the same rules: it writes to files with mode 0600 in a 0700 directory on the data volume, shows secrets only as set or empty, logs request paths without query strings, and deletes files after `DOCNEST_DEBUG_LOG_DAYS`.

## Secure defaults (SEC09)

No default users or passwords; secrets only via files (`*_FILE`), and startup fails if a secret file is world-readable or too short; debug mode cannot be enabled in production; strict Content-Security-Policy (`default-src 'self'`, no inline scripts), `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` for API responses. Processing copies of uploaded PDFs are sanitized (JavaScript, auto-actions, embedded files and launch actions removed); originals are retained unchanged and may still contain that content. PDF responses use a sandboxing CSP.

## Audit log and sign-in activity

Sign-ins (successful and failed, with IP, device and method), second-factor and password changes, scanner token changes, uploads, opened and downloaded documents, edits and deletions are recorded. Every action is linked to the sign-in session it happened in.

- **Settings → Security → Sign-in activity** lists your sign-ins and failed attempts; expand a session to see what was done in it. Active sessions are marked and can be signed out below.
- **After every sign-in** DocNest shows when and from where you last signed in, and warns about failed attempts since then.
- **Settings → System → Security log** shows the raw log for all actors (users, scanners, system).

IP addresses are shown as received from the reverse proxy; no external geolocation service is used. Entries are kept for `DOCNEST_AUDIT_RETENTION_DAYS` (default 365).
