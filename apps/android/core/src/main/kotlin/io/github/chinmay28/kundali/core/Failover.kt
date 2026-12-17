package io.github.chinmay28.kundali.core

/**
 * When to give up on the server in front of the person, and which to open
 * instead — the whole of failover's judgement, with no threads and no I/O.
 *
 * The app owns the timer and the network. It asks [isDue] on a tick; when a
 * check is due it calls [round] on a worker thread, handing it the list as it
 * stands and a probe ([ServerProbe.check] in the app, a fake in the tests),
 * and does what the [Verdict] says. A page that fails to load is reported
 * through [pageFailed]. Every call must come from the same thread; the
 * instance keeps no lock.
 *
 * The rules:
 * - the active server is probed every [INTERVAL_MS];
 * - it is declared unreachable after [FAILURES_TO_DECLARE] failures in a row
 *   (a failed page load counts as one, and brings the next probe forward to
 *   now), so one dropped packet does not move the person mid-edit; a first
 *   failure is re-checked after [RECHECK_MS] rather than a whole interval;
 * - then the others are probed in list order, skipping the active one, and
 *   the first healthy one is switched to; the list is not reordered;
 * - when none answers, that is announced once, and every entry (the active
 *   one included) is probed each interval until one answers — which is
 *   switched to, or, if it is the active one, simply reloaded (not a
 *   failover: nothing is journalled);
 * - with a single server there is nowhere to go: nothing is announced, the
 *   app's ordinary can't-reach handling stands, and the server is reloaded
 *   by itself once it answers again;
 * - a server earlier in the list that comes back is not switched back to:
 *   that would reload the page under the person. [FAIL_BACK] is the one line
 *   that changes it.
 */
class Failover(private val failBack: Boolean = FAIL_BACK) {

    sealed class Verdict {
        /** Nothing to look at: the list is empty. */
        object Idle : Verdict()

        /** The active server answered. */
        object Healthy : Verdict()

        /** One failure counted against the active server; not yet given up on. */
        data class Suspect(val reason: Unreachable) : Verdict()

        /**
         * Open [to] instead of [from]: a failover, to be announced and
         * journalled. [recovering] when it ends a spell of none reachable.
         */
        data class Switch(val from: ServerEntry, val to: ServerEntry, val reason: Unreachable, val recovering: Boolean) : Verdict()

        /**
         * No server on the list answers. [announce] only the first time, and
         * never for a list of one, where there was nowhere to fail over to.
         */
        data class NoneReachable(val from: ServerEntry, val reason: Unreachable, val announce: Boolean) : Verdict()

        /**
         * After none reachable, the active server answers again: reload it
         * (when its page is not showing). [announced] when the spell was.
         */
        data class Recovered(val server: ServerEntry, val announced: Boolean) : Verdict()

        /** Only with fail-back on: a preferred server answers again; go back to it. Not a failover. */
        data class SwitchBack(val from: ServerEntry, val to: ServerEntry) : Verdict()
    }

    /** The server the failures are being counted against. */
    private var watching: ServerEntry? = null
    private var failures = 0
    private var lastReason: Unreachable = Unreachable.Other(null)
    private var noneReachable = false
    private var announcedDown = false
    private var nextAt = 0L

    /** Whether nothing on the list answered at the last look. */
    val down: Boolean get() = noneReachable

    /** Whether a [round] is due at [now] (a monotonic clock, in milliseconds). */
    fun isDue(now: Long): Boolean = now >= nextAt

    /** Brings the next check forward to now (the person pressed Retry). */
    fun checkNow() {
        nextAt = 0L
    }

    /**
     * The web view could not load the active server's page — a network
     * failure, not an HTTP error from the app. It counts as one failed probe
     * and the next probe is due at once.
     */
    fun pageFailed(list: ServerList, reason: Unreachable) {
        val active = list.active ?: return
        follow(active)
        if (!noneReachable) {
            failures++
            lastReason = reason
        }
        nextAt = 0L
    }

    /** One check of the servers, as far as the rules above call for. */
    fun round(list: ServerList, now: Long, probe: (Origin) -> ProbeResult): Verdict {
        val active = list.active ?: return Verdict.Idle
        follow(active)
        nextAt = now + INTERVAL_MS
        if (noneReachable) return sweepAll(list, active, probe)

        val failed = failureOf(active, probe)
        if (failed == null) {
            failures = 0
            if (failBack) {
                val back = list.entries.take(list.indexOf(active).coerceAtLeast(0)).firstOrNull { failureOf(it, probe) == null }
                if (back != null) {
                    reset(back)
                    return Verdict.SwitchBack(active, back)
                }
            }
            return Verdict.Healthy
        }
        failures++
        lastReason = failed
        if (failures < FAILURES_TO_DECLARE) {
            nextAt = now + RECHECK_MS
            return Verdict.Suspect(failed)
        }
        // Declared unreachable: the others, in the person's order.
        val to = list.entries.firstOrNull { !it.sameServer(active) && failureOf(it, probe) == null }
        if (to != null) {
            reset(to)
            return Verdict.Switch(active, to, failed, recovering = false)
        }
        noneReachable = true
        announcedDown = list.size > 1
        return Verdict.NoneReachable(active, failed, announce = announcedDown)
    }

    private fun sweepAll(list: ServerList, active: ServerEntry, probe: (Origin) -> ProbeResult): Verdict {
        val to = list.entries.firstOrNull { failureOf(it, probe) == null }
            ?: return Verdict.NoneReachable(active, lastReason, announce = false)
        val reason = lastReason
        val announced = announcedDown
        reset(to)
        return if (to.sameServer(active)) Verdict.Recovered(active, announced) else Verdict.Switch(active, to, reason, recovering = true)
    }

    private fun failureOf(entry: ServerEntry, probe: (Origin) -> ProbeResult): Unreachable? {
        val origin = entry.origin ?: return Unreachable.BadAddress
        return when (val r = probe(origin)) {
            is ProbeResult.Healthy -> null
            is ProbeResult.Failed -> r.reason
        }
    }

    /** Starts counting afresh when the active server is not the one being watched (the person switched). */
    private fun follow(active: ServerEntry) {
        val w = watching
        if (w == null || !w.sameServer(active)) reset(active)
    }

    private fun reset(to: ServerEntry) {
        watching = to
        failures = 0
        noneReachable = false
        announcedDown = false
    }

    companion object {
        const val INTERVAL_MS = 15_000L
        const val RECHECK_MS = 3_000L
        const val FAILURES_TO_DECLARE = 2

        /** Whether a preferred server that comes back is switched back to by itself. */
        const val FAIL_BACK = false
    }
}
