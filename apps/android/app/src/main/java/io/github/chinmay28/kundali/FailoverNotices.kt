package io.github.chinmay28.kundali

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import io.github.chinmay28.kundali.core.FailoverEvent
import io.github.chinmay28.kundali.core.ServerEntry

/**
 * How a failover is told: the words for it, and the system notification on
 * the "Server failover" channel. The in-app notice is MainActivity's; this
 * is the part that also reaches the person when they look away.
 *
 * Without the notification permission (Android 13+, asked for when a second
 * server is saved) nothing is posted and nothing fails: the in-app notice
 * still shows, and the journal still records it.
 */
object FailoverNotices {
    const val CHANNEL = "failover"
    private const val NOTIFICATION_ID = 1

    /** "Couldn't reach A — switched to B", or "Couldn't reach A — no server answers". */
    fun text(context: Context, event: FailoverEvent): String = text(context, event.from, event.to)

    fun text(context: Context, from: ServerEntry, to: ServerEntry?): String =
        if (to != null) {
            context.getString(R.string.failover_switched, from.label, to.label)
        } else {
            context.getString(R.string.failover_none, from.label)
        }

    /** Whether a notification would be shown, as far as the app can tell. */
    fun allowed(context: Context): Boolean {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return false
        }
        return NotificationManagerCompat.from(context).areNotificationsEnabled()
    }

    /** Whether the app still has to ask for the permission to notify (Android 13+ only). */
    fun needsPermission(context: Context): Boolean =
        Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED

    fun post(context: Context, text: String) {
        ensureChannel(context)
        if (!allowed(context)) return
        val open = PendingIntent.getActivity(
            context,
            0,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.mipmap.ic_launcher_monochrome)
            .setContentTitle(context.getString(R.string.failover_notification_title))
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .build()
        try {
            NotificationManagerCompat.from(context).notify(NOTIFICATION_ID, n)
        } catch (_: SecurityException) {
            // Revoked between the check and the post: the in-app notice still shows.
        }
    }

    private fun ensureChannel(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        if (nm.getNotificationChannel(CHANNEL) != null) return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, context.getString(R.string.failover_channel), NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = context.getString(R.string.failover_channel_description)
            },
        )
    }
}
