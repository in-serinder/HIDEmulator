package com.serinder.hidemulator;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.view.MotionEvent;
import android.view.View;

/** One key of the full-screen keyboard, custom painted. */
public class KeyView extends View {

    public static class Spec {
        public final String label;
        public final int usage;     // 0 for modifier keys
        public final int modBit;    // non-zero for modifier keys
        public final float weight;
        public final boolean repeat;

        public Spec(String label, int usage, int modBit, float weight, boolean repeat) {
            this.label = label;
            this.usage = usage;
            this.modBit = modBit;
            this.weight = weight;
            this.repeat = repeat;
        }
    }

    public interface Listener {
        void onKeyDown(KeyView v);

        void onKeyUp(KeyView v);
    }

    private final Spec spec;
    private final Listener listener;
    private final Paint bgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint strokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF rect = new RectF();
    private final float radius;
    private boolean held;
    private boolean active;

    public KeyView(Context c, Spec spec, Listener listener) {
        super(c);
        this.spec = spec;
        this.listener = listener;
        this.radius = Ui.dp(c, 7);
        textPaint.setTextAlign(Paint.Align.CENTER);
        textPaint.setTypeface(android.graphics.Typeface.create("sans-serif", android.graphics.Typeface.BOLD));
        float sp;
        int n = spec.label.length();
        if (n <= 1) sp = 18f;
        else if (n == 2) sp = 12.5f;
        else if (n == 3) sp = 10.5f;
        else sp = 9f;
        textPaint.setTextSize(Ui.sp(c, sp));
        setClickable(true);
    }

    public Spec spec() {
        return spec;
    }

    public void setActive(boolean on) {
        if (active != on) {
            active = on;
            invalidate();
        }
    }

    @Override
    protected void onDraw(Canvas canvas) {
        float inset = Ui.dp(getContext(), 2);
        rect.set(inset, inset, getWidth() - inset, getHeight() - inset);
        int fill;
        int stroke;
        int fg;
        if (active) {
            fill = 0x334C8DFF;
            stroke = Ui.ACCENT;
            fg = Ui.TEXT;
        } else if (held) {
            fill = 0xFF2C3E5E;
            stroke = Ui.ACCENT;
            fg = Ui.TEXT;
        } else {
            fill = Ui.PANEL_HI;
            stroke = Ui.BORDER;
            fg = 0xFFD5DCE8;
        }
        bgPaint.setColor(fill);
        strokePaint.setColor(stroke);
        strokePaint.setStyle(Paint.Style.STROKE);
        strokePaint.setStrokeWidth(Math.max(1f, Ui.dp(getContext(), 1)));
        canvas.drawRoundRect(rect, radius, radius, bgPaint);
        canvas.drawRoundRect(rect, radius, radius, strokePaint);
        textPaint.setColor(fg);
        Paint.FontMetrics fm = textPaint.getFontMetrics();
        float baseY = rect.centerY() - (fm.ascent + fm.descent) / 2f;
        canvas.drawText(spec.label, rect.centerX(), baseY, textPaint);
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                held = true;
                invalidate();
                if (getParent() != null) getParent().requestDisallowInterceptTouchEvent(true);
                listener.onKeyDown(this);
                return true;
            case MotionEvent.ACTION_UP:
                held = false;
                invalidate();
                listener.onKeyUp(this);
                performClick();
                return true;
            case MotionEvent.ACTION_CANCEL:
                if (held) {
                    held = false;
                    invalidate();
                    listener.onKeyUp(this);
                }
                return true;
            default:
                return super.onTouchEvent(event);
        }
    }

    @Override
    public boolean performClick() {
        super.performClick();
        return true;
    }
}
