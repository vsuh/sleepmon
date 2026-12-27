package com.example.sleepmonitorsync

import com.example.sleepmonitorsync.VersionedLog

import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.FormBody
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import com.example.sleepmonitorsync.band.BandCredentials
import com.example.sleepmonitorsync.band.XiaomiBandClassicConnection
import com.example.sleepmonitorsync.band.activity.ActivitySample
import com.example.sleepmonitorsync.band.activity.SleepAwakenings
import com.example.sleepmonitorsync.band.activity.SleepDetailsParser

object SyncHelper {
    /**
     * Fetches accumulated activity directly from the Xiaomi band over Classic SPP and
     * uploads the decoded daily aggregates to /sync.
     *
     * The band is the source of truth for steps/heart-rate in the new pipeline.
     * The direct Xiaomi SPP path also requests the band's "past" activity set after
     * "today"; the returned subtype=8 sleep record is mapped to its local wake-up date
     * and contributes sleep duration, awakenings, and sleep-window heart rate.
     */
    suspend fun performBandSync(
        context: android.content.Context,
        primaryUrl: String,
        backupUrl: String,
        pin: String,
        refreshAlco: Boolean = false,
        onStatus: (String) -> Unit
    ): Boolean {
        return XiaomiBandClassicConnection.withExclusiveSppOperation {
            BandConnectionDiagnostics.record(context, "sync_started")
            VersionedLog.i(TAG, "=== " + AppVersion.buildTag("HCI-bound sleep past-fetch; diagnostics") + " ===")
            VersionedLog.i(TAG, "Xiaomi SPP operation lock acquired")
            val credentials = BandCredentials.load(context)
        val authKey = credentials.authKeyHex.trim().removePrefix("0x").removePrefix("0X")
        if (authKey.length != 32 || authKey.any { it.digitToIntOrNull(16) == null }) {
            val msg = "⚠️ Xiaomi auth key не задан. Откройте Настройки → Xiaomi Band и введите 32 hex-символа."
            VersionedLog.w(TAG, msg)
            onStatus(msg)
            return@withExclusiveSppOperation false
        }

        val connection = XiaomiBandClassicConnection(context, credentials)
        // true once the band answered auth + fetch; later failures (server/ACK) are not band problems
        var bandReached = false
        try {
            onStatus("🔗 Подключаюсь к Xiaomi Band...")
            BandConnectionDiagnostics.record(context, "auth_started")
            val auth = connection.authenticate()
            if (auth.isFailure) {
                BandConnectionDiagnostics.record(context, "auth_failed")
                val msg = "❌ Xiaomi auth: ${auth.exceptionOrNull()?.message}"
                WorkManagerDiagnostics.recordBandProblem(context, msg)
                VersionedLog.e(TAG, msg, auth.exceptionOrNull())
                onStatus(msg)
                return@withExclusiveSppOperation false
            }

            BandConnectionDiagnostics.record(context, "auth_succeeded")
            onStatus("📥 Загружаю накопившиеся данные с браслета...")
            BandConnectionDiagnostics.record(context, "fetch_started")
            val fetch = connection.fetchActivityData()
            if (fetch.isFailure) {
                BandConnectionDiagnostics.record(context, "fetch_failed")
                val msg = "❌ Xiaomi fetch: ${fetch.exceptionOrNull()?.message}"
                WorkManagerDiagnostics.recordBandProblem(context, msg)
                VersionedLog.e(TAG, msg, fetch.exceptionOrNull())
                onStatus(msg)
                return@withExclusiveSppOperation false
            }

            val result = fetch.getOrThrow()
            BandConnectionDiagnostics.record(context, "fetch_succeeded", "files=" + result.filesReceived)
            bandReached = true
            WorkManagerDiagnostics.recordBandOk(context)
            VersionedLog.i(TAG, "Xiaomi fetch result: received=${result.filesReceived}, failed=${result.filesFailed}, unsupported=${result.filesUnsupported}, sleep=${result.sleepSummaries.size}, minuteSamples=${result.perMinuteSamples.size}, dailySummaries=${result.dailySummaries.size}")
            if (result.unsupportedFileDescriptions.isNotEmpty()) {
                VersionedLog.w(TAG, "Unsupported activity files: ${result.unsupportedFileDescriptions.size}")
            }
            onStatus("📊 Получено файлов: ${result.filesReceived}, минутных записей: ${result.perMinuteSamples.size}, daily-summary: ${result.dailySummaries.size}, sleep-файлов: ${result.sleepSummaries.size}, unsupported: ${result.filesUnsupported}")

            val days = aggregateBandSamples(context, result.perMinuteSamples, result.dailySummaries, result.sleepSummaries, onStatus)
            if (days.isNotEmpty()) {
                SyncQueue.enqueue(
                    context,
                    days.map { day ->
                        SyncQueue.PendingDay(
                            date = day.date.toString(),
                            sleepHours = day.sleepHours,
                            pulseAvgDay = day.pulseAvgDay,
                            pulseAvgSleep = day.pulseAvgSleep,
                            stepsTotal = day.stepsTotal,
                            sleepAwakenings = day.sleepAwakenings,
                            awakeningDetails = day.awakeningDetails,
                        )
                    },
                    connection.pendingAckFileIds(),
                )
                onStatus("💾 Локальная очередь: сохранено ${days.size} дн.")
            }

            val pending = SyncQueue.load(context)
            var resolvedUrl: String? = null
            var resolvedCookie: String? = null
            if (refreshAlco || pending.days.isNotEmpty()) {
                val resolved = resolveActiveServer(primaryUrl, backupUrl, pin, onStatus)
                resolvedUrl = resolved.first
                resolvedCookie = resolved.second
                if (refreshAlco) {
                    val alcoByDate = try {
                        fetchServerAlco(resolved.first, resolved.second)
                    } catch (e: Exception) {
                        VersionedLog.e(TAG, "Cannot refresh alco flags: ${e.message}", e)
                        emptyMap()
                    }
                    if (alcoByDate.isNotEmpty()) SyncHistory.updateAlco(context, alcoByDate)
                }
            }

            if (pending.days.isEmpty()) {
                onStatus("ℹ️ Нет данных для отправки на сервер")
                return@withExclusiveSppOperation true
            }

            BandConnectionDiagnostics.record(context, "server_upload_started", "days=" + pending.days.size)
            val activeUrl = resolvedUrl ?: throw Exception("Server URL not resolved")
            val cookie = resolvedCookie ?: throw Exception("Server cookie not resolved")
            val successfulDays = mutableListOf<SyncHistory.Day>()
            for (day in pending.days.sortedBy { it.date }) {
                val saved = postToServer(activeUrl, cookie, day.date, day.sleepHours, day.pulseAvgDay,
                    day.pulseAvgSleep, day.stepsTotal, day.sleepAwakenings)
                successfulDays += SyncHistory.Day(
                    date = saved.date,
                    sleepHours = saved.sleepHours,
                    pulseAvgDay = saved.pulseAvgDay,
                    pulseAvgSleep = saved.pulseAvgSleep,
                    stepsTotal = saved.stepsTotal,
                    sleepAwakenings = saved.sleepAwakenings,
                    alco = saved.alco,
                    awakeningDetails = day.awakeningDetails,
                )
                onStatus("✅ ${day.date}: шаги ${saved.stepsTotal}, пульс ${saved.pulseAvgDay}")
            }

            BandConnectionDiagnostics.record(context, "server_upload_succeeded", "days=" + successfulDays.size)
            BandConnectionDiagnostics.record(context, "ack_started")
            if (!connection.acknowledgeFileIds(pending.fileIds)) {
                BandConnectionDiagnostics.record(context, "ack_failed")
                onStatus("⚠️ Сервер принял данные, но ACK браслету не удалось; локальная очередь сохранена для повтора.")
                return@withExclusiveSppOperation false
            }

            BandConnectionDiagnostics.record(context, "ack_succeeded")
            SyncHistory.record(context, successfulDays)
            SyncQueue.clear(context)
            onStatus("═══ Xiaomi sync завершён: ${pending.days.size} дн.; очередь очищена")
            return@withExclusiveSppOperation true
        } catch (e: Exception) {
            BandConnectionDiagnostics.record(context, "sync_failed")
            VersionedLog.e(TAG, "❌ Xiaomi sync failed: ${e.message}", e)
            if (!bandReached && e !is kotlinx.coroutines.CancellationException) {
                WorkManagerDiagnostics.recordBandProblem(
                    context,
                    "❌ Xiaomi sync: " + (e.localizedMessage ?: e::class.java.simpleName)
                )
            }
            onStatus("❌ Xiaomi sync: ${e.localizedMessage}")
            return@withExclusiveSppOperation false
        } finally {
            BandConnectionDiagnostics.record(context, "sync_finished")
            connection.disconnect()
            VersionedLog.i(TAG, "═══ Xiaomi sync session finished")
            }
        }
    }

