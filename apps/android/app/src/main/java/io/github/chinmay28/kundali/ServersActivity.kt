package io.github.chinmay28.kundali

import android.Manifest
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.google.android.material.appbar.MaterialToolbar
import io.github.chinmay28.kundali.core.ServerList

/**
 * "Connect to a server": the servers the app can open, in the order failover
 * tries them, and which one is in use. Tap a server to use it now, edit it,
 * move it up or down, or remove it. The list itself is [ServerList]'s; this
 * screen only shows it and saves what it returns.
 */
class ServersActivity : AppCompatActivity() {
    private lateinit var store: ConfigStore
    private lateinit var items: LinearLayout

    private val form = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        render()
        if (result.resultCode == RESULT_OK) maybeAskToNotify()
    }

    private val askToNotify = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_servers)
        ListScreens.setUp(this, findViewById<MaterialToolbar>(R.id.toolbar))
        store = ConfigStore(this)
        items = findViewById(R.id.items)
        findViewById<View>(R.id.add).setOnClickListener { form.launch(SetupActivity.add(this)) }
        findViewById<View>(R.id.history).setOnClickListener { startActivity(Intent(this, FailoverHistoryActivity::class.java)) }
    }

    override fun onResume() {
        super.onResume()
        render()
    }

    override fun onSupportNavigateUp(): Boolean {
        finish()
        return true
    }

    private fun render() {
        val list = store.load().servers
        items.removeAllViews()
        list.entries.forEachIndexed { i, e ->
            val row = layoutInflater.inflate(R.layout.item_server, items, false)
            val inUse = list.active?.sameServer(e) == true
            row.findViewById<TextView>(R.id.title).text = getString(R.string.server_row_title, i + 1, e.label)
            val where = if (e.name.isBlank()) "" else e.address
            val detail = row.findViewById<TextView>(R.id.detail)
            detail.text = when {
                inUse && where.isNotEmpty() -> getString(R.string.server_row_in_use_at, where)
                inUse -> getString(R.string.server_row_in_use)
                else -> where
            }
            detail.visibility = if (inUse || where.isNotEmpty()) View.VISIBLE else View.GONE
            row.setOnClickListener { options(i) }
            items.addView(row)
        }
    }

    private fun options(index: Int) {
        val list = store.load().servers
        val entry = list.entries.getOrNull(index) ?: return
        val inUse = list.active?.sameServer(entry) == true
        val actions = buildList<Pair<Int, () -> Unit>> {
            if (!inUse) add(R.string.server_use to { use(index) })
            add(R.string.server_edit to { form.launch(SetupActivity.edit(this@ServersActivity, index)) })
            if (index > 0) add(R.string.server_move_up to { save(list.moveUp(index)) })
            if (index < list.size - 1) add(R.string.server_move_down to { save(list.moveDown(index)) })
            add(R.string.server_remove to { confirmRemove(index) })
        }
        AlertDialog.Builder(this)
            .setTitle(entry.label)
            .setItems(actions.map { getString(it.first) }.toTypedArray()) { _, which -> actions[which].second() }
            .show()
    }

    /** A switch the person makes: not a failover, and not journalled. Back to the page, on the new server. */
    private fun use(index: Int) {
        save(store.load().servers.use(index))
        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP))
        finish()
    }

    private fun confirmRemove(index: Int) {
        val list = store.load().servers
        val entry = list.entries.getOrNull(index) ?: return
        val removed = list.remove(index).getOrElse {
            message(it.message ?: getString(R.string.server_remove_last))
            return
        }
        AlertDialog.Builder(this)
            .setMessage(getString(R.string.server_remove_confirm, entry.label))
            .setPositiveButton(R.string.server_remove) { _, _ -> save(removed) }
            .setNegativeButton(android.R.string.cancel, null)
            .show()
    }

    private fun save(list: ServerList) {
        store.saveServers(list)
        render()
    }

    /**
     * With a second server, failover becomes possible, and with it a
     * notification worth posting: the moment to ask for the permission, once.
     */
    private fun maybeAskToNotify() {
        if (store.load().servers.size < 2 || store.askedToNotify || !FailoverNotices.needsPermission(this)) return
        store.askedToNotify = true
        AlertDialog.Builder(this)
            .setMessage(R.string.notify_why)
            .setPositiveButton(R.string.notify_allow) { _, _ ->
                if (Build.VERSION.SDK_INT >= 33) askToNotify.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
            .setNegativeButton(R.string.notify_not_now, null)
            .show()
    }

    private fun message(text: String) {
        AlertDialog.Builder(this).setMessage(text).setPositiveButton(android.R.string.ok, null).show()
    }
}

/** The insets and the up arrow for a screen laid out like activity_servers.xml. */
object ListScreens {
    fun setUp(activity: AppCompatActivity, toolbar: MaterialToolbar) {
        activity.setSupportActionBar(toolbar)
        activity.supportActionBar?.setDisplayHomeAsUpEnabled(true)
        val appBar = activity.findViewById<View>(R.id.app_bar)
        val scroll = activity.findViewById<View>(R.id.scroll)
        ViewCompat.setOnApplyWindowInsetsListener(activity.findViewById(R.id.root)) { _, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            appBar.setPadding(bars.left, bars.top, bars.right, 0)
            scroll.setPadding(bars.left, 0, bars.right, bars.bottom)
            WindowInsetsCompat.CONSUMED
        }
    }
}
