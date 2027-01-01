package com.serinder.hidemulator;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;

/**
 * Relative touchpad with whiteboard trail.
 * Gestures: drag = move, tap = left click, two-finger tap = right click,
 * two-finger drag = scroll wheel, long press + drag = hold left button and drag.
 */
public class TouchpadView extends View {

    public interface Listener {
        void onMove(int dx, int dy);

        void onButtons(int mask);

        void onTap(int buttonMask);

        void onWheel(int dir);

        void onDragStart();

        void onDragEnd();
    }

    private static final int TRAIL_MAX = 48;

    private Listener listener;
    private float sensitivity = 1.0f;
    private float scrollStepPx;
    private float touchSlop;
    private boolean haptics = true;

    private final Paint bgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint strokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint dotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint trailPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ringPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF rect = new RectF();

    private final float[] trailX = new float[TRAIL_MAX];
    private final float[] trailY = new float[TRAIL_MAX];
    private int trailCount = 0;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable longPress = new Runnable() {
        @Override
        public void run() {
            if (tracking && pointers == 1 && !singleMoved && !twoFinger && !dragging) {
                dragging = true;
                longFired = true;
                if (haptics) performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
                if (listener != null) {
                    listener.onDragStart();
                    listener.onButtons(0x01);
                }
                invalidate();
            }
        }
    };

    private boolean tracking;
    private int pointers;
    private boolean singleMoved;
    private boolean twoFinger;
    private boolean dragging;
    private boolean longFired;
    private long downTime;
    private long twoFingerTime;
    private int scrollTicks;
    private float downX, downY;
    private float lastX, lastY;
    private float lastCentroidY;
    private float accumScroll;
    private float remX, remY;

    public TouchpadView(Context c) {
        super(c);
        touchSlop = ViewConfiguration.get(c).getScaledTouchSlop();
        scrollStepPx = Ui.dp(c, 22);
        strokePaint.setStyle(Paint.Style.STROKE);
        dotPaint.setColor(0xFF222B39);
        trailPaint.setColor(Ui.ACCENT);
        ringPaint.setStyle(Paint.Style.STROKE);
        ringPaint.setColor(0x884C8DFF);
        ringPaint.setStrokeWidth(Ui.dp(c, 1.5f));
        textPaint.setColor(Ui.DIM);
        textPaint.setTextAlign(Paint.Align.CENTER);
        textPaint.setTextSize(Ui.sp(c, 10f));
        setClickable(true);
    }

    public void setListener(Listener l) {
        this.listener = l;
    }

    public void setSensitivity(float s) {
        this.sensitivity = Math.max(0.2f, Math.min(3f, s));
    }

    public void setScrollStepDp(float dp) {
        this.scrollStepPx = Ui.dp(getContext(), dp);
    }

    public void setHaptics(boolean on) {
        this.haptics = on;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        Context c = getContext();
        float radius = Ui.dp(c, 16);
        rect.set(0, 0, getWidth(), getHeight());
        bgPaint.setColor(Ui.PANEL);
        strokePaint.setColor(Ui.BORDER);
        strokePaint.setStrokeWidth(Math.max(1f, Ui.dp(c, 1)));
        canvas.drawRoundRect(rect, radius, radius, bgPaint);
        canvas.drawRoundRect(rect, radius, radius, strokePaint);

        // dot grid (whiteboard)
        float gap = Ui.dp(c, 26);
        float r = Math.max(1f, Ui.dp(c, 0.9f));
        for (float y = gap * 0.7f; y < getHeight() - gap * 0.9f; y += gap) {
            for (float x = gap * 0.7f; x < getWidth() - gap * 0.5f; x += gap) {
                canvas.drawCircle(x, y, r, dotPaint);
            }
        }

        // trail
        for (int i = 0; i < trailCount; i++) {
            float k = (i + 1f) / trailCount;
            trailPaint.setAlpha((int) (18 + 110 * k));
            canvas.drawCircle(trailX[i], trailY[i], Ui.dp(c, 1.6f) + Ui.dp(c, 2.2f) * k, trailPaint);
        }
        if (trailCount > 0) {
            float x = trailX[trailCount - 1];
            float y = trailY[trailCount - 1];
            canvas.drawCircle(x, y, Ui.dp(c, 15), ringPaint);
            dotPaint.setColor(Ui.ACCENT_HI);
            canvas.drawCircle(x, y, Ui.dp(c, 2.6f), dotPaint);
            dotPaint.setColor(0xFF222B39);
        }

        // hint
        String l1 = "DRAG  MOVE      TAP  LEFT      TWO-FINGER TAP  RIGHT";
        String l2 = "TWO-FINGER DRAG  SCROLL      HOLD AND DRAG  HOLD LEFT";
        float by = getHeight() - Ui.dp(c, 34);
        canvas.drawText(l1, getWidth() / 2f, by, textPaint);
        canvas.drawText(l2, getWidth() / 2f, by + Ui.dp(c, 15), textPaint);
    }

