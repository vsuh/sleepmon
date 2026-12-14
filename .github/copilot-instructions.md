# Sleep Monitor repository instructions

## Repository layout

- `app/` — FastAPI server, storage backends, Obsidian REST integration, Jinja templates, static files, and note/index helpers.
- `android_sync_app/` — Jetpack Compose Android client that reads Xiaomi band data, queues synchronization locally, uploads it to the server, and confirms received files.
- `tests/` — Python `unittest` suite.
- `tools/dbtool/` — SQLite/Obsidian backup and restore container.
- `docker-compose.yml` — app, Obsidian Local REST API, and dbtool services.

Read `task.md` before starting work. For vault and prior-project context, also read `AI_CONTEXT.md` in `20-areas/Development/sleep-monitor/` and the latest relevant entries in `20-areas/Development/sleep-monitor/daily-log/`. Do not rely on `task.md` as a substitute for the current files and Git state.

## Commands

Run Python commands from the repository root.

```powershell
py -3.11 -m pip install -r app/requirements.txt
py -3.11 -m unittest discover -s tests -v
py -3.11 -m unittest tests.test_storage_merge
py -3.11 -m unittest tests.test_write_paths.WritePathTests.test_sync_new_note_gets_template_block
```

For a normal full test run, use:

```powershell
python -m unittest discover -s tests -v
```

The server can be run locally from the repository root:

```powershell
python -m pip install -r app/requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8011
```

Docker deployment:

```powershell
docker compose up -d
docker compose up -d --build app
docker compose logs -f app
```

There is no configured Python linter. Android lint/test commands from `android_sync_app/` are:

```powershell
.\gradlew.bat testDebugUnitTest
.\gradlew.bat testDebugUnitTest --tests "com.example.sleepmonitorsync.SomeTest"
.\gradlew.bat lintDebug
.\gradlew.bat assembleRelease
```

Do not build or install the APK during routine backend work. On a Windows machine, the user-facing release flow is `build-release-install.bat`; it builds, verifies, and installs `android_sync_app/app/build/outputs/sleepmon/sleepmon.apk`.

## Architecture

The runtime data flow is:

```text
Xiaomi Smart Band
  -> Android app (Bluetooth Classic SPP/activity files)
  -> FastAPI /sync
  -> selected storage backend
  -> Obsidian note or SQLite row
```

`app/main.py` owns HTTP routes and web-session behavior. Important endpoints are:

- `/login`, `/logout` — PIN-backed web sessions.
- `/save` — merges changes made in the web form with the current stored note.
- `/sync` — receives Android data and updates only automatic fields while preserving manual fields.
- `/api/note` — read-only JSON note access for the session.
- `/api/storage/sync` — manual reconciliation of the configured month.
- `/history` — 15-day server-rendered summary.

`app/storage.py` selects the primary backend from `STORAGE_SERVICE=sqlite|obsidian`. The selected backend is authoritative for `/save` and `/sync`; the other backend participates in monthly reconciliation. `STORAGE_SERVICE` is read at module load, so test or process configuration must happen before imports where relevant.

`app/obsidian.py` is the only application module that talks to Obsidian Local REST API. Obsidian operations require `OBSIDIAN_BASE_URL` and `OBSIDIAN_API_KEY`. A 404 means that a note is known to be absent; network/HTTP/plugin failures raise `ObsidianFetchError` and must not be interpreted as "new note".

SQLite data lives at `SLEEPMON_SQLITE_PATH`, normally `/data/sleepmon.db` in Docker. SQLite reconciliation metadata is stored in the same database.

Daily notes use `55-sleepmon/<YYYY>/<MM>/<YYYY-MM-DD>.md`. The YAML frontmatter stores metrics and manual fields; `## Заметки` contains the dataview block and user text. `app/note_template.py`, `app/notes_view.py`, and `app/indexes.py` define the template, block placement, and monthly/yearly index behavior.

The Android app has a durable `SyncQueue` and `SyncWorker`/`WorkManager` flow. It accepts activity/sleep files from the band, uses the server for persisted data, and removes/ACKs queued files only after a complete successful server upload cycle. `AppVersion.kt` is the single source of truth for Android `versionCode` and `versionName`; the Gradle build derives them from `AppVersion.NUMBER`.

## Key conventions

- Reconciliation must preserve manual fields: `alco`, `well_being`, `sleep_quality`, and the free-text note body. Automated metrics are `sleep_hours`, `sleep_awakenings`, `pulse_avg_sleep`, `pulse_avg_day`, and `steps_total`.
- `/sync` must merge against fresh backend content, not `NOTE_CACHE`. `NOTE_CACHE` is only for UI display and cannot safely support merge writes.
- When Obsidian and SQLite disagree, `STORAGE_SERVICE` wins for the reconciliation source, except that Obsidian-owned manual fields and note body are protected when SQLite is primary.
- Every storage write passes through `_save_note()`/the dataview helpers so a valid summary block is present. Existing dataview blocks must not be duplicated or moved unexpectedly.
- `ensure_indexes()` is best-effort and must not prevent the daily note write. Existing index notes are never overwritten.
- For note reads, distinguish an actual 404 from every read failure. Do not write/merge on an unknown read state.
- HTML responses are marked `no-store`; static stylesheet URLs use the MD5-derived `static_version` so clients do not retain stale styles.
- FastAPI startup runs recent-month reconciliation in a background task. Obsidian or backend failures retry shortly and must not crash the app.
- Android's `SyncQueue` is a durable outbox: do not clear it before successful server synchronization and final ACK. Server upload or ACK failure leaves data queued.
- Night sleep parsing uses the actual long sleep session, then timestamps bed/wake and fallback rules. Sleep duration, pulse, and awakening data must not be changed without concrete band/log evidence.
- For daily summaries, the daily summary data is authoritative for `steps_total` when available. Sleep pulse comes from the sleep HR block inside the bed/wake interval, not a generic type=10 block.
- For nocturia statistics, count a night toilet trip as an awakening. Mere in-bed motion or a wake without stepping/getting up to the toilet is not an awakening.
- Android SPP/auth/protocol code, cloud probe code, and Xiaomi parser provenance require caution. Do not change secure auth or protocol framing without actual Logcat/device evidence.
- Do not print or commit `.env`, `credentials.json`, `token.json`, signing properties, keystore files, Xiaomi keys, PINs, or MAC addresses.
- When Android `AppVersion.kt` changes, update `NUMBER` and `DATE` together. Never lower `NUMBER`. The repository convention is to add the APK version tag after a commit: `git tag v<NUMBER>` and `git push origin v<NUMBER>`.
- Commit/checkout/build claims must be stated only after the relevant command or user verification confirms them.
