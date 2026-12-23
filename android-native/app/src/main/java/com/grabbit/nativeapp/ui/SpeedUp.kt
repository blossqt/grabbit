package com.grabbit.nativeapp.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.Prepare
import kotlinx.coroutines.launch

/** Until Android has compiled the app: what that means, and doing it now. */
@Composable
internal fun SpeedUp() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(
            if (failed) "That did not work. Android does it by itself while the phone is charging and not in use."
            else "Android has not prepared this app for speed yet. Do it now for smoother scrolling: Android " +
                "asks to update the app, which closes it for a moment. Nothing is downloaded or lost.",
            fontSize = 15.sp,
            lineHeight = 1.4.em,
        )
        SoftButton(if (busy) "Preparing…" else "Speed up now", {
            val ask = Prepare.permission(context)
            if (ask != null) {
                try {
                    context.startActivity(ask)
                } catch (_: RuntimeException) {
                    failed = true
                }
            } else {
                busy = true
                scope.launch {
                    failed = !Prepare.start(context.applicationContext)
                    busy = false
                }
            }
        }, enabled = !busy)
    }
}
