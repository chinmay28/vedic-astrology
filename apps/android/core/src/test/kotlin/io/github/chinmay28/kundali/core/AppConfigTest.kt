package io.github.chinmay28.kundali.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AppConfigTest {
    @Test
    fun nothingIsConfiguredUntilThereIsAServer() {
        assertFalse(AppConfig().configured)
        assertFalse(AppConfig(servers = ServerList.migrate("  ")).configured)
        assertTrue(AppConfig().origin().isFailure)
    }

    @Test
    fun theOriginIsTheActiveServers() {
        val c = AppConfig(servers = ServerList.migrate("pi.local"))
        assertTrue(c.configured)
        assertEquals("http://pi.local:8777", c.origin().getOrThrow().toString())
        val two = c.copy(servers = c.servers.add("https://charts.example.com").getOrThrow().use(1))
        assertEquals("https://charts.example.com", two.origin().getOrThrow().toString())
    }

    @Test
    fun aBadAddressHasAReason() {
        val failure = AppConfig(servers = ServerList.migrate("ftp://pi.local")).origin().exceptionOrNull()
        assertTrue(failure!!.message!!.isNotBlank())
    }

    @Test
    fun reportsOpenByDefault() {
        assertTrue(AppConfig().openReports)
    }
}
