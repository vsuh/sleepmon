package com.example.sleepmonitorsync.band.activity

import com.example.sleepmonitorsync.AppVersion
import com.example.sleepmonitorsync.VersionedLog
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

/**
 * Real awakenings (got out of bed) versus restlessness.
 *
 * The sleep file carries stage packets (type 0x11): a sequence of 2-byte pairs
 * `[stage][minutes]` laid end to end from bedtime (stage high nibble 0 = awake, 1 and 2 = sleep
 * stages). Verified on real captures: the minutes add up to (wake - bed) / 60 and the number of
 * awake pairs equals the wake count of the type 0x10 summary. The file holds several revisions of
 * the night; the longest packet is the final one.
 *
 * The ONLY criterion for a real getting-up (nocturia) is the step count: an awakening counts when
 * at least [MIN_STEPS] steps were recorded during the awake segment or within [WINDOW_SECONDS]
 * after it. Segment duration is NOT a criterion (owner's decision 30.12.2026, retiring the former
 * "15 minutes OR 10 steps" rule): a long in-bed wake without steps is just restlessness.
 *
 * The per-minute activity file DOES record night steps during awake segments (night 10->11.12,
 * v107: a 6-minute segment at 03:22 carried 36 steps = 20+16 per minute). The older claim that the
 * band records no steps while asleep referred to the daily summary counter (night 28->29.11 it
 * stayed at 134 although the owner walked about 50 steps at 09:06) — a different data source.
 * Turning over yields 0 steps in the per-minute samples, so steps separate it from a toilet trip.
 * Steps and heart rate of every segment are logged for further threshold calibration.
 */
object SleepAwakenings {

    const val MIN_STEPS = 10
    const val WINDOW_SECONDS = 120

    private val TAG = AppVersion.logTag("SleepAwakenings")

    data class Awakening(val startSeconds: Int, val durationMinutes: Int)

    enum class Reason {
        /**
         * Legacy: produced only by the retired 15-minute rule. No longer assigned to new
         * segments; kept so details persisted by older app versions still parse and display.
         */
        LONG_SEGMENT,

        /** At least [MIN_STEPS] steps were recorded during the segment or its step window. */
        STEPS,

        /** Fewer than [MIN_STEPS] steps: the sleeper just turned over. */
        TURNED_OVER,
    }

    data class Decision(
        val awakening: Awakening,
        val steps: Int,
        val heartRateAvg: Int?,
        val heartRateMax: Int?,
        val reason: Reason,
    ) {
        val counted: Boolean get() = reason != Reason.TURNED_OVER

        fun toDetail(): SleepAwakenings.Detail = SleepAwakenings.Detail(
            startSeconds = awakening.startSeconds,
            durationMinutes = awakening.durationMinutes,
            steps = steps,
            heartRateAvg = heartRateAvg,
            heartRateMax = heartRateMax,
            reason = reason,
            counted = counted,
        )
        }

        /** Persisted per-segment data used to compute the awakening count. */
        data class Detail(
            val startSeconds: Int,
            val durationMinutes: Int,
            val steps: Int,
            val heartRateAvg: Int?,
            val heartRateMax: Int?,
            val reason: Reason,
            val counted: Boolean,
        )

        fun detailsToJson(details: List<Detail>): JSONArray = JSONArray().apply {
            details.forEach { put(it.toJson()) }
        }

        fun parseDetails(json: JSONArray?): List<Detail> {
            if (json == null) return emptyList()
            return buildList {
                for (i in 0 until json.length()) {
                    val o = json.getJSONObject(i)
                    add(
                        Detail(
                            startSeconds = o.optInt("start", 0),
                            durationMinutes = o.optInt("duration", 0),
                            steps = o.optInt("steps", 0),
                            heartRateAvg = o.optInt("hr_avg", -1).takeIf { it > 0 },
                            heartRateMax = o.optInt("hr_max", -1).takeIf { it > 0 },
                            reason = runCatching { Reason.valueOf(o.optString("reason")) }
                                .getOrElse { Reason.TURNED_OVER },
                            counted = o.optBoolean("counted", false),
                        )
                    )
                }
            }
        }

        fun Detail.toJson(): JSONObject = JSONObject()
            .put("start", startSeconds)
            .put("duration", durationMinutes)
            .put("steps", steps)
            .put("hr_avg", heartRateAvg ?: -1)
            .put("hr_max", heartRateMax ?: -1)
            .put("reason", reason.name)
            .put("counted", counted)

    enum class Source {
        /** Awakenings were decoded from the stage packets and judged by [Reason]. */
        SEGMENT_RULE,

        /** The stage list could not be decoded consistently: the band's own wake count is used. */
        BAND_WAKE_COUNT_NO_STAGES,
    }

    data class Evaluation(val count: Int, val source: Source, val decisions: List<Decision>)

