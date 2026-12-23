package com.grabbit.nativeapp.ui

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathBuilder
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.unit.dp

// The few icons the app needs, drawn here: the icon library is large and not included.
private fun stroked(name: String, block: PathBuilder.() -> Unit): ImageVector =
    ImageVector.Builder(
        name = name,
        defaultWidth = 24.dp,
        defaultHeight = 24.dp,
        viewportWidth = 24f,
        viewportHeight = 24f,
    ).apply {
        path(
            stroke = SolidColor(Color.Black),
            strokeLineWidth = 1.8f,
            strokeLineCap = StrokeCap.Round,
            strokeLineJoin = StrokeJoin.Round,
            pathBuilder = block,
        )
    }.build()

private fun PathBuilder.line(x1: Float, y1: Float, x2: Float, y2: Float) {
    moveTo(x1, y1)
    lineTo(x2, y2)
}

private fun PathBuilder.box(left: Float, top: Float, right: Float, bottom: Float) {
    moveTo(left + 2f, top)
    lineTo(right - 2f, top)
    curveTo(right - 0.9f, top, right, top + 0.9f, right, top + 2f)
    lineTo(right, bottom - 2f)
    curveTo(right, bottom - 0.9f, right - 0.9f, bottom, right - 2f, bottom)
    lineTo(left + 2f, bottom)
    curveTo(left + 0.9f, bottom, left, bottom - 0.9f, left, bottom - 2f)
    lineTo(left, top + 2f)
    curveTo(left, top + 0.9f, left + 0.9f, top, left + 2f, top)
    close()
}

private fun PathBuilder.circle(x: Float, y: Float, r: Float) {
    moveTo(x - r, y)
    arcTo(r, r, 0f, true, true, x + r, y)
    arcTo(r, r, 0f, true, true, x - r, y)
    close()
}

