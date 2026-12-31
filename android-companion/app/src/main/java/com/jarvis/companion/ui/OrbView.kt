package com.jarvis.companion.ui

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.View
import android.view.animation.LinearInterpolator
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

/**
 * Custom 60fps concentric segmented J.A.R.V.I.S. reticle HUD Canvas matching the desktop core.
 */
class OrbView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    enum class OrbState { OFFLINE, CONNECTING, STANDBY, THINKING, ALERT }

    private var orbState = OrbState.OFFLINE
    private var phase = 0f

    private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.BUTT
    }
    private val tickPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.SQUARE
        strokeWidth = 2.2f
    }
    private val bandPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.BUTT
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.CENTER
        typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
        letterSpacing = 0.14f
    }
    private val arcBounds = RectF()

    private val animator = ValueAnimator.ofFloat(0f, 360f).apply {
        duration = 8000L
        repeatCount = ValueAnimator.INFINITE
        interpolator = LinearInterpolator()
        addUpdateListener {
            phase = it.animatedValue as Float
            invalidate()
        }
    }

    fun setOrbState(state: OrbState) {
        if (orbState == state) return
        orbState = state
        animator.duration = when (state) {
            OrbState.THINKING -> 1800L
            OrbState.ALERT -> 1200L
            OrbState.CONNECTING -> 2800L
            OrbState.STANDBY -> 8000L
            OrbState.OFFLINE -> 13000L
        }
        invalidate()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (!animator.isStarted) animator.start()
    }

    override fun onDetachedFromWindow() {
        animator.cancel()
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val cx = width / 2f
        val cy = height / 2f
        val radius = min(width, height) * 0.45f
        if (radius <= 0f) return

        val (primaryColor, amberColor) = when (orbState) {
            OrbState.OFFLINE -> Color.parseColor("#334155") to Color.parseColor("#475569")
            OrbState.CONNECTING -> Color.parseColor("#00E5FF") to Color.parseColor("#EAB308")
            OrbState.STANDBY -> Color.parseColor("#00E5FF") to Color.parseColor("#EAB308")
            OrbState.THINKING -> Color.parseColor("#22D3EE") to Color.parseColor("#F59E0B")
            OrbState.ALERT -> Color.parseColor("#FF3B5C") to Color.parseColor("#F59E0B")
        }

        val alphaScale = if (orbState == OrbState.OFFLINE) 0.45f else 1f
        val pulse = 0.96f + 0.04f * sin(Math.toRadians((phase * 2f).toDouble())).toFloat()

        // Subtle cyan/state ambient halo
        glowPaint.shader = RadialGradient(
            cx, cy, radius * 1.08f * pulse,
            intArrayOf(
                Color.TRANSPARENT,
                withAlpha(primaryColor, (48 * alphaScale).toInt()),
                Color.TRANSPARENT
            ),
            floatArrayOf(0.45f, 0.78f, 1f),
            Shader.TileMode.CLAMP
        )
        canvas.drawCircle(cx, cy, radius * 1.08f * pulse, glowPaint)

        // 1. Outer notched cyan bezel
        val outerR = radius * 0.93f
        arcBounds.set(cx - outerR, cy - outerR, cx + outerR, cy + outerR)
        ringPaint.color = withAlpha(primaryColor, (230 * alphaScale).toInt())
        ringPaint.strokeWidth = radius * 0.04f
        for (start in floatArrayOf(0f, 108f, 200f, 290f)) {
            canvas.drawArc(arcBounds, phase + start, 78f, false, ringPaint)
        }

        // 2. Radial calibration ticks (48 marks)
        val tickOuter = radius * 0.87f
        val tickInner = radius * 0.80f
        for (i in 0 until 48) {
            val rad = Math.toRadians((i * 7.5f - phase * 0.4f).toDouble())
            tickPaint.color = withAlpha(primaryColor, ((if (i % 4 == 0) 200 else 105) * alphaScale).toInt())
            canvas.drawLine(
                cx + (tickInner * cos(rad)).toFloat(),
                cy + (tickInner * sin(rad)).toFloat(),
                cx + (tickOuter * cos(rad)).toFloat(),
                cy + (tickOuter * sin(rad)).toFloat(),
                tickPaint
            )
        }

        // 3. Thick translucent cyan data band + bright rim
        val bandR = radius * 0.69f
        arcBounds.set(cx - bandR, cy - bandR, cx + bandR, cy + bandR)
        bandPaint.color = withAlpha(primaryColor, (65 * alphaScale).toInt())
        bandPaint.strokeWidth = radius * 0.14f
        canvas.drawArc(arcBounds, -phase * 0.9f, 135f, false, bandPaint)
        canvas.drawArc(arcBounds, -phase * 0.9f + 175f, 145f, false, bandPaint)

        val rimR = radius * 0.76f
        arcBounds.set(cx - rimR, cy - rimR, cx + rimR, cy + rimR)
        ringPaint.color = withAlpha(primaryColor, (220 * alphaScale).toInt())
        ringPaint.strokeWidth = radius * 0.025f
        canvas.drawArc(arcBounds, -phase * 0.9f, 135f, false, ringPaint)
        canvas.drawArc(arcBounds, -phase * 0.9f + 175f, 145f, false, ringPaint)

        // 4. Amber secondary accent arc
        val amberR = radius * 0.59f
        arcBounds.set(cx - amberR, cy - amberR, cx + amberR, cy + amberR)
        ringPaint.color = withAlpha(amberColor, (225 * alphaScale).toInt())
        ringPaint.strokeWidth = radius * 0.024f
        canvas.drawArc(arcBounds, phase * 1.4f + 125f, 75f, false, ringPaint)

        // 5. Inner glowing core ring (hollow center)
        val innerR = radius * 0.51f
        arcBounds.set(cx - innerR, cy - innerR, cx + innerR, cy + innerR)
        ringPaint.color = withAlpha(primaryColor, (240 * alphaScale).toInt())
        ringPaint.strokeWidth = radius * 0.035f
        canvas.drawArc(arcBounds, -phase * 1.6f, 195f, false, ringPaint)
        canvas.drawArc(arcBounds, -phase * 1.6f + 225f, 105f, false, ringPaint)

        // 6. Centered J.A.R.V.I.S. wordmark
        textPaint.color = withAlpha(Color.parseColor("#E0F7FF"), if (orbState == OrbState.OFFLINE) 130 else 255)
        textPaint.textSize = radius * 0.17f
        val textY = cy - (textPaint.descent() + textPaint.ascent()) / 2f
        canvas.drawText("J.A.R.V.I.S.", cx, textY, textPaint)
    }

    private fun withAlpha(color: Int, alpha: Int): Int {
        return Color.argb(alpha.coerceIn(0, 255), Color.red(color), Color.green(color), Color.blue(color))
    }
}
