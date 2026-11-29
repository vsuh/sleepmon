package com.example.sleepmonitorsync.band.activity

import com.example.sleepmonitorsync.band.activity.SleepAwakenings.Reason
import com.example.sleepmonitorsync.band.activity.SleepAwakenings.Source
import java.util.TimeZone
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Real data. Night 25->26.11.2026 (v103 capture): bed 01:16, wake 07:53, four awake segments of
 * 4, 4, 4 and 1 minutes, the owner did not get up. Night 26->27.11: the owner got up once at 05:22,
 * inside the 23-minute segment 05:05-05:28. Night 28->29.11: got up once at 09:06, inside the
 * 16-minute segment 08:55-09:11. The band records no steps while it considers the wearer asleep.
 */
class SleepAwakeningsTest {

    private val bed = 1795644960
    private val wake = 1795668780

    private fun hex(s: String) = ByteArray(s.length / 2) { s.substring(it * 2, it * 2 + 2).toInt(16).toByte() }

    private val stage3 = hex("1026202400042016103400041075") // snapshot with 2 awakenings, 273 min
    private val stage4 = hex("10152003100E2017100D0004201610340004101C201F103A0004103A") // 3 awakenings, 335 min
    private val stage5 = hex("102E200F100D00042016102020140004101C2009104C200400042010102A0001103D") // 4, 397 min

    private fun night(awakenings: List<SleepAwakenings.Awakening>?, wakeCount: Int = 4) =
        SleepDetailsParser.SleepSummary(bed, wake, 384, wakeCount, awakenings = awakenings)

    private fun segment(offsetMinutes: Int, minutes: Int) = SleepAwakenings.Awakening(bed + offsetMinutes * 60, minutes)

    private fun sample(offsetMinutes: Int, steps: Int? = null, heartRate: Int? = null, plusSeconds: Int = 0) =
        ActivitySample(bed + offsetMinutes * 60 + plusSeconds, steps, heartRate)

    // Night 28->29: awake segments 4, 5, 4, 1, 11, 16 and 11 minutes; the 16-minute one was the real getting-up.
    private val night2829 = listOf(
        segment(0, 4), segment(68, 5), segment(168, 4), segment(270, 1),
        segment(350, 11), segment(411, 16), segment(472, 11),
    )

    // Night 26->27: 6, 4, 11, 11, 4, 23, 1 and 1 minutes; the 23-minute one was the real getting-up.
    private val night2627 = listOf(
        segment(0, 6), segment(61, 4), segment(121, 11), segment(164, 11),
        segment(243, 4), segment(303, 23), segment(364, 1), segment(426, 1),
    )

    @Test
    fun decodesAwakeningsFromTheLongestStagePacket() {
        val result = SleepAwakenings.decode(bed, wake, 4, listOf(ByteArray(0), stage3, stage4, stage5))
        assertNotNull(result)
        assertEquals(listOf(74, 152, 273, 335), result!!.map { (it.startSeconds - bed) / 60 })
        assertEquals(listOf(4, 4, 4, 1), result.map { it.durationMinutes })
    }

    @Test
    fun inconsistentStageDataIsRejected() {
        assertNull(SleepAwakenings.decode(bed, wake, 3, listOf(stage5))) // wake count differs
        assertNull(SleepAwakenings.decode(bed, wake, 3, listOf(stage4))) // minutes do not add up to the night
        assertNull(SleepAwakenings.decode(bed, wake, 4, emptyList()))
        assertNull(SleepAwakenings.decode(bed, wake, 4, listOf(hex("102E20")))) // odd length
        assertNull(SleepAwakenings.decode(bed, bed, 4, listOf(stage5))) // wake not after bed
    }

    @Test
    fun nightWithoutGettingUpGivesZero() {
        val decoded = SleepAwakenings.decode(bed, wake, 4, listOf(stage3, stage4, stage5))
        val evaluation = SleepAwakenings.evaluate(night(decoded), emptyList())
        assertEquals(0, evaluation.count)
        assertEquals(Source.SEGMENT_RULE, evaluation.source)
        assertTrue(evaluation.decisions.all { it.reason == Reason.TURNED_OVER })
    }

