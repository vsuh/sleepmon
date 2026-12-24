package com.example.sleepmonitorsync

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.time.Instant
import java.util.TimeZone
import androidx.work.WorkInfo

class WorkManagerDiagnosticsFormatTest {

    private val originalZone = TimeZone.getDefault()

    @Before
    fun setUtc() {
        TimeZone.setDefault(TimeZone.getTimeZone("UTC"))
    }

    @After
    fun restoreZone() {
        TimeZone.setDefault(originalZone)
    }

    @Test
    fun `formatTimeShort uses compact date without year`() {
        val timestamp = Instant.parse("2026-12-24T22:01:54Z").toEpochMilli()
        assertEquals("24.12 22:01:54", WorkManagerDiagnostics.formatTimeShort(timestamp))
        assertEquals("—", WorkManagerDiagnostics.formatTimeShort(null))
    }

    @Test
    fun `formatDelayShort shows minutes hours and days`() {
        val now = 1_766_000_000_000L
        assertEquals("59 min", WorkManagerDiagnostics.formatDelayShort(now + 59 * 60_000L, now))
        assertEquals("1h 5m", WorkManagerDiagnostics.formatDelayShort(now + 65 * 60_000L, now))
        assertEquals(
            "2d 3h",
            WorkManagerDiagnostics.formatDelayShort(
                now + 2 * 24 * 60 * 60_000L + 3 * 3_600_000L,
                now,
            ),
        )
        assertEquals("0 min", WorkManagerDiagnostics.formatDelayShort(now - 1_000L, now))
    }

    private fun lastRun(
        outcome: WorkManagerDiagnostics.Outcome?,
        stopReason: Int?,
        startedAt: Long? = 1_000L,
    ) = WorkManagerDiagnostics.LastRun(
        workId = null,
        startedAt = startedAt,
        finishedAt = startedAt?.plus(1_000L),
        outcome = outcome,
        detail = null,
        stopReason = stopReason,
    )

    @Test
    fun `successful run hides result and stop reason`() {
        val run = lastRun(WorkManagerDiagnostics.Outcome.SUCCESS, WorkInfo.STOP_REASON_NOT_STOPPED)
        assertFalse(WorkManagerDiagnostics.shouldShowLastRunResult(run))
        assertFalse(WorkManagerDiagnostics.shouldShowLastRunStopReason(run))
    }

    @Test
    fun `failed run shows result but not stop reason`() {
        val run = lastRun(WorkManagerDiagnostics.Outcome.RETRY, WorkInfo.STOP_REASON_NOT_STOPPED)
        assertTrue(WorkManagerDiagnostics.shouldShowLastRunResult(run))
        assertFalse(WorkManagerDiagnostics.shouldShowLastRunStopReason(run))
    }

    @Test
    fun `stopped run shows result and stop reason`() {
        val run = lastRun(WorkManagerDiagnostics.Outcome.STOPPED, WorkInfo.STOP_REASON_CANCELLED_BY_APP)
        assertTrue(WorkManagerDiagnostics.shouldShowLastRunResult(run))
        assertTrue(WorkManagerDiagnostics.shouldShowLastRunStopReason(run))
    }

    @Test
    fun `exception with unknown stop reason shows both`() {
        val run = lastRun(WorkManagerDiagnostics.Outcome.EXCEPTION, WorkInfo.STOP_REASON_UNKNOWN)
        assertTrue(WorkManagerDiagnostics.shouldShowLastRunResult(run))
        assertTrue(WorkManagerDiagnostics.shouldShowLastRunStopReason(run))
    }

    @Test
    fun `missing or never-started run hides details`() {
        assertFalse(WorkManagerDiagnostics.shouldShowLastRunResult(null))
        assertFalse(WorkManagerDiagnostics.shouldShowLastRunStopReason(null))
        val notStarted = lastRun(WorkManagerDiagnostics.Outcome.FAILURE, WorkInfo.STOP_REASON_UNKNOWN, startedAt = null)
        assertFalse(WorkManagerDiagnostics.shouldShowLastRunResult(notStarted))
        assertFalse(WorkManagerDiagnostics.shouldShowLastRunStopReason(notStarted))
    }
}