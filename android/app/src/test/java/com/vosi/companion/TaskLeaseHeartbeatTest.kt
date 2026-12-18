package com.vosi.companion

import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskLeaseHeartbeatTest {
    @Test fun renewsClaimRepeatedlyWhileExecutionIsActive() {
        val calls = AtomicInteger(0)
        val renewedTwice = CountDownLatch(2)
        val heartbeat = TaskLeaseHeartbeat(10L) {
            calls.incrementAndGet()
            renewedTwice.countDown()
            true
        }
        heartbeat.start()
        assertTrue(renewedTwice.await(2, TimeUnit.SECONDS))
        heartbeat.close()
        assertFalse(heartbeat.leaseLost)
        assertTrue(calls.get() >= 2)
    }

    @Test fun explicitBackendRejectionMarksLeaseLostAndStopsRenewing() {
        val calls = AtomicInteger(0)
        val rejected = CountDownLatch(1)
        val heartbeat = TaskLeaseHeartbeat(10L) {
            calls.incrementAndGet()
            rejected.countDown()
            false
        }
        heartbeat.start()
        assertTrue(rejected.await(2, TimeUnit.SECONDS))
        val countAtRejection = calls.get()
        Thread.sleep(40L)
        heartbeat.close()
        assertTrue(heartbeat.leaseLost)
        assertTrue(calls.get() <= countAtRejection)
    }

    @Test fun transientNetworkFailureRetriesWithoutDeclaringLeaseLost() {
        val calls = AtomicInteger(0)
        val recovered = CountDownLatch(1)
        val heartbeat = TaskLeaseHeartbeat(10L) {
            if (calls.incrementAndGet() == 1) throw IOException("temporary disconnect")
            recovered.countDown()
            true
        }
        heartbeat.start()
        assertTrue(recovered.await(2, TimeUnit.SECONDS))
        heartbeat.close()
        assertFalse(heartbeat.leaseLost)
        assertTrue(calls.get() >= 2)
    }

    @Test fun heartbeatCannotBeStartedTwice() {
        val heartbeat = TaskLeaseHeartbeat(10L) { true }
        heartbeat.start()
        try {
            heartbeat.start()
            org.junit.Assert.fail("A heartbeat must not schedule duplicate renewal loops.")
        } catch (_: IllegalStateException) {
            // Expected: only one scheduler lifecycle is permitted per claim.
        } finally {
            heartbeat.close()
        }
    }

    @Test fun closingHeartbeatPreventsFurtherRenewal() {
        val calls = AtomicInteger(0)
        val heartbeat = TaskLeaseHeartbeat(10L) {
            calls.incrementAndGet()
            true
        }
        heartbeat.start()
        Thread.sleep(35L)
        heartbeat.close()
        val stoppedAt = calls.get()
        Thread.sleep(40L)
        assertTrue(calls.get() <= stoppedAt)
    }
}