    /**
     * Decodes the awakenings of one night from its stage payloads, or returns null when the data
     * is not self-consistent (so the caller falls back to the band's wake count).
     */
    fun decode(
        bedTimeSeconds: Int,
        wakeupTimeSeconds: Int,
        wakeCount: Int,
        stagePayloads: List<ByteArray>,
    ): List<Awakening>? {
        fun totalMinutes(payload: ByteArray): Int =
            (1 until payload.size step 2).sumOf { payload[it].toInt() and 0xFF }

        val payload = stagePayloads
            .filter { it.size >= 2 && it.size % 2 == 0 }
            .maxByOrNull { totalMinutes(it) } ?: return null

        if (wakeupTimeSeconds <= bedTimeSeconds) return null
        val expectedMinutes = (wakeupTimeSeconds.toLong() - bedTimeSeconds.toLong()) / 60L
        if (kotlin.math.abs(totalMinutes(payload) - expectedMinutes) > 1L) return null

        val awakenings = mutableListOf<Awakening>()
        var offsetMinutes = 0
        for (i in payload.indices step 2) {
            val stage = payload[i].toInt() and 0xFF
            val minutes = payload[i + 1].toInt() and 0xFF
            if ((stage and 0xF0) == 0 && minutes > 0) {
                awakenings += Awakening(bedTimeSeconds + offsetMinutes * 60, minutes)
            }
            offsetMinutes += minutes
        }
        return if (awakenings.size == wakeCount) awakenings else null
    }

    /**
     * Judges every awakening by the steps recorded while it lasted or within [WINDOW_SECONDS]
     * after it ended; the heart rate during it is collected for diagnostics only. Duration does
     * not affect the verdict.
     */
    fun evaluateSegments(awakenings: List<Awakening>, samples: Collection<ActivitySample>): List<Decision> =
        awakenings.map { awakening ->
            val end = awakening.startSeconds + awakening.durationMinutes * 60
            val steps = samples
                .filter { it.timestampSeconds in awakening.startSeconds..(end + WINDOW_SECONDS) }
                .sumOf { it.steps ?: 0 }
            val heartRates = samples
                .filter { it.timestampSeconds in awakening.startSeconds..end }
                .mapNotNull { it.heartRate?.takeIf { bpm -> bpm > 0 } }
            val reason = if (steps >= MIN_STEPS) Reason.STEPS else Reason.TURNED_OVER
            Decision(
                awakening,
                steps,
                if (heartRates.isEmpty()) null else heartRates.average().toInt(),
                heartRates.maxOrNull(),
                reason,
            )
        }

    fun evaluate(sleep: SleepDetailsParser.SleepSummary, samples: Collection<ActivitySample>): Evaluation {
        val awakenings = sleep.awakenings
            ?: return Evaluation(sleep.wakeCount, Source.BAND_WAKE_COUNT_NO_STAGES, emptyList())
        val decisions = evaluateSegments(awakenings, samples)
        return Evaluation(decisions.count { it.counted }, Source.SEGMENT_RULE, decisions)
    }

    /** Human-readable lines (Russian, for the sync log window) explaining how the count was reached. */
    fun describe(
        sleep: SleepDetailsParser.SleepSummary,
        evaluation: Evaluation,
        timeZone: TimeZone = TimeZone.getDefault(),
    ): List<String> {
        if (evaluation.source == Source.BAND_WAKE_COUNT_NO_STAGES) {
            return listOf("🛏 Пробуждения: фазы сна не разобраны, берём число браслета = ${sleep.wakeCount}")
        }
        val time = SimpleDateFormat("HH:mm", Locale.US).apply { this.timeZone = timeZone }
        val lines = mutableListOf(
            "🛏 Пробуждения: браслет ${sleep.wakeCount}, вставал ${evaluation.count} " +
                "(от $MIN_STEPS шагов за сегмент)"
        )
        evaluation.decisions.forEach { d ->
            val heartRate = if (d.heartRateAvg != null) "${d.heartRateAvg}/${d.heartRateMax}" else "—"
            val verdict = when (d.reason) {
                Reason.LONG_SEGMENT -> "вставал (долго)"
                Reason.STEPS -> "вставал (шаги)"
                Reason.TURNED_OVER -> "перевернулся"
            }
            lines += "   ${time.format(Date(d.awakening.startSeconds * 1000L))} · ${d.awakening.durationMinutes} мин · " +
                "шаги ${d.steps} · пульс $heartRate → $verdict"
        }
        return lines
    }

    /**
     * The number of awakenings to upload for [sleep]. Every explanatory line goes to Logcat and to
     * [report] (the sync log window), so thresholds can be calibrated on real nights.
     */
    fun resolve(
        sleep: SleepDetailsParser.SleepSummary,
        samples: Collection<ActivitySample>,
        report: (String) -> Unit = {},
    ): Int {
        val evaluation = evaluate(sleep, samples)
        describe(sleep, evaluation).forEach { line ->
            VersionedLog.i(TAG, line)
            report(line)
        }
        return evaluation.count
    }
}
