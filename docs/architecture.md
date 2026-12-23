# Architecture

DocNest is a modular monolith: a Django backend and a React frontend in one repository, shipped as one container image.

```
 Scanner ──HTTPS──► /api/upload/v1  (scanner token)                        ┌──────────────┐
                         │                                                 │ Proton Drive │
 Browser ──HTTPS──► /api/v1 + SPA   (session + MFA)                        └──────▲───────┘
                         │                                                        │ Proton Drive CLI
               ┌─────────▼──────────┐   jobs (SKIP LOCKED, NOTIFY)   ┌────────────┴─────────┐
               │  web (gunicorn)    │ ─────────────────────────────► │ worker               │
               │  Django + Ninja    │                                │ validate → enhance → │
               └─────────┬──────────┘                                │ analyze → store →    │
                         │                                           │ index                │
                         ▼                                           └────────────┬─────────┘
                 PostgreSQL (metadata, encrypted text, blind index, jobs) ◄────────┘
```

## Components

| Path | Responsibility |
|---|---|
| `backend/docnest/` | Settings (`*_FILE` secrets, startup checks), URL routing, API wiring, gunicorn config |
| `apps/core` | Security headers, logging with redaction, SPA serving, health/overview/system API, management commands |
| `apps/crypto` | HKDF key derivation, AES-GCM values, chunked file encryption |
| `apps/accounts` | Users, Argon2, TOTP, WebAuthn, recovery codes, throttling, sessions, auth API |
| `apps/scanners` | Scanner clients, token auth, upload API (single request and page-by-page scan sessions), scanner management API |
| `apps/documents` | Document model, encrypted field accessors, durable intake, file serving, document API |
| `apps/taxonomy` | Folders (nested filing tree), filing suggestions, types, tags + aliases, correspondents (`senders.py`: which spellings are one sender), rules; their API |
| `apps/mail` | Email import inbox: IMAP settings (encrypted password), sender allowlist, fetching, email-to-PDF |
| `apps/processing` | Job queue, worker, pipeline stages, image-to-PDF assembly, PDF sanitizing/OCR/text/thumbnail tools |
| `apps/analysis` | Metadata extraction, keyword knowledge, Naive Bayes classifiers, background grouping of recurring documents (`series`, not shown: it gives filing its year folders and titles their pattern), titles |
| `apps/assist` | Small assistant tasks and resumable overnight reviews: deterministic page checks, encrypted document notes, bounded model tools, critiques and reports |
| `apps/paper` | Physical locations of paper originals (cabinet → binder), putting scanned documents away in batches, stack position of a document |
| `apps/search` | Tokenizer, blind index, BM25 ranking, snippets |
| `apps/storage` | Storage interface; Proton Drive CLI and local filesystem backends |
| `apps/audit` | Audit log |
| `frontend/` | React + TypeScript + Vite, Tailwind, Radix primitives, TanStack Query, PDF.js; API types generated from OpenAPI |
| `docker/` | Multi-stage Dockerfile, entrypoint, supervisord, Proton CLI wrapper and encrypted `pass` shim |
| `deploy/` | Production `compose.yml`, `.env.example`, `init-secrets.sh`, development compose |
| `e2e/` | Playwright browser tests against the production image |

## Document lifecycle

