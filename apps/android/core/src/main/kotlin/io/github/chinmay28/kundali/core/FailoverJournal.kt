package io.github.chinmay28.kundali.core

import org.json.JSONArray
import org.json.JSONObject

/** One automatic switch, or the start of a spell with no server reachable. */
data class FailoverEvent(
    /** Wall-clock time, milliseconds since the epoch; shown in the phone's locale and zone. */
    val at: Long,
    val kind: Kind,
    val from: ServerEntry,
    /** The server switched to; null for [Kind.NONE_REACHABLE]. */
    val to: ServerEntry?,
    /** Why [from] was given up on, in plain words ([Unreachable.words]). */
    val reason: String,
) {
    enum class Kind(val wire: String) {
        FAILOVER("failover"),
        NONE_REACHABLE("none-reachable"),
        ;

        companion object {
            fun of(wire: String): Kind? = entries.firstOrNull { it.wire == wire }
        }
    }

    companion object {
        /** The event a [Failover.Verdict] stands for, or null for one that is not journalled. */
        fun of(verdict: Failover.Verdict, at: Long): FailoverEvent? = when (verdict) {
            is Failover.Verdict.Switch -> FailoverEvent(at, Kind.FAILOVER, verdict.from, verdict.to, verdict.reason.words)
            is Failover.Verdict.NoneReachable ->
                if (verdict.announce) FailoverEvent(at, Kind.NONE_REACHABLE, verdict.from, null, verdict.reason.words) else null
            else -> null
        }
    }
}

/**
 * The last [MAX] failover events, newest first, as the "Failover history"
 * screen shows them. Kept as JSON in the app's preferences; a damaged copy
 * reads as an empty journal (or loses only the damaged events), never as an
 * error. Switches the person makes are not failovers and are not recorded.
 */
class FailoverJournal private constructor(val events: List<FailoverEvent>) {

    /** [event] at the top; the oldest drops off past [MAX]. */
    fun add(event: FailoverEvent): FailoverJournal = FailoverJournal((listOf(event) + events).take(MAX))

    fun isEmpty(): Boolean = events.isEmpty()

    fun toJson(): String = JSONArray().also { a ->
        events.forEach { e ->
            a.put(
                JSONObject()
                    .put("at", e.at)
                    .put("kind", e.kind.wire)
                    .put("from", e.from.toJsonObject())
                    .put("to", e.to?.toJsonObject() ?: JSONObject.NULL)
                    .put("reason", e.reason),
            )
        }
    }.toString()

    override fun equals(other: Any?): Boolean = other is FailoverJournal && other.events == events
    override fun hashCode(): Int = events.hashCode()

    companion object {
        const val MAX = 20

        val EMPTY = FailoverJournal(emptyList())

        /** Reads [toJson]'s output. Never throws: garbage is an empty journal, a bad event is skipped. */
        fun parse(text: String?): FailoverJournal {
            if (text.isNullOrBlank()) return EMPTY
            val array = try {
                JSONArray(text)
            } catch (_: Exception) {
                return EMPTY
            }
            val events = (0 until array.length()).mapNotNull { i -> array.optJSONObject(i)?.let(::eventOf) }
            return FailoverJournal(events.sortedByDescending { it.at }.take(MAX))
        }

        private fun eventOf(json: JSONObject): FailoverEvent? = try {
            val kind = FailoverEvent.Kind.of(json.getString("kind"))
            val from = json.optJSONObject("from")?.let(ServerList::entryOf)
            val to = json.optJSONObject("to")?.let(ServerList::entryOf)
            val at = json.getLong("at")
            when {
                kind == null || from == null -> null
                kind == FailoverEvent.Kind.FAILOVER && to == null -> null
                else -> FailoverEvent(at, kind, from, if (kind == FailoverEvent.Kind.FAILOVER) to else null, json.optString("reason"))
            }
        } catch (_: Exception) {
            null
        }
    }
}
