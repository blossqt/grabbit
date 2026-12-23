package com.grabbit.nativeapp.engine

import android.Manifest
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.Settings

/*
 * Where downloads go. Without file access they are kept in the app's own
 * folder; with it, in the phone's Downloads.
 */

fun hasAllFilesAccess(): Boolean =
    if (Build.VERSION.SDK_INT >= 30) Environment.isExternalStorageManager()
    else Environment.getExternalStorageDirectory().canWrite()

/** The settings screen that grants it, on Android 11 and later; null before,
 * where storagePermission() is asked for instead. */
fun allFilesAccessIntent(context: Context): Intent? {
    if (Build.VERSION.SDK_INT < 30) return null
    val own = Intent(
        Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
        Uri.parse("package:" + context.packageName),
    )
    // A few phones lack the app's own page: the list of apps will do.
    return if (own.resolveActivity(context.packageManager) != null) own
    else Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION)
}

/** The runtime permission to ask for before Android 11; null from then on. */
fun storagePermission(): String? =
    if (Build.VERSION.SDK_INT < 30) Manifest.permission.WRITE_EXTERNAL_STORAGE else null

/** The runtime permission for the progress notification; null before Android 13. */
fun notificationPermission(): String? =
    if (Build.VERSION.SDK_INT >= 33) Manifest.permission.POST_NOTIFICATIONS else null
