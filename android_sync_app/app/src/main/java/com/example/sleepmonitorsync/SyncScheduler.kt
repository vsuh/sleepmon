package com.example.sleepmonitorsync

import android.content.Context
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import java.util.concurrent.TimeUnit

/**
 * Centralizes scheduling of the background sync (WorkManager periodic work).
 * Called on app start and after device boot so sync keeps running even when
 * the app UI is closed/killed.
 *
 * WorkManager has a platform minimum for periodic work (15 minutes).
 * Interval is configurable in Settings (default 15 min).
 *
 * KEEP is intentional: UPDATE would reset the next-run timer every time the
 * application process starts (and on every boot), which can postpone the sync
 * indefinitely on a device that frequently recreates the process.
 */
object SyncScheduler {
    private const val WORK_NAME = "SleepMonitorSync"
    private const val DEFAULT_INTERVAL_MINUTES = 15
    private const val PREF_KEY = "sync_interval_minutes"

    private fun getInterval(context: Context): Long {
        val prefs = context.getSharedPreferences("prefs", Context.MODE_PRIVATE)
        return prefs.getInt(PREF_KEY, DEFAULT_INTERVAL_MINUTES).toLong()
    }

    fun schedule(context: Context) {
        val syncWorkRequest = PeriodicWorkRequestBuilder<SyncWorker>(
            getInterval(context), TimeUnit.MINUTES
        ).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            WORK_NAME,
            ExistingPeriodicWorkPolicy.KEEP,
            syncWorkRequest
        )
    }
}