    private void addTrail(float x, float y) {
        if (trailCount == TRAIL_MAX) {
            System.arraycopy(trailX, 1, trailX, 0, TRAIL_MAX - 1);
            System.arraycopy(trailY, 1, trailY, 0, TRAIL_MAX - 1);
            trailCount = TRAIL_MAX - 1;
        }
        trailX[trailCount] = x;
        trailY[trailCount] = y;
        trailCount++;
    }

    private void clearTrail() {
        trailCount = 0;
    }

    private float centroidY(MotionEvent e) {
        float sum = 0;
        int n = e.getPointerCount();
        for (int i = 0; i < n; i++) sum += e.getY(i);
        return sum / Math.max(1, n);
    }

    private void emitMove(float dxF, float dyF) {
        remX += dxF;
        remY += dyF;
        int ix = (int) remX;
        int iy = (int) remY;
        remX -= ix;
        remY -= iy;
        if ((ix != 0 || iy != 0) && listener != null) {
            listener.onMove(ix, iy);
        }
    }

    private void endDrag() {
        if (!dragging) return;
        dragging = false;
        if (listener != null) {
            listener.onButtons(0);
            listener.onDragEnd();
        }
        invalidate();
    }

    private void reset() {
        tracking = false;
        pointers = 0;
        singleMoved = false;
        twoFinger = false;
        dragging = false;
        longFired = false;
        scrollTicks = 0;
        accumScroll = 0;
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        long now = SystemClock.uptimeMillis();
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                reset();
                tracking = true;
                pointers = 1;
                downTime = now;
                downX = lastX = e.getX();
                downY = lastY = e.getY();
                remX = 0;
                remY = 0;
                clearTrail();
                addTrail(downX, downY);
                handler.postDelayed(longPress, 420);
                invalidate();
                return true;

            case MotionEvent.ACTION_POINTER_DOWN:
                pointers++;
                if (!twoFinger) {
                    twoFinger = true;
                    twoFingerTime = now;
                    scrollTicks = 0;
                    accumScroll = 0;
                }
                if (dragging) endDrag();
                handler.removeCallbacks(longPress);
                lastCentroidY = centroidY(e);
                invalidate();
                return true;

            case MotionEvent.ACTION_MOVE:
                if (!tracking) return false;
                if (dragging) {
                    float x = e.getX();
                    float y = e.getY();
                    emitMove((x - lastX) * sensitivity, (y - lastY) * sensitivity);
                    lastX = x;
                    lastY = y;
                    addTrail(x, y);
                } else if (twoFinger) {
                    float cy = centroidY(e);
                    accumScroll += cy - lastCentroidY;
                    lastCentroidY = cy;
                    while (accumScroll >= scrollStepPx) {
                        accumScroll -= scrollStepPx;
                        scrollTicks++;
                        if (listener != null) listener.onWheel(-1);
                    }
                    while (accumScroll <= -scrollStepPx) {
                        accumScroll += scrollStepPx;
                        scrollTicks++;
                        if (listener != null) listener.onWheel(1);
                    }
                    addTrail(e.getX(0), e.getY(0));
                } else {
                    float x = e.getX();
                    float y = e.getY();
                    if (!singleMoved && Math.hypot(x - downX, y - downY) > touchSlop) {
                        singleMoved = true;
                        handler.removeCallbacks(longPress);
                    }
                    if (singleMoved) {
                        emitMove((x - lastX) * sensitivity, (y - lastY) * sensitivity);
                    }
                    lastX = x;
                    lastY = y;
                    addTrail(x, y);
                }
                invalidate();
                return true;

            case MotionEvent.ACTION_POINTER_UP:
                pointers = Math.max(0, pointers - 1);
                if (pointers == 1) {
                    int remain = (e.getActionIndex() == 0) ? 1 : 0;
                    if (remain < e.getPointerCount()) {
                        lastX = e.getX(remain);
                        lastY = e.getY(remain);
                    }
                }
                invalidate();
                return true;

            case MotionEvent.ACTION_UP:
                handler.removeCallbacks(longPress);
                if (dragging) {
                    endDrag();
                } else if (twoFinger) {
                    if (scrollTicks == 0 && (now - twoFingerTime) < 380 && listener != null) {
                        listener.onTap(0x02);
                    }
                } else if (!singleMoved && !longFired && (now - downTime) < 380) {
                    if (listener != null) listener.onTap(0x01);
                }
                reset();
                invalidate();
                performClick();
                return true;

            case MotionEvent.ACTION_CANCEL:
                handler.removeCallbacks(longPress);
                endDrag();
                reset();
                invalidate();
                return true;
            default:
                return super.onTouchEvent(e);
        }
    }

    @Override
    public boolean performClick() {
        super.performClick();
        return true;
    }
}