1. **Intake** (web process — from the scanner API or a drag & drop upload in the UI; worker — from the email inbox): detect the type from the content (PDF or page image), validate size, HMAC for dedupe, encrypt to the intake volume (fsync), create the `Document` and a `process_document` job in one transaction → `202`. A single PDF is stored as the original; page images or several files are stored as encrypted parts (`<uuid>.parts/` with a manifest). Scan sessions collect pages in `intake/scans/<session>/` and become such parts on completion.
2. **assemble**: only for parts — builds the original PDF the way scan-to-PDF software would (EXIF rotation, colour normalization, JPEG passthrough / CCITT G4 / JPEG or Flate compression, page size from the resolution), stores it encrypted as the original and deletes the parts. Details: [scanner-api.md](scanner-api.md#what-docnest-does-with-your-files).
3. **validate**: pikepdf opens the file strictly, rejects encrypted/oversized PDFs and strips active content from a processing copy. The uploaded PDF stays byte-for-byte unchanged as the original; previews, enhancement and recognition use sanitized copies.
4. **enhance**: improves scanned pages before any text recognition (`apps/processing/enhance.py`). Only pages that are one full-page raster image are touched; text/vector pages pass through unchanged. Pages with a hidden OCR text layer (scanner apps, OCRmyPDF) count as scans; rewritten pages lose that layer and are recognised again. Per page: orientation via Tesseract OSD (lossless `/Rotate` when nothing else changes); a sheet lying on a visible scanner backing is found as a shape, straightened by its own edges (refined by the text) and cut out, with backing wedges, edge shadows and corners beyond the scan area painted in the paper colour; otherwise deskew via jdeskew (Fourier-based Adaptive Radial Projection) and crop of uniform backing bands / paper-edge shadow; gentle cleanup (paper whitening, contrast, despeckle) and blank-page removal (only marks with a dark core count as content: show-through from the other side, fold creases, punch holes, edge marks and dust do not). Every step and its parameters are configurable under Settings → System and can be overridden once per reprocess. The result is stored encrypted as the *enhanced* intake copy; the original stays untouched. OCR, Docling, the VLM, the thumbnail and the page count use the enhanced version, which becomes the archive. If nothing changed, the original is used.
5. **ocr**: selectable per document. OCRmyPDF (`--skip-text`, PDF/A, deskew, rotation) produces a searchable archive and extracts text with `pdftotext`. Docling extracts Markdown plus its lossless layout/table JSON; the (enhanced) input remains the archive because Docling does not emit searchable PDF/A. Born-digital PDFs keep their embedded text (only their images are OCRed); scans are rendered with pdfium and OCRed per page, and layout regions that page OCR left empty (e.g. white text on a coloured band) get a second, filtered OCR pass. Text, structured output, and thumbnails are encrypted; the archive goes to the intake encrypted. The initial default comes from `DOCNEST_OCR_BACKEND` and can be changed under Settings → System.
6. **analyze**: user rules → the AI model's reading (optional, `apps/analysis/ai.py`: a local vision-language model in Ollama sees the first page images plus the OCR text and names sender, title (without the sender, which has its own field), date, type and 1–4 tags — preferably from the user's existing tags, new ones only as suggestions to confirm; with the model on, it replaces the classifier and keyword tagging) → known senders in the letter head → the sender found by layout/rules → known senders elsewhere in the text → classifiers → keyword knowledge; date, amounts, IBANs, references; tags; series; title. The classifiers compare words with other documents, so they decide the correspondent only when the document itself names none. Docling documents can use layout-aware sender/title rules, local VLM extraction, or a confidence-based hybrid of both; the AI model replaces the Docling VLM when switched on. Automatic fields are recomputed on every analysis; user-set fields are never changed. When the user files a document under a different correspondent, the sender as read from the letter becomes that correspondent's alias (unless it names another correspondent with documents of its own), so the next letter read the same way is filed alike; an empty correspondent left over from the misreading is removed.
7. **store**: upload original + archive to `<root>/<year>/<uuid>/` (independent of the folder, so filing never moves files), verify size and SHA-1, then delete the intake copies.
8. **index**: blind-index title, content and metadata.

Stages 2–3 (*intake*) run in an `intake_document` job and take seconds; afterwards the original and its thumbnail can be opened. It then queues one `process_document` job for stages 4–8 (*processing*), which runs them in one go. Processing runs at most as many documents at once as the concurrency setting allows; intake has a lane of its own with one slot, so new scans are taken in meanwhile; model downloads (`pull_model`) have a third lane. Every worker reports in every 30 seconds; jobs held by a worker that has not reported for two minutes (killed, e.g. for lack of memory) are taken over at once instead of waiting for their lease to run out. Waiting jobs can be cancelled from the queue popup: a document whose stored version is untouched stays as it was, one left half processed is marked failed for a later reprocess; running jobs finish their step. Jobs carry a priority: reprocessing a selection or every document runs below new scans, so an overnight batch never delays today's mail.

Each stage is idempotent; `processing_stage` records where to resume. Failures retry with exponential backoff; permanent failures (invalid PDF) are shown in the UI. If Proton Drive needs a new login, storage jobs are deferred without consuming retries. A background heartbeat renews every active job lease throughout long OCR/model inference, so slow Docling work is not mistaken for a crashed worker. The worker runs up to the live concurrency limit from Settings; the bottom-left queue popup shows waiting, active and recent jobs with elapsed time. Finished queue history is operational data and expires after 24 hours by default.

