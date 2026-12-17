package io.github.chinmay28.kundali

import android.content.Context
import android.content.SharedPreferences
import io.github.chinmay28.kundali.core.AppConfig
import io.github.chinmay28.kundali.core.FailoverJournal
import io.github.chinmay28.kundali.core.ServerList

/**
 * The settings, kept in the shared preferences the settings screen edits
 * directly — one store, so the screen and the rest of the app never disagree.
 *
 * The servers are a JSON list ([ServerList]); a version before it kept one
 * address under [KEY_ADDRESS], which becomes the first and only entry the
 * first time this one reads it. [KEY_ADDRESS] is still written, as the server
 * in use, so going back to an older build finds the server it expects.
 */
class ConfigStore(context: Context) {
    val prefs: SharedPreferences = context.applicationContext.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    fun load(): AppConfig = AppConfig(
        servers = servers(),
        openReports = prefs.getBoolean(KEY_OPEN_REPORTS, true),
    )

    fun save(c: AppConfig) {
        prefs.edit()
            .putString(KEY_SERVERS, c.servers.toJson())
            .putString(KEY_ADDRESS, c.servers.active?.address ?: "")
            .putBoolean(KEY_OPEN_REPORTS, c.openReports)
            .apply()
    }

    /** Saves [servers], leaving every other setting as it is. */
    fun saveServers(servers: ServerList) = save(load().copy(servers = servers))

    private fun servers(): ServerList {
        ServerList.parse(prefs.getString(KEY_SERVERS, null))?.let { return it }
        val migrated = ServerList.migrate(prefs.getString(KEY_ADDRESS, null))
        if (!migrated.isEmpty()) prefs.edit().putString(KEY_SERVERS, migrated.toJson()).apply()
        return migrated
    }

    fun journal(): FailoverJournal = FailoverJournal.parse(prefs.getString(KEY_JOURNAL, null))

    fun saveJournal(j: FailoverJournal) {
        prefs.edit().putString(KEY_JOURNAL, j.toJson()).apply()
    }

    /** Whether the app has already asked to post notifications (it asks once, when a second server is saved). */
    var askedToNotify: Boolean
        get() = prefs.getBoolean(KEY_ASKED_NOTIFY, false)
        set(v) {
            prefs.edit().putBoolean(KEY_ASKED_NOTIFY, v).apply()
        }

    companion object {
        const val FILE = "kundali"
        const val KEY_ADDRESS = "server_address"
        const val KEY_SERVERS = "servers"
        const val KEY_JOURNAL = "failover_journal"
        const val KEY_ASKED_NOTIFY = "asked_to_notify"
        const val KEY_OPEN_REPORTS = "open_reports"
    }
}
