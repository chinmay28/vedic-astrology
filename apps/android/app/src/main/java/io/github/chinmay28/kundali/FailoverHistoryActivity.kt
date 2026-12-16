package io.github.chinmay28.kundali

import android.os.Bundle
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import com.google.android.material.appbar.MaterialToolbar
import io.github.chinmay28.kundali.core.FailoverJournal
import java.text.DateFormat
import java.util.Date

/**
 * "Failover history": the last [FailoverJournal.MAX] automatic switches,
 * newest first, each with when, from where to where, and why. Reached from
 * the server list and from the notice a failover shows.
 */
class FailoverHistoryActivity : AppCompatActivity() {
    private lateinit var store: ConfigStore

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_history)
        ListScreens.setUp(this, findViewById<MaterialToolbar>(R.id.toolbar))
        store = ConfigStore(this)
        findViewById<View>(R.id.clear).setOnClickListener {
            AlertDialog.Builder(this)
                .setMessage(R.string.history_clear_confirm)
                .setPositiveButton(R.string.history_clear) { _, _ ->
                    store.saveJournal(FailoverJournal.EMPTY)
                    render()
                }
                .setNegativeButton(android.R.string.cancel, null)
                .show()
        }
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
        val journal = store.journal()
        val items = findViewById<LinearLayout>(R.id.items)
        items.removeAllViews()
        // The phone's own locale and zone, read each time: either can change while the app is open.
        val format = DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT)
        journal.events.forEach { e ->
            val row = layoutInflater.inflate(R.layout.item_server, items, false)
            row.findViewById<TextView>(R.id.title).text = FailoverNotices.text(this, e)
            row.findViewById<TextView>(R.id.detail).text = getString(R.string.history_detail, format.format(Date(e.at)), e.reason)
            row.foreground = null
            items.addView(row)
        }
        findViewById<View>(R.id.empty).visibility = if (journal.isEmpty()) View.VISIBLE else View.GONE
        findViewById<View>(R.id.clear).isEnabled = !journal.isEmpty()
    }
}