    @Test
    fun onlyTheLongSegmentIsGettingUpOnTheRealNights() {
        val first = SleepAwakenings.evaluate(night(night2627, wakeCount = 8), emptyList())
        assertEquals(1, first.count)
        assertEquals(23, first.decisions.single { it.counted }.awakening.durationMinutes)

        val second = SleepAwakenings.evaluate(night(night2829, wakeCount = 7), emptyList())
        assertEquals(1, second.count)
        assertEquals(16, second.decisions.single { it.counted }.awakening.durationMinutes)
        assertEquals(Reason.LONG_SEGMENT, second.decisions.single { it.counted }.reason)
    }

    @Test
    fun thresholdIsFifteenMinutes() {
        val decisions = SleepAwakenings.evaluateSegments(listOf(segment(0, 14), segment(30, 15)), emptyList())
        assertFalse(decisions[0].counted)
        assertTrue(decisions[1].counted)
        assertEquals(Reason.LONG_SEGMENT, decisions[1].reason)
    }

    @Test
    fun recordedStepsStillCountAShortSegment() {
        val short = segment(100, 5) // ends at +105 min, the step window ends 120 s later
        val counted = SleepAwakenings.evaluateSegments(listOf(short), listOf(sample(102, steps = 6), sample(107, steps = 4)))
        assertEquals(10, counted[0].steps)
        assertEquals(Reason.STEPS, counted[0].reason)

        val tooFew = SleepAwakenings.evaluateSegments(listOf(short), listOf(sample(102, steps = 9)))
        assertEquals(Reason.TURNED_OVER, tooFew[0].reason)

        val tooLate = SleepAwakenings.evaluateSegments(listOf(short), listOf(sample(108, steps = 50)))
        assertEquals(Reason.TURNED_OVER, tooLate[0].reason) // 3 min after the end is outside the window

        val unknown = SleepAwakenings.evaluateSegments(listOf(short), listOf(sample(102, steps = null)))
        assertEquals(0, unknown[0].steps)
    }

    @Test
    fun heartRateIsCollectedPerSegment() {
        val decisions = SleepAwakenings.evaluateSegments(
            listOf(segment(100, 5), segment(200, 5)),
            listOf(
                sample(101, heartRate = 70), sample(103, heartRate = 90), sample(104, heartRate = 0),
                sample(150, heartRate = 120), // between the segments
            ),
        )
        assertEquals(80, decisions[0].heartRateAvg)
        assertEquals(90, decisions[0].heartRateMax)
        assertNull(decisions[1].heartRateAvg)
        assertNull(decisions[1].heartRateMax)
    }

    @Test
    fun undecodableStagesFallBackToTheBandWakeCount() {
        val evaluation = SleepAwakenings.evaluate(night(null, wakeCount = 7), listOf(sample(74, steps = 50)))
        assertEquals(7, evaluation.count)
        assertEquals(Source.BAND_WAKE_COUNT_NO_STAGES, evaluation.source)
    }

    @Test
    fun nightWithoutAwakeningsGivesZero() {
        val evaluation = SleepAwakenings.evaluate(night(emptyList(), wakeCount = 0), emptyList())
        assertEquals(0, evaluation.count)
        assertEquals(Source.SEGMENT_RULE, evaluation.source)
    }

    @Test
    fun describeExplainsEverySegment() {
        val utc = TimeZone.getTimeZone("UTC")
        val sleep = night(listOf(segment(0, 4), segment(100, 16)), wakeCount = 2)
        val lines = SleepAwakenings.describe(sleep, SleepAwakenings.evaluate(sleep, listOf(sample(105, heartRate = 88))), utc)
        assertEquals(3, lines.size)
        assertTrue(lines[0].contains("браслет 2") && lines[0].contains("вставал 1"))
        assertTrue(lines[1].contains("4 мин") && lines[1].contains("перевернулся"))
        assertTrue(lines[2].contains("16 мин") && lines[2].contains("88/88") && lines[2].contains("вставал"))

        val fallback = SleepAwakenings.describe(night(null, wakeCount = 7), SleepAwakenings.evaluate(night(null, wakeCount = 7), emptyList()), utc)
        assertEquals(1, fallback.size)
        assertTrue(fallback[0].contains("7"))
    }
}
