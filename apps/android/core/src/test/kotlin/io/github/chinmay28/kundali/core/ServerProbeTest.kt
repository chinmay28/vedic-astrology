package io.github.chinmay28.kundali.core

import com.sun.net.httpserver.HttpServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Test
import java.net.ConnectException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NoRouteToHostException
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import javax.net.ssl.SSLHandshakeException
import kotlin.concurrent.thread

/** The probe against real HTTP servers on this machine's loopback. */
class ServerProbeTest {
    private val loopback = InetAddress.getLoopbackAddress()
    private val cleanup = mutableListOf<() -> Unit>()

    @After
    fun tearDown() = cleanup.forEach { it() }

    private fun serve(status: Int, body: String, contentType: String = "application/json"): Origin {
        val server = HttpServer.create(InetSocketAddress(loopback, 0), 0)
        server.createContext("/") { ex ->
            val bytes = if (ex.requestURI.path == ServerProbe.PATH) body.toByteArray() else "nope".toByteArray()
            ex.responseHeaders.add("Content-Type", contentType)
            ex.sendResponseHeaders(status, bytes.size.toLong())
            ex.responseBody.use { it.write(bytes) }
        }
        server.start()
        cleanup += { server.stop(0) }
        return Origin("http", loopback.hostAddress, server.address.port)
    }

    private fun probe(o: Origin) = ServerProbe.check(o, connectTimeoutMs = 2_000, readTimeoutMs = 500)

    @Test
    fun aKundaliServerIsHealthy() {
        val o = serve(200, """{"ok": true, "version": "2026.12.40", "charts": 3}""")
        assertEquals(ProbeResult.Healthy("2026.12.40"), probe(o))
    }

    @Test
    fun anotherAppOnThePortIsNotAKundaliServer() {
        val o = serve(200, "<html>nginx</html>", "text/html")
        assertEquals(ProbeResult.Failed(Unreachable.NotKundali), probe(o))
        val other = serve(200, """{"status":"ok","version":"v2026.12.1"}""")
        assertEquals(ProbeResult.Failed(Unreachable.NotKundali), probe(other))
    }

    @Test
    fun anHttpErrorIsReportedByItsCode() {
        val o = serve(503, "Service Unavailable", "text/plain")
        assertEquals("HTTP 503", (probe(o) as ProbeResult.Failed).reason.words)
    }

    @Test
    fun aRedirectIsNotFollowed() {
        val server = HttpServer.create(InetSocketAddress(loopback, 0), 0)
        server.createContext("/") { ex ->
            ex.responseHeaders.add("Location", "/login")
            ex.sendResponseHeaders(302, -1)
            ex.close()
        }
        server.start()
        cleanup += { server.stop(0) }
        assertEquals("HTTP 302", (probe(Origin("http", loopback.hostAddress, server.address.port)) as ProbeResult.Failed).reason.words)
    }

    @Test
    fun aClosedPortIsConnectionRefused() {
        val port = ServerSocket(0, 0, loopback).use { it.localPort }
        assertEquals(ProbeResult.Failed(Unreachable.Refused), probe(Origin("http", loopback.hostAddress, port)))
    }

    @Test
    fun aServerThatNeverAnswersTimesOut() {
        val socket = ServerSocket(0, 0, loopback)
        val held = mutableListOf<Socket>()
        val acceptor = thread(isDaemon = true) {
            try {
                while (true) held += socket.accept()
            } catch (_: Exception) {
            }
        }
        cleanup += {
            socket.close()
            held.forEach { it.close() }
            acceptor.join(1_000)
        }
        val started = System.nanoTime()
        assertEquals(ProbeResult.Failed(Unreachable.TimedOut), probe(Origin("http", loopback.hostAddress, socket.localPort)))
        val ms = (System.nanoTime() - started) / 1_000_000
        assert(ms < 1_900) { "the read timeout, not the connect one, ended it ($ms ms)" }
    }

    @Test
    fun connectionFailuresAreNamedInPlainWords() {
        assertEquals(Unreachable.TimedOut, ServerProbe.reasonOf(SocketTimeoutException("connect timed out")))
        assertEquals(Unreachable.NameNotFound, ServerProbe.reasonOf(UnknownHostException("pi.local")))
        assertEquals(Unreachable.Refused, ServerProbe.reasonOf(ConnectException("Connection refused")))
        assertEquals(Unreachable.TimedOut, ServerProbe.reasonOf(ConnectException("Connection timed out")))
        assertEquals(Unreachable.NoRoute, ServerProbe.reasonOf(NoRouteToHostException("No route to host")))
        assertEquals(Unreachable.Certificate, ServerProbe.reasonOf(SSLHandshakeException("PKIX path building failed")))
        assertEquals("Broken pipe", ServerProbe.reasonOf(java.io.IOException("Broken pipe")).words)
    }
}
