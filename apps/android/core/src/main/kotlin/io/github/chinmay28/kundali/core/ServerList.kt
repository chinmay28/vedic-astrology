package io.github.chinmay28.kundali.core

import org.json.JSONArray
import org.json.JSONObject

/**
 * One Janma Kundali server the app can open: its address, spelled out the
 * way [Origin.parse] normalises it ("http://pi.local:8777"), and a name the
 * person may give it ("Pi in the study"). The name is only for showing.
 */
data class ServerEntry(val address: String, val name: String = "") {
    /** The origin the web view opens for this entry, or null for an address that does not parse. */
    val origin: Origin? get() = Origin.parse(address).getOrNull()

    /** What the app calls it: the name when there is one, else the address. */
    val label: String get() = name.ifBlank { address }

    /** Whether [other] is the same server: the same origin, whatever either is called. */
    fun sameServer(other: ServerEntry): Boolean = (origin ?: address) == (other.origin ?: other.address)
}

/**
 * The servers in "Connect to a server": an ordered list, and which of them is
 * in use now.
 *
 * The order is the person's preference and the order failover tries them in
 * ([Failover]); nothing here reorders it except [moveUp]/[moveDown]. Every
 * change returns a new list, or a failure whose message is fit to show.
 * Moving and removing keep the same server active, so the page in front of
 * the person never changes underneath a list edit.
 */
data class ServerList(val entries: List<ServerEntry> = emptyList(), val activeIndex: Int = 0) {

    /** The server shown now, or null when there are none. */
    val active: ServerEntry? get() = entries.getOrNull(activeIndex) ?: entries.firstOrNull()

    val size: Int get() = entries.size

    fun isEmpty(): Boolean = entries.isEmpty()

    /** Adds a server at the end. The first one added becomes the active one. */
    fun add(address: String, name: String = ""): Result<ServerList> =
        normalise(address, name, except = -1).map { ServerList(entries + it, if (entries.isEmpty()) 0 else activeIndex) }

    /** Changes the address or name of the server at [index]; it keeps its place and stays active if it was. */
    fun edit(index: Int, address: String, name: String = ""): Result<ServerList> {
        if (index !in entries.indices) return Result.failure(IllegalArgumentException("There is no such server."))
        return normalise(address, name, except = index).map { e ->
            copy(entries = entries.toMutableList().also { it[index] = e })
        }
    }

    /**
     * Removes the server at [index]. The last one cannot go: the app is a
     * window onto a server, and with none there is nothing to show.
     */
    fun remove(index: Int): Result<ServerList> {
        if (index !in entries.indices) return Result.failure(IllegalArgumentException("There is no such server."))
        if (entries.size == 1) return Result.failure(IllegalStateException("At least one server is needed. Add another before removing this one."))
        val active = activeIndexOrZero()
        val newActive = when {
            index < active -> active - 1
            index == active -> 0
            else -> active
        }
        return Result.success(ServerList(entries.filterIndexed { i, _ -> i != index }, newActive))
    }

    fun moveUp(index: Int): ServerList = swap(index, index - 1)

    fun moveDown(index: Int): ServerList = swap(index, index + 1)

    /** Makes the server at [index] the one shown. */
    fun use(index: Int): ServerList = if (index in entries.indices) copy(activeIndex = index) else this

    /** Makes [entry] (matched by server, not by name) the one shown; unchanged when it is not on the list. */
    fun use(entry: ServerEntry): ServerList = use(indexOf(entry))

    /** Where [entry] is on the list, matched by server; -1 when it is not. */
    fun indexOf(entry: ServerEntry): Int = entries.indexOfFirst { it.sameServer(entry) }

    fun toJson(): String = JSONObject()
        .put("active", activeIndexOrZero())
        .put("servers", JSONArray().also { a -> entries.forEach { a.put(it.toJsonObject()) } })
        .toString()

    private fun activeIndexOrZero(): Int = if (activeIndex in entries.indices) activeIndex else 0

    private fun swap(i: Int, j: Int): ServerList {
        if (i !in entries.indices || j !in entries.indices) return this
        val list = entries.toMutableList()
        list[i] = entries[j]
        list[j] = entries[i]
        val active = activeIndexOrZero()
        val newActive = when (active) {
            i -> j
            j -> i
            else -> active
        }
        return ServerList(list, newActive)
    }

    private fun normalise(address: String, name: String, except: Int): Result<ServerEntry> {
        val o = Origin.parse(address).getOrElse { return Result.failure(it) }
        val entry = ServerEntry(o.toString(), name.trim())
        val clash = entries.withIndex().firstOrNull { (i, e) -> i != except && e.sameServer(entry) }
        if (clash != null) {
            return Result.failure(IllegalArgumentException("${entry.address} is already on the list as ${clash.value.label}."))
        }
        return Result.success(entry)
    }

    companion object {
        /**
         * The list a version with one server address becomes: that address
         * as the first and only entry, or no entries when none was set.
         * An address that no longer parses is kept as it was, so the
         * person sees it and can correct it, as before.
         */
        fun migrate(oldAddress: String?): ServerList {
            val text = oldAddress?.trim().orEmpty()
            if (text.isEmpty()) return ServerList()
            val address = Origin.parse(text).getOrNull()?.toString() ?: text
            return ServerList(listOf(ServerEntry(address)), 0)
        }

        /** Reads [toJson]'s output; null when [text] is not a list it wrote (absent or damaged). */
        fun parse(text: String?): ServerList? {
            if (text.isNullOrBlank()) return null
            return try {
                val json = JSONObject(text)
                val array = json.getJSONArray("servers")
                val entries = (0 until array.length()).mapNotNull { i ->
                    array.optJSONObject(i)?.let(::entryOf)
                }
                ServerList(entries, json.optInt("active", 0).coerceIn(0, maxOf(entries.size - 1, 0)))
            } catch (_: Exception) {
                null
            }
        }

        internal fun entryOf(json: JSONObject): ServerEntry? {
            val address = json.optString("address").trim()
            return if (address.isEmpty()) null else ServerEntry(address, json.optString("name").trim())
        }
    }
}

internal fun ServerEntry.toJsonObject(): JSONObject = JSONObject().put("address", address).put("name", name)