    private data class BandDayAggregate(
        val date: LocalDate,
        val stepsTotal: Int,
        val pulseAvgDay: Int,
        val pulseAvgSleep: Int = 0,
        val sleepHours: Double = 0.0,
        val sleepAwakenings: Int = 0,
        val awakeningDetails: List<SleepAwakenings.Detail> = emptyList(),
    )

    private fun aggregateBandSamples(
        context: android.content.Context,
        samples: List<ActivitySample>,
        summaries: List<com.example.sleepmonitorsync.band.activity.DailySummary>,
        sleepSummaries: List<SleepDetailsParser.SleepSummary>,
        onStatus: (String) -> Unit,
    ): List<BandDayAggregate> {
        val unique = samples.groupBy { it.timestampSeconds }
            .mapValues { (_, sameMinute) ->
                sameMinute.firstOrNull { it.steps != null || it.heartRate != null } ?: sameMinute.first()
            }
            .values

        // Whole-day waking pulse needs the WHOLE day, but the band sends each minute file once.
        // HrHistory keeps every sample we ever received (idempotent by timestamp) plus the known
        // sleep windows, so the average below does not depend on what this particular sync fetched.
        val hrHistory = HrHistory.mergeAndLoad(
            context,
            unique,
            sleepSummaries.map { it.bedTimeSeconds to it.wakeupTimeSeconds },
        )
        val hrHistoryByDay = hrHistory.hr.entries.groupBy {
            Instant.ofEpochSecond(it.key.toLong()).atZone(ZoneId.systemDefault()).toLocalDate()
        }

        val byDay = unique.groupBy {
            Instant.ofEpochSecond(it.timestampSeconds.toLong()).atZone(ZoneId.systemDefault()).toLocalDate()
        }
        val summaryByDay = summaries.associateBy {
            Instant.ofEpochSecond(it.timestampSeconds.toLong()).atZone(ZoneId.systemDefault()).toLocalDate()
        }
        // Sleep belongs to the local date on which the user woke up.
        // A day can contain several Xiaomi sleep files (for example the main night
        // plus a short nap). Keep the longest session for that wake-up date so a short
        // nap cannot overwrite the main night's duration, pulse, or awakenings.
        val sleepByDay = sleepSummaries
            .groupBy {
                Instant.ofEpochSecond(it.wakeupTimeSeconds.toLong()).atZone(ZoneId.systemDefault()).toLocalDate()
            }
            .mapValues { (_, sessions) ->
                sessions.maxByOrNull { session ->
                    val bed = session.bedTimeSeconds.toLong()
                    val wake = session.wakeupTimeSeconds.toLong()
                    if (wake > bed) wake - bed else session.sleepDurationMinutes.toLong().coerceAtLeast(0L) * 60L
                }!!
            }
        // A daily summary is an authoritative whole-day step counter. Some real band
        // syncs provide a summary file even when the per-minute details contain no
        // usable step samples, so include summary-only dates and use summary.steps as
        // the fallback instead of silently uploading zero steps.
        val dates = (byDay.keys + summaryByDay.keys + sleepByDay.keys).toSortedSet()

        return dates.map { date ->
            val daySamples = byDay[date].orEmpty()
            val sleep = sleepByDay[date]
            val sampledTotalSteps = daySamples.sumOf { it.steps ?: 0 }
            val summary = summaryByDay[date]
            // The Xiaomi daily summary is the authoritative whole-day counter.
            // Minute details may contain only partial/duplicate slices, so they
            // must not override the summary when it is available.
            val stepsTotal = summary?.steps?.coerceAtLeast(0) ?: sampledTotalSteps
            // pulse_avg_day = waking HR over the whole day: every stored minute sample of this
            // date that is not inside any known sleep window (a window can start the day before).
            val dayHr = hrHistoryByDay[date].orEmpty()
            val awakeHr = dayHr.filter { !hrHistory.isAsleep(it.key) }.map { it.value }
            val pulse = when {
                awakeHr.isNotEmpty() -> awakeHr.average().toInt()
                dayHr.isNotEmpty() -> 0 // only night data so far: no waking pulse yet (server keeps the old value)
                else -> summary?.hrAvg ?: 0
            }

            // Sleep summaries are keyed by wake-up date, so the sleep interval may
            // start on the previous calendar day. Use all decoded minute samples,
            // not only daySamples, to include the pre-midnight part of the night.
            // Prefer the sleep file's RR-derived pulse. Fall back to minute activity HR
            // only for old or partial sleep files without RR packets.
            val sleepPulse = sleep?.pulseAvgSleep?.takeIf { it > 0 } ?: if (sleep != null) {
                val sleepStart = sleep.bedTimeSeconds.toLong()
                val wakeTime = sleep.wakeupTimeSeconds.toLong()
                val historyHr = hrHistory.hr.entries
                    .asSequence()
                    .filter { it.key.toLong() >= sleepStart && it.key.toLong() < wakeTime }
                    .map { it.value }
                    .filter { it in 30..220 }
                    .toList()
                val currentHr = unique.asSequence()
                    .filter { it.timestampSeconds.toLong() >= sleepStart && it.timestampSeconds.toLong() < wakeTime }
                    .mapNotNull { it.heartRate?.takeIf { bpm -> bpm > 0 } }
                    .toList()
                when {
                    historyHr.size >= 3 -> historyHr.average().toInt()
                    currentHr.isNotEmpty() -> currentHr.average().toInt()
                    else -> 0
                }
            } else {
                0
            }

            VersionedLog.i(TAG, "📊 $date: pulse_day=$pulse BPM (waking samples=${awakeHr.size}/${dayHr.size}), pulse_sleep=$sleepPulse BPM")

            BandDayAggregate(
                date = date,
                stepsTotal = stepsTotal,
                pulseAvgDay = pulse,
                pulseAvgSleep = sleepPulse,
                // The Xiaomi type=16 summary duration may cover only detected sleep stages.
                // The file header's bedTime/wakeupTime represents the actual sleep session window.
                // Prefer that window and keep the summary duration only as a fallback for invalid timestamps.
                sleepHours = sleep?.let {
                    val bedWakeMinutes = if (it.wakeupTimeSeconds > it.bedTimeSeconds) {
                        (it.wakeupTimeSeconds.toLong() - it.bedTimeSeconds.toLong()) / 60L
                    } else {
                        0L
                    }
                    val durationMinutes = if (bedWakeMinutes > 0L) {
                        bedWakeMinutes
                    } else {
                        it.sleepDurationMinutes.toLong().coerceAtLeast(0L)
                    }
                    VersionedLog.i(
                        TAG,
                        "📊 $date: sleep duration source=" +
                            (if (bedWakeMinutes > 0L) "bed..wake" else "summary") +
                            ", bedWake=" + bedWakeMinutes + "m, summary=" +
                            it.sleepDurationMinutes + "m, used=" + durationMinutes + "m"
                    )
                    durationMinutes / 60.0
                } ?: 0.0,
                // v106: an awakening counts as "got up" when its segment lasts 15+ minutes (or 10+ steps are
                // recorded); falls back to the band's wake count when the stage list is unusable.
                // The per-segment details also go to the sync log window via onStatus.
                sleepAwakenings = sleep?.let { SleepAwakenings.resolve(it, unique, onStatus) } ?: 0,
                awakeningDetails = sleep?.let { SleepAwakenings.evaluate(it, unique).decisions.map { d -> d.toDetail() } } ?: emptyList(),
            )
        }
    }
    private val TAG = AppVersion.logTag("SyncHelper")
    private const val FALLBACK_TIMEOUT_SECONDS = 5L

