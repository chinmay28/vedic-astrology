package io.github.chinmay28.kundali.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FailoverTest {
    private val a = ServerEntry("http://a.local:8777", "A")
    private val b = ServerEntry("http://b.local:8777", "B")
    private val c = ServerEntry("http://c.local:8777", "C")
    private val list = ServerList(listOf(a, b, c), 0)

    /** A network where [up] answer healthy and the rest refuse; it records who was asked. */
    private class Net(vararg up: ServerEntry) {
        val up = up.map { it.origin!! }.toMutableSet()
        val asked = mutableListOf<String>()
        var reason: Unreachable = Unreachable.Refused

        fun probe(o: Origin): ProbeResult {
            asked += o.host.substringBefore('.')
            return if (o in up) ProbeResult.Healthy("2026.12.1") else ProbeResult.Failed(reason)
        }

        fun set(vararg up: ServerEntry) {
            this.up.clear()
            this.up += up.map { it.origin!! }
            asked.clear()
        }
    }

    private var now = 0L
    private fun Failover.tick(l: ServerList, net: Net): Failover.Verdict {
        assertTrue("a round must be due when asked for", isDue(now))
        return round(l, now, net::probe)
    }

    @Test
    fun aHealthyServerIsKeptAndProbedEveryInterval() {
        val f = Failover()
        val net = Net(a, b, c)
        assertEquals(Failover.Verdict.Healthy, f.tick(list, net))
        assertEquals(listOf("a"), net.asked)
        assertFalse(f.isDue(now + Failover.INTERVAL_MS - 1))
        assertTrue(f.isDue(now + Failover.INTERVAL_MS))
    }

    @Test
    fun oneFailureIsOnlySuspicionAndIsRecheckedSoon() {
        val f = Failover()
        val net = Net(b, c)
        net.reason = Unreachable.TimedOut
        assertEquals(Failover.Verdict.Suspect(Unreachable.TimedOut), f.tick(list, net))
        assertEquals("only the active server is asked", listOf("a"), net.asked)
        assertFalse(f.isDue(now + Failover.RECHECK_MS - 1))
        assertTrue(f.isDue(now + Failover.RECHECK_MS))
    }

    @Test
    fun aFailureBetweenSuccessesDoesNotAccumulate() {
        val f = Failover()
        val net = Net(b, c)
        f.tick(list, net)
        net.set(a, b, c)
        now += Failover.RECHECK_MS
        assertEquals(Failover.Verdict.Healthy, f.tick(list, net))
        net.set(b, c)
        now += Failover.INTERVAL_MS
        assertTrue(f.tick(list, net) is Failover.Verdict.Suspect)
    }

    @Test
    fun twoFailuresInARowSwitchToTheFirstHealthyInListOrder() {
        val f = Failover()
        val net = Net(c, b)
        f.tick(list, net)
        net.asked.clear()
        now += Failover.RECHECK_MS
        assertEquals(Failover.Verdict.Switch(a, b, Unreachable.Refused, recovering = false), f.tick(list, net))
        // a once more, then the others in order, stopping at the first that answers.
        assertEquals(listOf("a", "b"), net.asked)
    }

    @Test
    fun theActiveOneIsSkippedAndTheListIsNotReordered() {
        val f = Failover()
        val fromB = list.use(1)
        val net = Net(a)
        f.tick(fromB, net)
        net.asked.clear()
        now += Failover.RECHECK_MS
        val v = f.tick(fromB, net) as Failover.Verdict.Switch
        assertEquals(b, v.from)
        assertEquals(a, v.to)
        assertEquals(listOf("b", "a"), net.asked)
        assertEquals(listOf(a, b, c), fromB.entries)
    }

    @Test
    fun aFailedPageLoadCountsAsAProbeAndBringsTheNextForward() {
        val f = Failover()
        val net = Net(a, b, c)
        f.tick(list, net)
        assertFalse(f.isDue(now))
        f.pageFailed(list, Unreachable.NameNotFound)
        assertTrue(f.isDue(now))
        net.set(c)
        net.reason = Unreachable.Refused
        // The page failure was the first; this probe is the second.
        assertEquals(Failover.Verdict.Switch(a, c, Unreachable.Refused, recovering = false), f.tick(list, net))
    }

    @Test
    fun aPageFailureFollowedByAHealthyProbeIsForgotten() {
        val f = Failover()
        val net = Net(a, b)
        f.pageFailed(list, Unreachable.TimedOut)
        assertEquals(Failover.Verdict.Healthy, f.tick(list, net))
        net.set(b)
        now += Failover.INTERVAL_MS
        assertTrue(f.tick(list, net) is Failover.Verdict.Suspect)
    }

    @Test
    fun noneReachableIsAnnouncedOnceAndEveryEntryKeepsBeingProbed() {
        val f = Failover()
        val net = Net()
        net.reason = Unreachable.Http(503)
        f.tick(list, net)
        now += Failover.RECHECK_MS
        assertEquals(Failover.Verdict.NoneReachable(a, Unreachable.Http(503), announce = true), f.tick(list, net))
        assertTrue(f.down)
        assertFalse(f.isDue(now + Failover.INTERVAL_MS - 1))
        net.asked.clear()
        now += Failover.INTERVAL_MS
        assertEquals(Failover.Verdict.NoneReachable(a, Unreachable.Http(503), announce = false), f.tick(list, net))
        assertEquals("all of them, the active one included, in order", listOf("a", "b", "c"), net.asked)
        now += Failover.INTERVAL_MS
        assertEquals(false, (f.tick(list, net) as Failover.Verdict.NoneReachable).announce)
    }

    @Test
    fun recoveringToAnotherServerIsAFailover() {
        val f = Failover()
        val net = Net()
        f.tick(list, net)
        now += Failover.RECHECK_MS
        f.tick(list, net)
        net.set(c)
        now += Failover.INTERVAL_MS
        assertEquals(Failover.Verdict.Switch(a, c, Unreachable.Refused, recovering = true), f.tick(list, net))
        assertFalse(f.down)
        // And c is now the one watched.
        net.set(c)
        now += Failover.INTERVAL_MS
        assertEquals(Failover.Verdict.Healthy, f.tick(list.use(2), net))
        assertEquals(listOf("c"), net.asked)
    }

    @Test
    fun recoveringToTheSameServerOnlyReloadsIt() {
        val f = Failover()
        val net = Net()
        f.tick(list, net)
        now += Failover.RECHECK_MS
        f.tick(list, net)
        net.set(a, b)
        now += Failover.INTERVAL_MS
        assertEquals(Failover.Verdict.Recovered(a, announced = true), f.tick(list, net))
        assertFalse(f.down)
    }

    @Test
    fun aServerEarlierInTheListThatComesBackIsNotSwitchedBackTo() {
        val f = Failover()
        val onB = list.use(1)
        val net = Net(a, b, c)
        assertEquals(Failover.Verdict.Healthy, f.tick(onB, net))
        assertEquals("the preferred one is not even asked", listOf("b"), net.asked)
    }

    @Test
    fun failBackIsOneSwitchAway() {
        val f = Failover(failBack = true)
        val onC = list.use(2)
        val net = Net(b, c)
        assertEquals(Failover.Verdict.SwitchBack(c, b), f.tick(onC, net))
        assertEquals(listOf("c", "a", "b"), net.asked)
    }

    @Test
    fun aManualSwitchStartsTheCountAfresh() {
        val f = Failover()
        val net = Net(c)
        f.tick(list, net)
        // The person picks b by hand; a's failure is not held against it.
        now += Failover.RECHECK_MS
        assertEquals(Failover.Verdict.Suspect(Unreachable.Refused), f.tick(list.use(1), net))
    }

    @Test
    fun aSingleServerThatGoesAwayIsNotAnnouncedAndIsReloadedWhenBack() {
        val f = Failover()
        val one = ServerList(listOf(a), 0)
        val net = Net()
        f.tick(one, net)
        now += Failover.RECHECK_MS
        assertEquals("nowhere to fail over to: nothing to announce", Failover.Verdict.NoneReachable(a, Unreachable.Refused, announce = false), f.tick(one, net))
        assertTrue(f.down)
        now += Failover.INTERVAL_MS
        assertEquals(Failover.Verdict.NoneReachable(a, Unreachable.Refused, announce = false), f.tick(one, net))
        net.set(a)
        now += Failover.INTERVAL_MS
        assertEquals(Failover.Verdict.Recovered(a, announced = false), f.tick(one, net))
        assertEquals(null, FailoverEvent.of(Failover.Verdict.NoneReachable(a, Unreachable.Refused, announce = false), 1))
    }

    @Test
    fun anEntryThatDoesNotParseIsNeverSwitchedTo() {
        val f = Failover()
        val bad = ServerEntry("ftp://nope")
        val l = ServerList(listOf(a, bad, c), 0)
        val net = Net(c)
        f.tick(l, net)
        now += Failover.RECHECK_MS
        assertEquals(c, (f.tick(l, net) as Failover.Verdict.Switch).to)
    }

    @Test
    fun anEmptyListIsIdle() {
        assertEquals(Failover.Verdict.Idle, Failover().round(ServerList(), 0, Net()::probe))
    }

    @Test
    fun retryBringsTheNextCheckForward() {
        val f = Failover()
        f.tick(list, Net(a))
        assertFalse(f.isDue(now))
        f.checkNow()
        assertTrue(f.isDue(now))
    }
}
