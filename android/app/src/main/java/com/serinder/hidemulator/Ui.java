package com.serinder.hidemulator;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Palette and small view factory helpers. */
public final class Ui {
    public static final int BG = 0xFF0E1116;
    public static final int SIDEBAR = 0xFF11151C;
    public static final int PANEL = 0xFF161B24;
    public static final int PANEL_HI = 0xFF1B2230;
    public static final int INPUT = 0xFF0E1219;
    public static final int BORDER = 0xFF232B38;
    public static final int BORDER_HI = 0xFF2E3849;
    public static final int TEXT = 0xFFE7ECF3;
    public static final int MUTED = 0xFF8B95A7;
    public static final int DIM = 0xFF5D6778;
    public static final int ACCENT = 0xFF4C8DFF;
    public static final int ACCENT_HI = 0xFF6AA0FF;
    public static final int OK = 0xFF3DD68C;
    public static final int WARN = 0xFFF0B35B;
    public static final int ERR = 0xFFFF6470;

    private Ui() {
    }

    public static int dp(Context c, float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v,
                c.getResources().getDisplayMetrics()));
    }

    public static int sp(Context c, float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, v,
                c.getResources().getDisplayMetrics()));
    }

    public static GradientDrawable round(int fill, int stroke, float radiusDp, Context c) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.RECTANGLE);
        d.setColor(fill);
        d.setCornerRadius(dp(c, radiusDp));
        if (stroke != 0) {
            d.setStroke(Math.max(1, dp(c, 1)), stroke);
        }
        return d;
    }

    public static GradientDrawable round(int fill, float radiusDp, Context c) {
        return round(fill, 0, radiusDp, c);
    }

    public static RippleDrawable ripple(GradientDrawable bg) {
        return new RippleDrawable(ColorStateList.valueOf(0x33FFFFFF), bg, null);
    }

    public static TextView text(Context c, String s, float sizeSp, int color, boolean bold, boolean mono) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp);
        t.setTextColor(color);
        if (mono) {
            t.setTypeface(Typeface.create("monospace", bold ? Typeface.BOLD : Typeface.NORMAL));
        } else {
            t.setTypeface(Typeface.create("sans-serif", bold ? Typeface.BOLD : Typeface.NORMAL));
        }
        t.setIncludeFontPadding(false);
        return t;
    }

    public static TextView caption(Context c, String s) {
        TextView t = text(c, s, 10f, DIM, true, false);
        t.setLetterSpacing(0.16f);
        return t;
    }

    /** Flat button with a rounded background and ripple. kind: 0 normal, 1 primary, 2 ghost. */
    public static Button button(Context c, String label, int kind, float heightDp) {
        Button b = new Button(c);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        b.setTypeface(Typeface.create("sans-serif", Typeface.BOLD));
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        b.setPadding(dp(c, 12), 0, dp(c, 12), 0);
        b.setGravity(Gravity.CENTER);
        b.setStateListAnimator(null);
        b.setElevation(0);
        b.setHeight(dp(c, heightDp));
        b.setLayoutParams(new LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT,
                dp(c, heightDp)));
        applyButtonKind(c, b, kind);
        return b;
    }

    public static void applyButtonKind(Context c, Button b, int kind) {
        GradientDrawable bg;
        int textColor;
        if (kind == 1) {
            bg = round(ACCENT, ACCENT, 8f, c);
            textColor = 0xFF08111F;
        } else if (kind == 2) {
            bg = round(0x00000000, 0, 8f, c);
            textColor = MUTED;
        } else {
            bg = round(PANEL_HI, BORDER, 8f, c);
            textColor = TEXT;
        }
        boolean enabled = b.isEnabled();
        if (!enabled) {
            if (kind == 1) {
                bg = round(0xFF22314E, 0xFF22314E, 8f, c);
                textColor = 0xFF5F7196;
            } else if (kind == 0) {
                bg = round(PANEL, BORDER, 8f, c);
                textColor = DIM;
            } else {
                textColor = 0xFF3F4859;
            }
        }
        b.setAlpha(enabled ? 1f : 0.55f);
        b.setBackground(ripple(bg));
        b.setTextColor(textColor);
    }

    public static LinearLayout.LayoutParams lp(int w, int h) {
        return new LinearLayout.LayoutParams(w, h);
    }

    public static LinearLayout.LayoutParams lp(int w, int h, float weight) {
        return new LinearLayout.LayoutParams(w, h, weight);
    }

    public static View spacer(Context c, int heightDp) {
        View v = new View(c);
        v.setLayoutParams(lp(LinearLayout.LayoutParams.MATCH_PARENT, dp(c, heightDp)));
        return v;
    }
}
