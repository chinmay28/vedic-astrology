package io.github.chinmay28.kundali.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerListTest {
    private fun list(vararg addresses: String): ServerList =
        addresses.fold(ServerList()) { l, a -> l.add(a).getOrThrow() }

    private fun ServerList.addresses() = entries.map { it.address }

    @Test
    fun addressesAreNormalisedAsTheSingleAddressWas() {
        val l = list("pi.local", "HTTPS://Charts.Example.com/some/path", "192.168.1.20:9090")
        assertEquals(listOf("http://pi.local:8777", "https://charts.example.com", "http://192.168.1.20:9090"), l.addresses())
    }

    @Test
    fun theFirstAddedIsActiveAndLaterOnesDoNotTakeOver() {
        val l = list("a.local", "b.local")
        assertEquals("http://a.local:8777", l.active!!.address)
        assertEquals(0, l.activeIndex)
    }

    @Test
    fun aDuplicateIsRefusedWithAMessage() {
        val l = list("pi.local").add("http://PI.local:8777", "again")
        assertTrue(l.isFailure)
        assertTrue(l.exceptionOrNull()!!.message!!.contains("already on the list"))
        // Same host on another port is another server.
        assertTrue(list("pi.local").add("pi.local:9000").isSuccess)
    }

    @Test
    fun aBadAddressIsRefusedWithOriginsReason() {
        val r = ServerList().add("ftp://pi.local")
        assertEquals(Origin.parse("ftp://pi.local").exceptionOrNull()!!.message, r.exceptionOrNull()!!.message)
    }

    @Test
    fun namesAreOptionalAndOnlyForShowing() {
        val l = ServerList().add("pi.local", "  Study Pi ").getOrThrow().add("nas.local").getOrThrow()
        assertEquals("Study Pi", l.entries[0].label)
        assertEquals("http://nas.local:8777", l.entries[1].label)
    }

    @Test
    fun editingKeepsThePlaceAndMayNotCollideWithAnother() {
        val l = list("a.local", "b.local", "c.local")
        val edited = l.edit(1, "bee.local", "Bee").getOrThrow()
        assertEquals(listOf("http://a.local:8777", "http://bee.local:8777", "http://c.local:8777"), edited.addresses())
        assertEquals("Bee", edited.entries[1].name)
        assertTrue(l.edit(1, "c.local").isFailure)
        // Re-saving an entry as itself is not a duplicate of itself.
        assertTrue(l.edit(1, "b.local", "renamed").isSuccess)
        assertTrue(l.edit(7, "x.local").isFailure)
    }

    @Test
    fun movingReordersAndKeepsTheSameServerActive() {
        val l = list("a.local", "b.local", "c.local").use(2)
        val up = l.moveUp(2)
        assertEquals(listOf("http://a.local:8777", "http://c.local:8777", "http://b.local:8777"), up.addresses())
        assertEquals("http://c.local:8777", up.active!!.address)
        val down = up.moveDown(0)
        assertEquals(listOf("http://c.local:8777", "http://a.local:8777", "http://b.local:8777"), down.addresses())
        assertEquals("http://c.local:8777", down.active!!.address)
        // Off either end: nothing happens.
        assertEquals(down, down.moveUp(0))
        assertEquals(down, down.moveDown(2))
    }

    @Test
    fun removingKeepsTheActiveServerOrFallsBackToTheFirst() {
        val l = list("a.local", "b.local", "c.local").use(2)
        assertEquals("http://c.local:8777", l.remove(0).getOrThrow().active!!.address)
        assertEquals("http://c.local:8777", l.remove(1).getOrThrow().active!!.address)
        val removedActive = l.remove(2).getOrThrow()
        assertEquals("http://a.local:8777", removedActive.active!!.address)
    }

    @Test
    fun theLastServerCannotBeRemoved() {
        val r = list("a.local").remove(0)
        assertTrue(r.isFailure)
        assertTrue(r.exceptionOrNull()!!.message!!.contains("At least one"))
    }

    @Test
    fun usePicksByIndexOrByServer() {
        val l = list("a.local", "b.local")
        assertEquals(1, l.use(1).activeIndex)
        assertEquals(l, l.use(5))
        assertEquals(1, l.use(ServerEntry("http://b.local:8777", "any name")).activeIndex)
        assertEquals(-1, l.indexOf(ServerEntry("http://z.local:8777")))
    }

    @Test
    fun theOldSingleAddressBecomesTheOnlyEntry() {
        val l = ServerList.migrate("http://pi.local:8777")
        assertEquals(listOf("http://pi.local:8777"), l.addresses())
        assertEquals(0, l.activeIndex)
        assertTrue(ServerList.migrate("").isEmpty())
        assertTrue(ServerList.migrate(null).isEmpty())
        // Typed before normalisation was stored: normalised now.
        assertEquals(listOf("http://pi.local:8777"), ServerList.migrate(" pi.local ").addresses())
        // Unreadable: kept for the person to correct.
        assertEquals(listOf("ftp://pi.local"), ServerList.migrate("ftp://pi.local").addresses())
    }

    @Test
    fun itRoundTripsThroughJson() {
        val l = ServerList().add("a.local", "Alpha").getOrThrow().add("https://b.example.com").getOrThrow().use(1)
        assertEquals(l, ServerList.parse(l.toJson()))
    }

    @Test
    fun aDamagedListReadsAsAbsent() {
        assertNull(ServerList.parse(null))
        assertNull(ServerList.parse(""))
        assertNull(ServerList.parse("not json"))
        assertNull(ServerList.parse("""{"active":0}"""))
        val partial = ServerList.parse("""{"active":9,"servers":[{"address":"http://a.local:8777"},7,{"name":"no address"}]}""")!!
        assertEquals(listOf("http://a.local:8777"), partial.addresses())
        assertEquals(0, partial.activeIndex)
    }
}
