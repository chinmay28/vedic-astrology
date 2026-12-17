package io.github.chinmay28.kundali.core

/**
 * Everything the person chose in the app's settings.
 *
 * The app is a thin client only: Janma Kundali's charts are computed by the
 * Swiss Ephemeris under CPython, with reportlab and cairo drawing the
 * reports, and none of that is worth carrying onto a phone. So the one thing
 * the app needs to know is where the servers are — an ordered list, one of
 * them in use ([ServerList]), which failover moves between ([Failover]).
 */
data class AppConfig(
    /** The servers in "Connect to a server". Empty until set up. */
    val servers: ServerList = ServerList(),

    /**
     * Open a PDF or HTML report in the phone's viewer as soon as it is
     * saved, rather than only saying where it went.
     */
    val openReports: Boolean = true,
) {
    val configured: Boolean get() = !servers.isEmpty()

    /** The origin the web view opens — the active server's — or a reason it has none. */
    fun origin(): Result<Origin> {
        val active = servers.active ?: return Result.failure(IllegalStateException("Enter your server's address first."))
        return Origin.parse(active.address)
    }
}