object Icons {
    val Back = stroked("back") {
        line(20f, 12f, 4f, 12f)
        moveTo(11f, 5f); lineTo(4f, 12f); lineTo(11f, 19f)
    }
    val Close = stroked("close") {
        line(6f, 6f, 18f, 18f)
        line(18f, 6f, 6f, 18f)
    }
    val Check = stroked("check") {
        moveTo(5f, 12.5f); lineTo(10f, 17f); lineTo(19f, 7.5f)
    }
    val Pause = stroked("pause") {
        line(9f, 6f, 9f, 18f)
        line(15f, 6f, 15f, 18f)
    }
    val Play = stroked("play") {
        moveTo(8f, 5.5f); lineTo(19f, 12f); lineTo(8f, 18.5f); close()
    }
    val Retry = stroked("retry") {
        moveTo(19f, 12f)
        arcTo(7f, 7f, 0f, true, true, 16.5f, 6.6f)
        moveTo(17f, 3.5f); lineTo(17f, 7f); lineTo(13.5f, 7f)
    }
    val Share = stroked("share") {
        circle(18f, 5.5f, 2.3f)
        circle(6f, 12f, 2.3f)
        circle(18f, 18.5f, 2.3f)
        line(8.1f, 10.9f, 15.9f, 6.6f)
        line(8.1f, 13.1f, 15.9f, 17.4f)
    }
    val Trash = stroked("trash") {
        line(4f, 7f, 20f, 7f)
        moveTo(9f, 7f); lineTo(9f, 4f); lineTo(15f, 4f); lineTo(15f, 7f)
        moveTo(6f, 7f); lineTo(7f, 20f); lineTo(17f, 20f); lineTo(18f, 7f)
    }
    val Paste = stroked("paste") {
        box(5f, 5f, 19f, 21f)
        box(8.5f, 2.5f, 15.5f, 7f)
    }
    val Video = stroked("video") {
        box(3f, 5f, 21f, 19f)
        moveTo(10f, 9f); lineTo(15f, 12f); lineTo(10f, 15f); close()
    }
    val Audio = stroked("audio") {
        circle(8f, 17f, 3f)
        moveTo(11f, 17f); lineTo(11f, 4f); lineTo(19f, 7f)
    }
    val Photo = stroked("photo") {
        box(3f, 4f, 21f, 20f)
        circle(8.5f, 9f, 1.5f)
        moveTo(4f, 17f); lineTo(10f, 12f); lineTo(14f, 15.5f); lineTo(17f, 13f); lineTo(21f, 16f)
    }
    val Torrent = stroked("torrent") {
        moveTo(5f, 4f); lineTo(5f, 12f)
        arcTo(7f, 7f, 0f, false, false, 19f, 12f)
        lineTo(19f, 4f)
        line(5f, 8f, 9f, 8f)
        line(15f, 8f, 19f, 8f)
        moveTo(9f, 4f); lineTo(9f, 12f)
        arcTo(3f, 3f, 0f, false, false, 15f, 12f)
        lineTo(15f, 4f)
    }
    val Seed = stroked("seed") {
        line(12f, 17f, 12f, 4f)
        moveTo(6f, 10f); lineTo(12f, 4f); lineTo(18f, 10f)
        line(5f, 20f, 19f, 20f)
    }
    val Document = stroked("document") {
        moveTo(6f, 3f); lineTo(14f, 3f); lineTo(19f, 8f); lineTo(19f, 21f); lineTo(6f, 21f); close()
        moveTo(14f, 3f); lineTo(14f, 8f); lineTo(19f, 8f)
    }
    val Error = stroked("error") {
        circle(12f, 12f, 9f)
        line(12f, 7.5f, 12f, 13f)
        line(12f, 16.4f, 12f, 16.5f)
    }
    val Download = stroked("download") {
        line(12f, 4f, 12f, 15f)
        moveTo(7f, 10.5f); lineTo(12f, 15.5f); lineTo(17f, 10.5f)
        line(5f, 20f, 19f, 20f)
    }
    val Home = stroked("home") {
        moveTo(4f, 11f); lineTo(12f, 4f); lineTo(20f, 11f); lineTo(20f, 20f); lineTo(14.5f, 20f)
        lineTo(14.5f, 14f); lineTo(9.5f, 14f); lineTo(9.5f, 20f); lineTo(4f, 20f); close()
    }
    val Search = stroked("search") {
        circle(11f, 11f, 6.5f)
        line(16f, 16f, 20.5f, 20.5f)
    }
    val Plus = stroked("plus") {
        line(12f, 5f, 12f, 19f)
        line(5f, 12f, 19f, 12f)
    }
    val Settings = stroked("settings") {
        circle(12f, 12f, 3.2f)
        line(12f, 3f, 12f, 6f); line(12f, 18f, 12f, 21f)
        line(3f, 12f, 6f, 12f); line(18f, 12f, 21f, 12f)
        line(5.6f, 5.6f, 7.7f, 7.7f); line(16.3f, 16.3f, 18.4f, 18.4f)
        line(18.4f, 5.6f, 16.3f, 7.7f); line(7.7f, 16.3f, 5.6f, 18.4f)
    }
    val Forward = stroked("forward") {
        moveTo(9f, 5f); lineTo(16f, 12f); lineTo(9f, 19f)
    }
    val Gif = stroked("gif") {
        box(3f, 5f, 21f, 19f)
        moveTo(10f, 10.2f); lineTo(8f, 9.6f); lineTo(6.6f, 10.8f); lineTo(6.6f, 13.2f); lineTo(8f, 14.4f)
        lineTo(10f, 14.4f); lineTo(10f, 12.4f); lineTo(8.8f, 12.4f)
        line(12.5f, 9.6f, 12.5f, 14.4f)
        moveTo(17.8f, 9.6f); lineTo(15f, 9.6f); lineTo(15f, 14.4f)
        line(15f, 12f, 17.3f, 12f)
    }
    val Open = stroked("open") {
        moveTo(10f, 5f); lineTo(5f, 5f); lineTo(5f, 19f); lineTo(19f, 19f); lineTo(19f, 14f)
        moveTo(14f, 4f); lineTo(20f, 4f); lineTo(20f, 10f)
        line(20f, 4f, 11f, 13f)
    }
}
