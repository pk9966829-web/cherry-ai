package com.vosi.companion

import java.io.Closeable
import java.io.IOException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Renews one claimed Android task step while local execution is in progress.
 * Transient transport failures retry; an explicit backend rejection is fail-closed.
 */
internal class TaskLeaseHeartbeat(
    private val intervalMillis: Long = 60_000L,
    private val renew: () -> Boolean
) : Closeable {
    private val stopped = AtomicBoolean(false)
    private val rejected = AtomicBoolean(false)
    private val scheduler = Executors.newSingleThreadScheduledExecutor { runnable ->
        Thread(runnable, "cherry-android-task-lease").apply { isDaemon = true }
    }

    val leaseLost: Boolean get() = rejected.get()

    init {
        require(intervalMillis >= 1L)
    }

    fun start() {
        scheduler.scheduleWithFixedDelay({
            if (stopped.get() || rejected.get()) return@scheduleWithFixedDelay
            try {
                if (!renew()) {
                    rejected.set(true)
                    scheduler.shutdown()
                }
            } catch (_: IOException) {
                // A timeout/disconnect is ambiguous. Retry at the next interval,
                // but never replay the native action based on this transport error.
            } catch (_: Exception) {
                rejected.set(true)
                scheduler.shutdown()
            }
        }, intervalMillis, intervalMillis, TimeUnit.MILLISECONDS)
    }

    override fun close() {
        if (stopped.compareAndSet(false, true)) scheduler.shutdownNow()
    }
}
