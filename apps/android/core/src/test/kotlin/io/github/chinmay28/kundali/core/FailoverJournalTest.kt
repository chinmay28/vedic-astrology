package io.github.chinmay28.kundali.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FailoverJournalTest {
    private val a = ServerEntry("http://a.local:8777", "A")
    private val b = ServerEntry("http://b.local:8777")

    private fun failover(at: Long) = FailoverEvent(at, FailoverEvent.Kind.FAILOVER, a, b, "timed out")

    @Test
    fun newestFirstAndCappedAtTwenty() {
        var j = FailoverJournal.EMPTY
        for (i in 1..21L) j = j.add(failover(i))
        assertEquals(FailoverJournal.MAX, j.events.size)
        assertEquals(21L, j.events.first().at)
        assertEquals("the first one dropped off", 2L, j.events.last().at)
    }

    @Test
    fun itRoundTripsThroughJson() {
        val j = FailoverJournal.EMPTY
            .add(failover(1_700_000_000_000))
            .add(FailoverEvent(1_700_000_100_000, FailoverEvent.Kind.NONE_REACHABLE, b, null, "connection refused"))
        val back = FailoverJournal.parse(j.toJson())
        assertEquals(j, back)
        assertNull(back.events.first().to)
        assertTrue(j.toJson().contains("\"none-reachable\""))
    }

    @Test
    fun garbageIsAnEmptyJournalNeverAnError() {
        for (text in listOf(null, "", "{", "{}", "42", "\"x\"", "[1, 2]")) {
            assertTrue(text.toString(), FailoverJournal.parse(text).isEmpty())
        }
    }

    @Test
    fun aDamagedEventIsSkippedAndTheRestKept() {
        val good = FailoverJournal.EMPTY.add(failover(5)).toJson().removePrefix("[").removeSuffix("]")
        val text = """[{"at":9,"kind":"exploded","from":{"address":"x"}}, {"kind":"failover"}, $good,
            {"at":7,"kind":"failover","from":{"address":"http://a.local:8777"},"to":null,"reason":"x"}]"""
        val j = FailoverJournal.parse(text)
        assertEquals(listOf(5L), j.events.map { it.at })
    }

    @Test
    fun anOverlongStoredJournalIsCutToTwentyNewestFirst() {
        val events = (1..30).joinToString(",") {
            """{"at":$it,"kind":"failover","from":{"address":"a"},"to":{"address":"b"},"reason":"timed out"}"""
        }
        val j = FailoverJournal.parse("[$events]")
        assertEquals(20, j.events.size)
        assertEquals(30L, j.events.first().at)
    }

    @Test
    fun verdictsBecomeEventsOnlyWhenTheyAreFailovers() {
        val sw = FailoverEvent.of(Failover.Verdict.Switch(a, b, Unreachable.Http(503), recovering = false), 10)!!
        assertEquals(FailoverEvent(10, FailoverEvent.Kind.FAILOVER, a, b, "HTTP 503"), sw)
        val none = FailoverEvent.of(Failover.Verdict.NoneReachable(a, Unreachable.NameNotFound, announce = true), 11)!!
        assertEquals(FailoverEvent(11, FailoverEvent.Kind.NONE_REACHABLE, a, null, "name not found"), none)
        assertNull(FailoverEvent.of(Failover.Verdict.NoneReachable(a, Unreachable.NameNotFound, announce = false), 12))
        assertNull(FailoverEvent.of(Failover.Verdict.Healthy, 13))
        assertNull(FailoverEvent.of(Failover.Verdict.Recovered(a, announced = true), 14))
        assertNull(FailoverEvent.of(Failover.Verdict.SwitchBack(b, a), 15))
    }

    @Test
    fun reasonsAreInPlainWords() {
        assertEquals("timed out", Unreachable.TimedOut.words)
        assertEquals("connection refused", Unreachable.Refused.words)
        assertEquals("name not found", Unreachable.NameNotFound.words)
        assertEquals("HTTP 503", Unreachable.Http(503).words)
        assertEquals("not a Janma Kundali server", Unreachable.NotKundali.words)
        assertEquals("network error", Unreachable.Other("  ").words)
    }
}