The worker also backs up the database once a day: a `backup_database` job runs `pg_dump` and uploads the dump to `<root>/backups/` in the storage backend, keeping the newest 14 (`apps/storage/backup.py`, see [operations.md](operations.md#automatic-database-backups)).

## Filing suggestions

On request only: the user selects documents (the Folders page can select every document lying directly in a folder, across pages) and chooses *Suggest filing*. A `suggest_filing` job (its own lane, so it never waits behind processing) computes a proposal (`apps/taxonomy/filing.py`); the dialog polls it and shows one card per target folder.

- **Rule:** a document only ever moves deeper below its own folder; an unfiled document may go anywhere.
- **Grouping:** same series → same sender and type, split by the first title word (“Verdienstabrechnung …” vs “Lohnsteuerbescheinigung …”) → same sender → same first title word.
- **What a folder means:** every folder gets a profile from the documents in it and its subfolders (series, senders, types, frequent title words) plus its own name. A group goes into the best matching subfolder and further down while a deeper one matches as well.
- **New folders:** groups that fit nowhere get a new subfolder (at least two documents). With an AI model chosen, one short request per folder names them — it sees the existing subfolder names and a few titles per group, may still choose an existing subfolder, and gives groups that belong together the same name, which merges them. Without a model (or when it fails) the name is the titles' common first word.
- **Years:** where the target already has year subfolders, or a new folder gets recurring documents (monthly series, titles naming a month) or documents from several years, they go into one subfolder per document year.
- **Instructions:** the user can add instructions and suggest again (and keep them as the default, encrypted in `SystemState`). A small model does not follow free-text wishes while it names folders, so the wish is read in a call of its own into rules — *these documents* (a sender, type or title words) *go into this folder* (`Wohnung/Nebenkosten`), or *stay* — plus a style for new names (“English”). Every rule must use words that are in the wish; anything else the model answers is dropped. The code applies the rules before grouping (reusing an existing folder of that name below the base), and the dialog shows how each rule was read and how many documents it took. Year folders and new folders are plain switches, not instructions.
- **Review:** each document has a picker to put it into another suggested folder (only ones below its own folder) or leave it where it is.

The proposal stores only document UUIDs and folder names (titles stay encrypted on the documents) and expires after a day. Applying it creates the folders and moves the documents as user decisions; the server enforces the downward-only rule again.

## Assistant

On a document, a folder (its documents directly in it) or a selection, the user opens the *Assistant*, unticks documents they want left out and picks an operation: consistent names, filing suggestions (the dialog above) or custom. An `assist` job (the same lane as filing suggestions) computes a proposal (`apps/assist/tasks.py`); the dialog polls it, shows progress and can stop it. The result is grouped — one group per title pattern or per rule — and lists, per document, the old and the new value and whether it is proposed. The user ticks, may edit new titles and senders, and applies: the web app sends ordinary document updates, so learning, reindexing and the audit log work as for manual edits. Nothing is changed by the job itself.

The model is small and slow, so it is asked for one small, checkable thing; the code does the rest:

- **Consistent names:** documents are grouped like filing suggestions group them; a lone document among groups is left alone. Per group one request asks for a title pattern with date placeholders (`Verdienstabrechnung YYYY-MM`); the code fills in each document's date, drops the day when no two documents share a month, and numbers duplicates. A pattern the user wrote — in quotes or as capitalised words around the placeholders (“… als Verdienstabrechnung YYYY/MM bitte”) — is taken from their words by the code and needs no request; the model could not copy it reliably. Without a model the pattern is the titles' common first word with `YYYY-MM`.
- **Custom:** one request turns the wish into rules — *tag*, *sender*, *type* or *title*, each with a value. The value must be in the wish (a type must be one of the known types), and the word right before it decides what it is (“das Tag Energie”), since the model mixes that up. Which documents a rule is about is the code's call, because the model answers “all” every time: the other words of the wish's clause that name some of the selected documents (sender, type, title words, also inside compounds), widened to the documents that belong with them (“Gehaltsabrechnungen” names one payslip and so all of them). Words that name none leave the rule unticked with a note; no such words, or “alle”, mean all.

Instruction and result are encrypted (`AssistTask`, AES-GCM) and expire after a day.

### Overnight reviews and page changes

Reviews have their own worker lane, encrypted checkpoints and journal. They prepare page fingerprints, run deterministic checks, read documents into reusable encrypted notes, propose coherent names, critique findings and optionally explore with bounded read, compare, search and propose tools. Model access is local through Ollama; proposals never execute writes. An installed model is fixed for the run. The deadline limits model requests; cancellation produces a report of completed work. Model outages defer the job; terminal failures retain partial findings. Finished review reports expire after 60 days; pending and running reviews are retained.

Page fingerprints combine text shingles, numeric tokens and image hashes. Similar wording with different numeric data does not qualify as the same page. Printed page marks suggest split or incomplete scans; these remain hypotheses for human review. Notes are reused only for the same text hash and model. Fingerprints, page thumbnails, notes, journals, checkpoints and reports are encrypted at rest.

The page editor and assistant both use `documents.alterations`: a composition specifies physical archive pages and ordered outputs. `Document.page_view` supplies a lightweight Enhanced presentation: blank pages are hidden automatically and same-source hide/reorder edits retain identity without rewriting PDFs or running OCR. Splits keep the first single-source output's identity; only extra parts and multi-source outputs create new documents. These reuse processed PDF pages and text layers and run only storage/indexing. Superseded sources go to recoverable trash. An existing unrelated document is never silently adopted as an output. Encrypted `Alteration` entries record page views, provenance and metadata changes. Undo restores page presentations, trashes additional outputs and restores sources, rejecting incompatible later changes or active processing. No purge endpoint exists. See [the operation rules](document-operations.md) and [the review guide](document-review.md).

## Email inbox

Under Settings → Email the user connects an IMAP mailbox meant only for DocNest (SSL/TLS or STARTTLS; certificate checks can be switched off for a local bridge such as Proton Mail Bridge; the password is encrypted at rest; saving asks for the account password again). The worker queues a `fetch_mail` job at the configured interval (`apps/mail/inbox.py`):

- Only mail whose `From` address — or its `@domain` — is on the **allowlist** is imported; with an empty list nothing is. Other mail stays in the mailbox untouched and is counted as ignored.
- Each email becomes **one document**: every attached PDF or picture (pictures under 400 px are logos and are skipped), in order, then the email rendered as PDF pages (headers, the attachments with the pages they are on, text; HTML is reduced to text, never rendered). The parts are assembled like a multi-file scan. Attachments come first so the preview and the analysis see the actual letter, not the email around it. The document goes through the normal processing, is never filed into a folder, and is linked to the stored email (subject, sender and text encrypted), which the document page shows.
- The AI model reads the document together with the email's subject and text (including the forwarded headers), so it can tell the original sender from the person who forwarded it.
- Imported messages are deleted from the mailbox. An HMAC of the Message-ID prevents a second import if the deletion failed; an interrupted import resumes, the files already taken in being recognised as duplicates.

## Paper originals

Scanner uploads are marked as having a paper original (web uploads can be marked by hand). Under *Paper* the user creates physical locations (nested, each with a capacity in sheets) and periodically puts away everything not yet placed: the batch goes on top of the location's stack, inside the batch in scan order with the newest on top. A document's position (documents/sheets above and below, its neighbours, ≈ depth at 0.1 mm per sheet, one sheet per page of the original) is computed from that order and shown with a binder pictogram on the document page.

An upload can also name the place itself, so putting away by hand is only needed for scans that did not: a scanner sends `paper_location=Cabinet/Binder 3` (missing locations are created, as for folder paths) and the document arrives already on top of that stack; the web upload dialog offers the same as a location picker. `no_paper=true` says there is no sheet to keep — born digital, or thrown out after scanning — and keeps the document out of the *Put away* queue. Saying both is rejected. A document whose paper original is discarded later is switched to *No paper original* on the document page, which clears its location.

## Design decisions

- **Blind index instead of plaintext full-text search** — see [security.md](security.md).
- **In-house job queue** on PostgreSQL (`SELECT … FOR UPDATE SKIP LOCKED`, leases, `LISTEN/NOTIFY`) — no extra broker.
- **AI analysis through Ollama** rather than in-process: any model can be chosen and downloaded from Settings, a GPU is used when present, and the application image stays small. It sees one document at a time, so it cannot carry over details from other files.
- **Local-only optional VLM** — deterministic analysis remains the default for small hardware; the version-pinned Docling extraction model is downloaded into a persistent cache on demand and never receives document data over the network.
- **Naive Bayes over hashed features** (instead of scikit-learn) — small, dependency-free, and the model contains no plaintext.
- **Preserve originals and identity** — same-document page edits change only the Enhanced presentation; truly additional or merged documents reuse processed pages. Removed or superseded sources remain in recoverable trash with original files and history intact.
- **One container** with web and worker under supervisord, as requested in the vision; the image can also run `web` or `worker` alone.
