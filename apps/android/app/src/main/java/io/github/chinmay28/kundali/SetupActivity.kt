package io.github.chinmay28.kundali

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.TextView
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.widget.doAfterTextChanged
import com.google.android.material.button.MaterialButton
import com.google.android.material.textfield.TextInputEditText
import com.google.android.material.textfield.TextInputLayout
import io.github.chinmay28.kundali.core.Origin
import io.github.chinmay28.kundali.core.ProbeResult
import io.github.chinmay28.kundali.core.ServerProbe
import kotlin.concurrent.thread

/**
 * Where is a Janma Kundali server? The first screen, when there is no
 * server yet ("add the first server"), and the form behind "Add a server" and
 * "Edit" in the server list ([ServersActivity]).
 *
 * The address is checked against `/api/health` before it is kept, so a typo
 * shows up here rather than as a blank page — but a server that is merely
 * off right now can still be saved ("Continue anyway").
 */
class SetupActivity : AppCompatActivity() {
    private lateinit var store: ConfigStore
    private lateinit var addressLayout: TextInputLayout
    private lateinit var address: TextInputEditText
    private lateinit var name: TextInputEditText
    private lateinit var go: MaterialButton

    /** The entry being edited, or -1 to add one. */
    private var editing = -1

    /** No server at all yet: this is the app's first screen. */
    private var firstRun = false

    /** The origin last checked and found not to answer: a second tap keeps it. */
    private var unconfirmed: Origin? = null
    private var checking = false

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_setup)
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.root)) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            WindowInsetsCompat.CONSUMED
        }

        store = ConfigStore(this)
        val servers = store.load().servers
        firstRun = servers.isEmpty()
        editing = intent.getIntExtra(EXTRA_EDIT, -1).takeIf { it in servers.entries.indices } ?: -1

        addressLayout = findViewById(R.id.address_layout)
        address = findViewById(R.id.address)
        name = findViewById(R.id.name)
        go = findViewById(R.id.go)
        findViewById<TextView>(R.id.version).text = getString(R.string.setup_version, BuildConfig.VERSION_NAME)
        findViewById<View>(R.id.dev_badge).setOnClickListener { DevFlashOverlay.show(this) }

        if (!firstRun) {
            findViewById<TextView>(R.id.heading).apply {
                visibility = View.VISIBLE
                setText(if (editing >= 0) R.string.server_edit_title else R.string.server_add_title)
            }
            findViewById<TextView>(R.id.intro).setText(R.string.server_add_intro)
        }
        if (savedInstanceState == null && editing >= 0) {
            address.setText(servers.entries[editing].address)
            name.setText(servers.entries[editing].name)
        }

        address.doAfterTextChanged {
            addressLayout.error = null
            unconfirmed = null
            go.setText(R.string.setup_continue)
            refresh()
        }
        name.setOnEditorActionListener { _, action, _ ->
            if (action == EditorInfo.IME_ACTION_GO && go.isEnabled) go.performClick()
            action == EditorInfo.IME_ACTION_GO
        }
        go.setOnClickListener { submit() }
        refresh()
    }

    private fun refresh() {
        go.isEnabled = !checking && !address.text.isNullOrBlank()
    }

    private fun submit() {
        val o = Origin.parse(address.text.toString()).getOrElse {
            addressLayout.error = it.message
            return
        }
        if (o == unconfirmed) {
            keep(o)
            return
        }
        checking = true
        refresh()
        go.setText(R.string.setup_checking)
        thread(name = "kundali-health") {
            val answer = ServerProbe.check(o)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                checking = false
                if (answer is ProbeResult.Healthy) {
                    keep(o)
                } else {
                    unconfirmed = o
                    addressLayout.error = getString(R.string.setup_not_kundali, o.toString())
                    go.setText(R.string.setup_continue_anyway)
                    refresh()
                }
            }
        }
    }

    private fun keep(o: Origin) {
        val servers = store.load().servers
        // Stored the way it will be read back: the origin, spelled out.
        val label = name.text?.toString().orEmpty()
        val changed = if (editing >= 0) servers.edit(editing, o.toString(), label) else servers.add(o.toString(), label)
        val next = changed.getOrElse {
            // A duplicate of another entry: say so where the address is.
            addressLayout.error = it.message
            unconfirmed = null
            go.setText(R.string.setup_continue)
            refresh()
            return
        }
        store.saveServers(next)
        if (firstRun) {
            startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP))
        } else {
            setResult(RESULT_OK)
        }
        finish()
    }

    companion object {
        private const val EXTRA_EDIT = "edit"

        /** The form for a new server on the list. */
        fun add(context: Context): Intent = Intent(context, SetupActivity::class.java)

        /** The form for the server at [index]. */
        fun edit(context: Context, index: Int): Intent = Intent(context, SetupActivity::class.java).putExtra(EXTRA_EDIT, index)
    }
}
