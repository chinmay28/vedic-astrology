package io.github.chinmay28.kundali.core

import java.io.IOException
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.net.URI
import java.net.UnknownHostException
import javax.net.ssl.SSLException

/**
 * Why a server was taken to be unreachable, in the plain words the failover
 * notice and the journal show.
 */
sealed class Unreachable(val words: String) {
    object TimedOut : Unreachable("timed out")
    object Refused : Unreachable("connection refused")
    object NameNotFound : Unreachable("name not found")
    object NoRoute : Unreachable("no route to host")
    object Certificate : Unreachable("certificate not trusted")
    object NotKundali : Unreachable("not a Janma Kundali server")
    object BadAddress : Unreachable("not a valid address")
    class Http(val code: Int) : Unreachable("HTTP $code")
    class Other(detail: String?) : Unreachable(detail?.trim()?.takeIf { it.isNotEmpty() } ?: "network error")

    override fun toString(): String = words
    override fun equals(other: Any?): Boolean = other is Unreachable && other.words == words
    override fun hashCode(): Int = words.hashCode()
}

/** What one look at a server's `/api/health` found. */
sealed class ProbeResult {
    data class Healthy(val version: String) : ProbeResult()
    data class Failed(val reason: Unreachable) : ProbeResult()

    val healthy: Boolean get() = this is Healthy
}

/**
 * Asks a server whether it is a Janma Kundali that is up: `GET /api/health`,
 * read by [Health]. Plain java.net and blocking — run it off the main
 * thread. It is the setup screen's check and failover's probe alike.
 *
 * Redirects are not followed: a proxy that sends the request to a login page
 * is not the server answering.
 */
object ServerProbe {
    const val PATH = "/api/health"
    const val CONNECT_TIMEOUT_MS = 5_000
    const val READ_TIMEOUT_MS = 5_000

    /** The most of an answer that is read; a health answer is a few dozen bytes. */
    private const val MAX_BODY = 64 * 1024

    fun check(origin: Origin, connectTimeoutMs: Int = CONNECT_TIMEOUT_MS, readTimeoutMs: Int = READ_TIMEOUT_MS): ProbeResult = try {
        val conn = URI(origin.url(PATH)).toURL().openConnection() as HttpURLConnection
        conn.connectTimeout = connectTimeoutMs
        conn.readTimeout = readTimeoutMs
        conn.instanceFollowRedirects = false
        conn.useCaches = false
        conn.setRequestProperty("Accept", "application/json")
        try {
            val code = conn.responseCode
            if (code != 200) {
                ProbeResult.Failed(Unreachable.Http(code))
            } else {
                val body = conn.inputStream.use { input ->
                    val bytes = input.readNBytesCompat(MAX_BODY)
                    String(bytes, Charsets.UTF_8)
                }
                Health.version(body)?.let { ProbeResult.Healthy(it) } ?: ProbeResult.Failed(Unreachable.NotKundali)
            }
        } finally {
            conn.disconnect()
        }
    } catch (e: Exception) {
        ProbeResult.Failed(reasonOf(e))
    }

    /** The plain words for what went wrong with a connection. */
    fun reasonOf(e: Throwable): Unreachable = when (e) {
        is SocketTimeoutException -> Unreachable.TimedOut
        is UnknownHostException -> Unreachable.NameNotFound
        is NoRouteToHostException -> Unreachable.NoRoute
        is ConnectException ->
            if (e.message.orEmpty().contains("timed out", ignoreCase = true)) Unreachable.TimedOut else Unreachable.Refused
        is SSLException -> Unreachable.Certificate
        is IOException -> Unreachable.Other(e.message)
        else -> Unreachable.Other(e.javaClass.simpleName)
    }

    // InputStream.readNBytes is Java 11 and Android 13; the app runs from Android 10.
    private fun java.io.InputStream.readNBytesCompat(max: Int): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        val buf = ByteArray(8 * 1024)
        while (out.size() < max) {
            val n = read(buf, 0, minOf(buf.size, max - out.size()))
            if (n < 0) break
            out.write(buf, 0, n)
        }
        return out.toByteArray()
    }
}