    /**
     * Tries [primaryUrl] first (with a short timeout), falls back to [backupUrl] on
     * timeout/failure. Returns the URL that worked plus the session cookie from login.
     * Throws if neither server is reachable.
     */
    private suspend fun resolveActiveServer(
        primaryUrl: String,
        backupUrl: String,
        pin: String,
        onStatus: (String) -> Unit
    ): Pair<String, String> {
        val candidates = listOf(primaryUrl, backupUrl).filter { it.isNotBlank() }
        var lastError: Exception? = null

        for ((idx, url) in candidates.withIndex()) {
            try {
                VersionedLog.d(TAG, "Attempting server ${idx + 1}/${candidates.size}: $url")
                val cookie = login(url, pin)
                VersionedLog.d(TAG, "✅ Login successful to $url")
                return url to cookie
            } catch (e: Exception) {
                VersionedLog.w(TAG, "❌ Server $url failed: ${e.message}")
                onStatus("⚠️ $url недоступен, пробую следующий...")
                lastError = e
            }
        }

        val errMsg = "❌ All servers failed: ${lastError?.message}"
        VersionedLog.e(TAG, errMsg)
        throw Exception(errMsg)
    }

    private suspend fun login(url: String, pin: String): String =
        kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val cookieStore = mutableListOf<Cookie>()
            val okClient = OkHttpClient.Builder()
                .followRedirects(true)
                .cookieJar(object : CookieJar {
                    override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
                        cookieStore.removeAll { it.name == "session_pin" && it.domain == url.host }
                        cookieStore.addAll(cookies)
                    }

                    override fun loadForRequest(url: HttpUrl): List<Cookie> =
                        cookieStore.filter { it.matches(url) }
                })
                .connectTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                .readTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                .callTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                .build()
            val loginBody = FormBody.Builder().add("pin", pin).build()
            val loginReq = Request.Builder().url("$url/login").post(loginBody).build()
            val loginResp = okClient.newCall(loginReq).execute()
            val setCookieHeader = loginResp.header("Set-Cookie")
            val finalUrl = loginResp.request.url
            val bodyPreview = loginResp.peekBody(512).string().replace("\n", " ").replace("\r", " ")
            VersionedLog.d(TAG, "Login response: HTTP ${loginResp.code}, setCookie=${setCookieHeader != null}")
            val cookie = cookieStore.firstOrNull { it.name == "session_pin" }?.let {
                "session_pin=" + it.value
            } ?: throw Exception("Login failed: HTTP " + loginResp.code + ", finalUrl=" + finalUrl + ", session cookie missing")
            loginResp.close()
            cookie
        }

    /**
     * Average heart rate over [start, end). Returns 0 if there's no data
     * in that window (e.g. no sleep session found, or genuinely no samples).
     */
    private data class ServerSyncResult(
        val date: String,
        val sleepHours: Double,
        val pulseAvgDay: Int,
        val pulseAvgSleep: Int,
        val stepsTotal: Int,
        val sleepAwakenings: Int,
        val alco: Boolean,
    )

    private suspend fun fetchServerAlco(baseUrl: String, cookie: String): Map<String, Boolean> =
        kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val client = OkHttpClient.Builder()
                .connectTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                .readTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                .callTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                .build()
            val today = LocalDate.now()
            val result = mutableMapOf<String, Boolean>()
            var failed = false
            for (offset in 0 until 10) {
                val date = today.minusDays(offset.toLong()).toString()
                val req = Request.Builder()
                    .url("$baseUrl/api/note?date=$date")
                    .addHeader("Cookie", cookie)
                    .get()
                    .build()
                client.newCall(req).execute().use { resp ->
                    if (resp.code == 404) return@use
                    if (!resp.isSuccessful) {
                        failed = true
                        return@use
                    }
                    val body = resp.body?.string().orEmpty()
                    if (body.isNotEmpty()) {
                        val json = JSONObject(body)
                        result[date] = json.optBoolean("alco", false)
                    }
                }
                if (failed) break
            }
            if (failed) emptyMap() else result
        }

    private suspend fun postToServer(
        baseUrl: String,
        cookie: String,
        date: String,
        sleep: Double,
        hrDay: Int,
        hrSleep: Int,
        stepsTotal: Int,
        sleepAwakenings: Int
    ): ServerSyncResult {
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            try {
                val client = OkHttpClient.Builder()
                    .connectTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                    .readTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                    .callTimeout(FALLBACK_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                    .build()

                val syncBody = FormBody.Builder()
                    .add("date", date)
                    .add("sleep_hours", sleep.toString())
                    .add("pulse_avg_day", hrDay.toString())
                    .add("pulse_avg_sleep", hrSleep.toString())
                    .add("steps_total", stepsTotal.toString())
                    .add("sleep_awakenings", sleepAwakenings.toString())
                    .build()

                val syncReq = Request.Builder()
                    .url("$baseUrl/sync")
                    .addHeader("Cookie", cookie)
                    .post(syncBody)
                    .build()

                VersionedLog.d(TAG, "Sending POST to $baseUrl/sync for $date")
                val syncResp = client.newCall(syncReq).execute()

                if (syncResp.isSuccessful) {
                    val responseBody = syncResp.body?.string().orEmpty()
                    val json = JSONObject(responseBody)
                    VersionedLog.i(TAG, "✅ Server accepted data for $date (HTTP ${syncResp.code})")
                    return@withContext ServerSyncResult(
                        date = json.getString("date"),
                        sleepHours = json.getDouble("sleep_hours"),
                        pulseAvgDay = json.getInt("pulse_avg_day"),
                        pulseAvgSleep = json.getInt("pulse_avg_sleep"),
                        stepsTotal = json.getInt("steps_total"),
                        sleepAwakenings = json.getInt("sleep_awakenings"),
                        alco = json.optBoolean("alco", false),
                    )
                } else {
                    throw Exception("Server returned HTTP ${syncResp.code}")
                }
            } catch (e: Exception) {
                VersionedLog.e(TAG, "❌ Failed to post to server: ${e.message}", e)
                throw Exception("Failed to post data to server for $date: ${e.message}")
            }
        }
    }
}