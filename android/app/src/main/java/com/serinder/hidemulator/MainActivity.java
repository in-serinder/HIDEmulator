package com.serinder.hidemulator;

import android.content.SharedPreferences;
import android.content.pm.ActivityInfo;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.EdgeToEdge;
import androidx.activity.OnBackPressedCallback;
import androidx.appcompat.app.AlertDialog;
import androidx.appcompat.app.AppCompatActivity;
import androidx.appcompat.widget.SwitchCompat;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/**
 * Full-screen dark remote HID console: on-screen keyboard, touchpad whiteboard,
 * left settings drawer and log overlay.
 */
public class MainActivity extends AppCompatActivity implements NetClient.Listener, KeyView.Listener {

    private static final String[] MODE_TITLES = {"Full", "Keyboard", "Combo", "Custom"};
    private static final String[] MODE_SUBS = {
            "Keyboard + mouse + custom HID", "Standard keyboard only",
            "Keyboard + mouse", "Custom HID only"};

    private NetClient net;
    private SharedPreferences prefs;
    private final Handler ui = new Handler(Looper.getMainLooper());

    // overlays
    private FrameLayout root;
    private LinearLayout content;
    private View scrim;
    private LinearLayout drawer;
    private boolean drawerOpen = false;
    private int drawerWidth;
    private FrameLayout logOverlay;
    private TextView logText;
    private ScrollView logScroll;
    private TextView logTabInput, logTabDebug;
    private int logTab = 0;
    private final ArrayDeque<String> inputLogBuf = new ArrayDeque<>();
    private final ArrayDeque<String> debugLogBuf = new ArrayDeque<>();
    private static final int LOG_MAX = 300;

    // top bar / pages
    private TextView tvTitle, tvSub, tvState;
    private TextView tabKbText, tabMsText;
    private View indKb, indMs;
    private LinearLayout kbContainer;
    private FrameLayout mouseContainer;
    private TouchpadView touchpad;
    private TextView tvKbInfo, chipCtrl, chipShift, chipAlt;

    // drawer
    private TextView dUid, dAddr, dMode, dState, dLease;
    private Button dTake, dForce, dReleaseKeys, dReboot, dFactory, dSsidApply;
    private EditText dManual, dSsid, dPass;
    private LinearLayout dDeviceList, dModeBox;
    private TextView dSensVal, dScrollVal;
    private SwitchCompat swHaptic, swKeep;
    private final List<ModeRow> modeRows = new ArrayList<>();

    // keyboard / mouse state
    private final List<KeyView> modViews = new ArrayList<>();
    private final LinkedHashSet<Integer> pressedUsage = new LinkedHashSet<>();
    private final LinkedHashSet<Integer> hwKeys = new LinkedHashSet<>();
    private int stickyMods = 0;
    private int hwMods = 0;
    private int repeatUsage = -1;
    private int mouseMask = 0;
    private int pointerSens = 100;   // percent
    private int scrollStep = 22;     // dp

    private final Runnable repeatRunnable = new Runnable() {
        @Override
        public void run() {
            if (repeatUsage < 0 || !pressedUsage.contains(repeatUsage)) return;
            pressedUsage.remove(repeatUsage);
            sendKeyState();
            pressedUsage.add(repeatUsage);
            sendKeyState();
            ui.postDelayed(this, 70);
        }
    };

    private final Runnable tickRunnable = new Runnable() {
        @Override
        public void run() {
            updateLease();
            ui.postDelayed(this, 300);
        }
    };

    // ------------------------------------------------------------------ lifecycle
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        prefs = getSharedPreferences("hidemu", MODE_PRIVATE);
        net = new NetClient(this, this);
        buildUi();
        applyStoredSettings();
        loadManualTargets();
        net.start();
        // keyboard page is always operated in landscape for wide, precise keys
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (logOverlay.getVisibility() == View.VISIBLE) {
                    hideLog();
                } else if (drawerOpen) {
                    closeDrawer();
                } else {
                    setEnabled(false);
                    getOnBackPressedDispatcher().onBackPressed();
                }
            }
        });
        ui.postDelayed(tickRunnable, 300);
    }

    @Override
    protected void onDestroy() {
        ui.removeCallbacksAndMessages(null);
        if (net != null) net.stop();
        super.onDestroy();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) hideSystemBars();
    }

    private void hideSystemBars() {
        WindowInsetsControllerCompat c = new WindowInsetsControllerCompat(getWindow(), getWindow().getDecorView());
        c.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        c.hide(WindowInsetsCompat.Type.systemBars());
    }

    private void applyStoredSettings() {
        pointerSens = prefs.getInt("sens", 100);
        scrollStep = prefs.getInt("scroll", 22);
        boolean haptic = prefs.getBoolean("haptic", true);
        boolean keep = prefs.getBoolean("keep", true);
        touchpad.setSensitivity(pointerSens / 100f);
        touchpad.setScrollStepDp(scrollStep);
        touchpad.setHaptics(haptic);
        swHaptic.setChecked(haptic);
        swKeep.setChecked(keep);
        if (dSensVal != null) dSensVal.setText(String.format(Locale.US, "%.2fx", pointerSens / 100f));
        if (dScrollVal != null) dScrollVal.setText(scrollStep + " dp");
    }

    private void loadManualTargets() {
        List<String> list = new ArrayList<>();
        java.util.Set<String> saved = prefs.getStringSet("manual", null);
        if (saved != null) list.addAll(saved);
        net.setManual(list);
    }

    private void saveManualTargets() {
        prefs.edit().putStringSet("manual", new HashSet<>(net.snapshotManual())).apply();
    }

    // ------------------------------------------------------------------ UI build
    private void buildUi() {
        root = new FrameLayout(this);
        root.setBackgroundColor(Ui.BG);
        setContentView(root);

        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        root.addView(content, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));

        buildTopBar();
        buildTabs();
        buildPages();
        buildDrawer();
        buildLogOverlay();

        ui.post(this::updateUi);
    }

    private void buildTopBar() {
        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        top.setPadding(Ui.dp(this, 6), Ui.dp(this, 4), Ui.dp(this, 6), 0);
        top.setLayoutParams(new LinearLayout.LayoutParams(MATCH_PARENT, Ui.dp(this, 50)));

        ImageButton menuBtn = iconButton(R.drawable.ic_menu);
        menuBtn.setOnClickListener(v -> openDrawer());
        top.addView(menuBtn);

        LinearLayout titleCol = new LinearLayout(this);
        titleCol.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams tclp = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        tclp.leftMargin = Ui.dp(this, 4);
        titleCol.setLayoutParams(tclp);
        tvTitle = Ui.text(this, "NO DEVICE", 15f, Ui.TEXT, true, true);
        tvTitle.setLetterSpacing(0.04f);
        tvSub = Ui.text(this, "HDL v1  /  UDP 42010", 10f, Ui.MUTED, false, true);
        LinearLayout.LayoutParams stlp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        stlp.topMargin = Ui.dp(this, 3);
        titleCol.addView(tvTitle);
        titleCol.addView(tvSub, stlp);
        top.addView(titleCol);

        tvState = Ui.text(this, "IDLE", 10f, Ui.MUTED, true, false);
        tvState.setLetterSpacing(0.08f);
        tvState.setPadding(Ui.dp(this, 10), Ui.dp(this, 4), Ui.dp(this, 10), Ui.dp(this, 4));
        top.addView(tvState);

        ImageButton logBtn = iconButton(R.drawable.ic_terminal);
        LinearLayout.LayoutParams lblp = new LinearLayout.LayoutParams(Ui.dp(this, 42), Ui.dp(this, 42));
        lblp.leftMargin = Ui.dp(this, 4);
        logBtn.setLayoutParams(lblp);
        logBtn.setOnClickListener(v -> showLog());
        top.addView(logBtn);

        content.addView(top);
    }

    private ImageButton iconButton(int res) {
        ImageButton b = new ImageButton(this);
        b.setImageResource(res);
        b.setColorFilter(Ui.TEXT);
        b.setScaleType(android.widget.ImageView.ScaleType.CENTER);
        b.setBackground(Ui.ripple(Ui.round(0x00000000, 8f, this)));
        b.setLayoutParams(new LinearLayout.LayoutParams(Ui.dp(this, 42), Ui.dp(this, 42)));
        return b;
    }

    private void buildTabs() {
        LinearLayout tabs = new LinearLayout(this);
        tabs.setOrientation(LinearLayout.HORIZONTAL);
        tabs.setLayoutParams(new LinearLayout.LayoutParams(MATCH_PARENT, Ui.dp(this, 40)));

        tabKbText = Ui.text(this, "KEYBOARD", 11f, Ui.TEXT, true, false);
        indKb = new View(this);
        indKb.setBackgroundColor(Ui.ACCENT);
        tabs.addView(wrapTab(tabKbText, indKb, () -> selectPage(0)));

        tabMsText = Ui.text(this, "MOUSE", 11f, Ui.MUTED, true, false);
        indMs = new View(this);
        indMs.setBackgroundColor(Ui.ACCENT);
        indMs.setVisibility(View.INVISIBLE);
        tabs.addView(wrapTab(tabMsText, indMs, () -> selectPage(1)));

        content.addView(tabs);
    }

    private LinearLayout wrapTab(TextView label, View indicator, Runnable onClick) {
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setLayoutParams(new LinearLayout.LayoutParams(0, MATCH_PARENT, 1f));
        wrap.setBackground(Ui.ripple(Ui.round(0x00000000, 0f, this)));
        wrap.setClickable(true);
        label.setGravity(Gravity.CENTER);
        label.setLetterSpacing(0.16f);
        wrap.addView(label, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f));
        LinearLayout.LayoutParams ilp = new LinearLayout.LayoutParams(Ui.dp(this, 44), Ui.dp(this, 2));
        ilp.gravity = Gravity.CENTER_HORIZONTAL;
        wrap.addView(indicator, ilp);
        wrap.setOnClickListener(v -> onClick.run());
        return wrap;
    }

    private void selectPage(int idx) {
        boolean kb = idx == 0;
        if (kbContainer == null) return;
        boolean changed = (kbContainer.getVisibility() == View.VISIBLE) != kb;
        if (changed) resetInputLocal(true);
        setRequestedOrientation(kb
                ? ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                : ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        kbContainer.setVisibility(kb ? View.VISIBLE : View.GONE);
        mouseContainer.setVisibility(kb ? View.GONE : View.VISIBLE);
        indKb.setVisibility(kb ? View.VISIBLE : View.INVISIBLE);
        indMs.setVisibility(kb ? View.INVISIBLE : View.VISIBLE);
        tabKbText.setTextColor(kb ? Ui.TEXT : Ui.MUTED);
        tabMsText.setTextColor(kb ? Ui.MUTED : Ui.TEXT);
    }

    private void buildPages() {
        FrameLayout pageHost = new FrameLayout(this);
        pageHost.setLayoutParams(new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f));

        kbContainer = new LinearLayout(this);
        kbContainer.setOrientation(LinearLayout.VERTICAL);
        kbContainer.setPadding(0, 0, 0, Ui.dp(this, 2));
        buildKeyboard();
        pageHost.addView(kbContainer, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));

        mouseContainer = new FrameLayout(this);
        mouseContainer.setPadding(Ui.dp(this, 10), Ui.dp(this, 8), Ui.dp(this, 10), Ui.dp(this, 10));
        LinearLayout mcol = new LinearLayout(this);
        mcol.setOrientation(LinearLayout.VERTICAL);
        mouseContainer.addView(mcol, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));

        touchpad = new TouchpadView(this);
        mcol.addView(touchpad, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f));
        touchpad.setListener(new TouchpadView.Listener() {
            @Override
            public void onMove(int dx, int dy) {
                net.mouseMove(dx, dy);
            }

            @Override
            public void onButtons(int mask) {
                mouseMask = mask;
                net.mouseButtons(mask);
            }

            @Override
            public void onTap(int mask) {
                clickMouse(mask);
            }

            @Override
            public void onWheel(int dir) {
                net.mouseWheel(dir);
                logInput("WHEEL " + (dir > 0 ? "+1" : "-1"));
            }

            @Override
            public void onDragStart() {
                logInput("MOUSE LMB DOWN");
            }

            @Override
            public void onDragEnd() {
                logInput("MOUSE LMB UP");
            }
        });

        LinearLayout padRow = new LinearLayout(this);
        padRow.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams prlp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        prlp.topMargin = Ui.dp(this, 8);
        padRow.setLayoutParams(prlp);
        addPadButton(padRow, "LMB", 0x01);
        addPadButton(padRow, "RMB", 0x02);
        addPadButton(padRow, "MMB", 0x04);
        addPadButton(padRow, "WHEEL +", -1);
        addPadButton(padRow, "WHEEL -", -2);
        mcol.addView(padRow);

        mouseContainer.setVisibility(View.GONE);
        pageHost.addView(mouseContainer, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));
        content.addView(pageHost);
    }

    private void addPadButton(LinearLayout row, String label, int code) {
        final Button b = Ui.button(this, label, 0, 44);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, Ui.dp(this, 44), 1f);
        if (row.getChildCount() > 0) lp.leftMargin = Ui.dp(this, 6);
        b.setLayoutParams(lp);
        b.setPadding(Ui.dp(this, 2), 0, Ui.dp(this, 2), 0);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f);
        b.setOnTouchListener((v, ev) -> {
            int action = ev.getActionMasked();
            if (action == MotionEvent.ACTION_DOWN) {
                v.setAlpha(0.55f);
                if (code == -1) {
                    net.mouseWheel(1);
                    logInput("WHEEL +1");
                } else if (code == -2) {
                    net.mouseWheel(-1);
                    logInput("WHEEL -1");
                } else {
                    mouseMask |= code;
                    net.mouseButtons(mouseMask);
                    logInput("MOUSE " + label);
                }
                return true;
            } else if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                v.setAlpha(1f);
                if (code > 0) {
                    mouseMask &= ~code;
                    net.mouseButtons(mouseMask);
                }
                return true;
            }
            return false;
        });
        row.addView(b);
    }

    private void clickMouse(int mask) {
        net.mouseButtons(mouseMask | mask);
        logInput("MOUSE " + (mask == 0x01 ? "LMB" : "RMB"));
        ui.postDelayed(() -> net.mouseButtons(mouseMask), 45);
    }

    // ------------------------------------------------------------------ keyboard build
    private KeyView.Spec k(String label, int usage, float weight) {
        return new KeyView.Spec(label, usage, 0, weight, false);
    }

    private KeyView.Spec kr(String label, int usage, float weight) {
        return new KeyView.Spec(label, usage, 0, weight, true);
    }

    private KeyView.Spec mod(String label, int bit, float weight) {
        return new KeyView.Spec(label, 0, bit, weight, false);
    }

    private void addKbRow(float rowWeight, KeyView.Spec... specs) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setLayoutParams(new LinearLayout.LayoutParams(MATCH_PARENT, 0, rowWeight));
        int m = Ui.dp(this, 2);
        for (KeyView.Spec spec : specs) {
            KeyView kv = new KeyView(this, spec, this);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, MATCH_PARENT, spec.weight);
            lp.setMargins(m, m, m, m);
            row.addView(kv, lp);
            if (spec.modBit != 0) modViews.add(kv);
        }
        kbContainer.addView(row);
    }

    private TextView modChip(String label) {
        TextView t = Ui.text(this, label, 10f, Ui.MUTED, true, false);
        t.setLetterSpacing(0.14f);
        t.setPadding(Ui.dp(this, 12), Ui.dp(this, 6), Ui.dp(this, 12), Ui.dp(this, 6));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        lp.rightMargin = Ui.dp(this, 8);
        t.setLayoutParams(lp);
        return t;
    }

    private void styleModChip(TextView tv, boolean active) {
        tv.setTextColor(active ? Ui.ACCENT_HI : Ui.DIM);
        tv.setBackground(Ui.round(active ? 0x224C8DFF : Ui.PANEL, active ? Ui.ACCENT : Ui.BORDER, 7f, this));
    }

    private void buildKeyboard() {
        // slim status strip: uid / host / mode / state on the left, one-shot modifier chips on the right
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(Ui.dp(this, 14), Ui.dp(this, 2), Ui.dp(this, 12), Ui.dp(this, 2));
        header.setLayoutParams(new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        tvKbInfo = Ui.text(this, "NO DEVICE  /  --  /  IDLE", 10.5f, Ui.MUTED, false, true);
        tvKbInfo.setLetterSpacing(0.04f);
        tvKbInfo.setSingleLine(true);
        tvKbInfo.setEllipsize(android.text.TextUtils.TruncateAt.END);
        header.addView(tvKbInfo, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));

        LinearLayout chips = new LinearLayout(this);
        chips.setOrientation(LinearLayout.HORIZONTAL);
        chips.setGravity(Gravity.CENTER_VERTICAL);
        chipCtrl = modChip("CTRL");
        chipShift = modChip("SHIFT");
        chipAlt = modChip("ALT");
        chips.addView(chipCtrl);
        chips.addView(chipShift);
        chips.addView(chipAlt);
        header.addView(chips);
        styleModChip(chipCtrl, false);
        styleModChip(chipShift, false);
        styleModChip(chipAlt, false);
        kbContainer.addView(header);

        // rows take all remaining height (weight based) -> fits any landscape screen height
        addKbRow(0.72f,
                k("Esc", 0x29, 1.15f),
                k("F1", 0x3A, 1f), k("F2", 0x3B, 1f), k("F3", 0x3C, 1f), k("F4", 0x3D, 1f),
                k("F5", 0x3E, 1f), k("F6", 0x3F, 1f), k("F7", 0x40, 1f), k("F8", 0x41, 1f),
                k("F9", 0x42, 1f), k("F10", 0x43, 1f), k("F11", 0x44, 1f), k("F12", 0x45, 1f));
        addKbRow(1f,
                k("`", 0x35, 1f), k("1", 0x1E, 1f), k("2", 0x1F, 1f), k("3", 0x20, 1f),
                k("4", 0x21, 1f), k("5", 0x22, 1f), k("6", 0x23, 1f), k("7", 0x24, 1f),
                k("8", 0x25, 1f), k("9", 0x26, 1f), k("0", 0x27, 1f), k("-", 0x2D, 1f),
                k("=", 0x2E, 1f), kr("Backspace", 0x2A, 1.7f));
        addKbRow(1f,
                k("Tab", 0x2B, 1.4f),
                k("Q", 0x14, 1f), k("W", 0x1A, 1f), k("E", 0x08, 1f), k("R", 0x15, 1f),
                k("T", 0x17, 1f), k("Y", 0x1C, 1f), k("U", 0x18, 1f), k("I", 0x0C, 1f),
                k("O", 0x12, 1f), k("P", 0x13, 1f), k("[", 0x2F, 1f), k("]", 0x30, 1f),
                k("\\", 0x31, 1.4f));
        addKbRow(1f,
                k("Caps", 0x39, 1.6f),
                k("A", 0x04, 1f), k("S", 0x16, 1f), k("D", 0x07, 1f), k("F", 0x09, 1f),
                k("G", 0x0A, 1f), k("H", 0x0B, 1f), k("J", 0x0D, 1f), k("K", 0x0E, 1f),
                k("L", 0x0F, 1f), k(";", 0x33, 1f), k("'", 0x34, 1f), k("Enter", 0x28, 1.9f));
        addKbRow(1f,
                mod("Shift", HidKeyMap.MOD_LSHIFT, 2.0f),
                k("Z", 0x1D, 1f), k("X", 0x1B, 1f), k("C", 0x06, 1f), k("V", 0x19, 1f),
                k("B", 0x05, 1f), k("N", 0x11, 1f), k("M", 0x10, 1f), k(",", 0x36, 1f),
                k(".", 0x37, 1f), k("/", 0x38, 1f),
                mod("Shift", HidKeyMap.MOD_LSHIFT, 2.0f));
        addKbRow(1f,
                mod("Ctrl", HidKeyMap.MOD_LCTRL, 1.3f),
                mod("Alt", HidKeyMap.MOD_LALT, 1.2f),
                k("Del", 0x4C, 1.2f),
                k("Space", 0x2C, 5.0f),
                k("Left", 0x50, 1.15f), k("Up", 0x52, 1.15f),
                k("Down", 0x51, 1.15f), k("Right", 0x4F, 1.15f));
    }

    // ------------------------------------------------------------------ drawer
    private void buildDrawer() {
        scrim = new View(this);
        scrim.setBackgroundColor(0x99000000);
        scrim.setVisibility(View.GONE);
        scrim.setClickable(true);
        scrim.setOnClickListener(v -> closeDrawer());
        root.addView(scrim, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));

        drawerWidth = Math.min(Ui.dp(this, 322),
                getResources().getDisplayMetrics().widthPixels - Ui.dp(this, 44));
        drawer = new LinearLayout(this);
        drawer.setOrientation(LinearLayout.VERTICAL);
        drawer.setBackgroundColor(Ui.SIDEBAR);
        drawer.setVisibility(View.GONE);
        FrameLayout.LayoutParams dlp = new FrameLayout.LayoutParams(drawerWidth, MATCH_PARENT, Gravity.START);
        root.addView(drawer, dlp);
        ViewCompat.setOnApplyWindowInsetsListener(drawer, (v, insets) -> {
            Insets sb = insets.getInsets(WindowInsetsCompat.Type.systemBars());
            v.setPadding(0, sb.top, 0, sb.bottom);
            return insets;
        });

        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.setVerticalScrollBarEnabled(false);
        drawer.addView(sv, new LinearLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(Ui.dp(this, 18), Ui.dp(this, 14), Ui.dp(this, 18), Ui.dp(this, 26));
        sv.addView(col, new ScrollView.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        // header
        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        TextView brand = Ui.text(this, "HID", 17f, Ui.ACCENT, true, true);
        brand.setLetterSpacing(0.14f);
        TextView brandSub = Ui.text(this, "EMULATOR", 9.5f, Ui.MUTED, true, false);
        brandSub.setLetterSpacing(0.2f);
        LinearLayout.LayoutParams bslp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        bslp.leftMargin = Ui.dp(this, 8);
        head.addView(brand);
        head.addView(brandSub, bslp);
        View hsp = new View(this);
        head.addView(hsp, new LinearLayout.LayoutParams(0, 1, 1f));
        ImageButton close = iconButton(R.drawable.ic_close);
        close.setOnClickListener(v -> closeDrawer());
        head.addView(close);
        col.addView(head, new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        // status card
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(Ui.dp(this, 13), Ui.dp(this, 12), Ui.dp(this, 13), Ui.dp(this, 12));
        card.setBackground(Ui.round(Ui.PANEL, Ui.BORDER, 10f, this));
        card.addView(Ui.caption(this, "TARGET"));
        dUid = Ui.text(this, "------", 18f, Ui.TEXT, true, true);
        dUid.setLetterSpacing(0.04f);
        addToCol(card, dUid, 8);
        dAddr = Ui.text(this, "no device selected", 10.5f, Ui.MUTED, false, true);
        addToCol(card, dAddr, 4);
        LinearLayout stRow = new LinearLayout(this);
        stRow.setOrientation(LinearLayout.HORIZONTAL);
        stRow.setGravity(Gravity.CENTER_VERTICAL);
        dMode = Ui.text(this, "MODE --", 10f, Ui.ACCENT_HI, true, false);
        dMode.setLetterSpacing(0.1f);
        dState = Ui.text(this, "IDLE", 10f, Ui.MUTED, true, false);
        dState.setLetterSpacing(0.1f);
        stRow.addView(dMode);
        stRow.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1f));
        stRow.addView(dState);
        addToCol(card, stRow, 10);
        dLease = Ui.text(this, "LEASE --", 10f, Ui.DIM, false, true);
        addToCol(card, dLease, 6);
        addToCol(col, card, 14);

        // CONTROL
        addToCol(col, Ui.caption(this, "CONTROL"), 18);
        dTake = Ui.button(this, "TAKE CONTROL", 1, 46);
        dTake.setOnClickListener(v -> {
            if (net.isControlled()) {
                resetInputLocal(true);
                net.release();
            } else {
                net.claim(false);
            }
        });
        addToCol(col, dTake, 8);

        LinearLayout controlRow = new LinearLayout(this);
        controlRow.setOrientation(LinearLayout.HORIZONTAL);
        dForce = Ui.button(this, "FORCE", 0, 42);
        dForce.setOnClickListener(v -> net.claim(true));
        dReleaseKeys = Ui.button(this, "RELEASE KEYS", 0, 42);
        dReleaseKeys.setOnClickListener(v -> {
            resetInputLocal(true);
            net.releaseAll();
            logInput("RELEASE ALL");
        });
        LinearLayout.LayoutParams r1 = new LinearLayout.LayoutParams(0, Ui.dp(this, 42), 1f);
        controlRow.addView(dForce, r1);
        LinearLayout.LayoutParams r2 = new LinearLayout.LayoutParams(0, Ui.dp(this, 42), 1f);
        r2.leftMargin = Ui.dp(this, 8);
        controlRow.addView(dReleaseKeys, r2);
        addToCol(col, controlRow, 8);

        LinearLayout adminRow = new LinearLayout(this);
        adminRow.setOrientation(LinearLayout.HORIZONTAL);
        dReboot = Ui.button(this, "REBOOT", 0, 38);
        dReboot.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f);
        dReboot.setOnClickListener(v -> confirm("Reboot device?", "The device will restart and drop the control session.",
                "REBOOT", () -> {
                    resetInputLocal(true);
                    net.reboot();
                }));
        dFactory = Ui.button(this, "FACTORY RESET", 0, 38);
        dFactory.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f);
        dFactory.setTextColor(Ui.ERR);
        dFactory.setOnClickListener(v -> confirm("Factory reset?",
                "Saved WiFi credentials and the work mode will be erased.", "RESET", () -> {
                    resetInputLocal(true);
                    net.factoryReset();
                }));
        LinearLayout.LayoutParams a1 = new LinearLayout.LayoutParams(0, Ui.dp(this, 38), 1f);
        adminRow.addView(dReboot, a1);
        LinearLayout.LayoutParams a2 = new LinearLayout.LayoutParams(0, Ui.dp(this, 38), 1f);
        a2.leftMargin = Ui.dp(this, 8);
        adminRow.addView(dFactory, a2);
        addToCol(col, adminRow, 8);

        // WORK MODE
        addToCol(col, Ui.caption(this, "WORK MODE"), 20);
        dModeBox = new LinearLayout(this);
        dModeBox.setOrientation(LinearLayout.VERTICAL);
        for (int i = 0; i < 4; i++) {
            ModeRow mr = new ModeRow(i, MODE_TITLES[i], MODE_SUBS[i]);
            modeRows.add(mr);
            LinearLayout.LayoutParams mlp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
            if (i > 0) mlp.topMargin = Ui.dp(this, 6);
            dModeBox.addView(mr, mlp);
        }
        addToCol(col, dModeBox, 8);

        // DEVICES
        LinearLayout devHead = new LinearLayout(this);
        devHead.setOrientation(LinearLayout.HORIZONTAL);
        devHead.setGravity(Gravity.CENTER_VERTICAL);
        devHead.addView(Ui.caption(this, "DEVICES"));
        devHead.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1f));
        TextView scanBtn = Ui.text(this, "SCAN", 10.5f, Ui.ACCENT_HI, true, false);
        scanBtn.setLetterSpacing(0.12f);
        scanBtn.setPadding(Ui.dp(this, 10), Ui.dp(this, 4), 0, Ui.dp(this, 4));
        scanBtn.setClickable(true);
        scanBtn.setOnClickListener(v -> {
            net.scanNow();
            logDebug("INFO", "Scan triggered");
        });
        devHead.addView(scanBtn);
        addToCol(col, devHead, 20);

        dDeviceList = new LinearLayout(this);
        dDeviceList.setOrientation(LinearLayout.VERTICAL);
        addToCol(col, dDeviceList, 6);

        LinearLayout manualRow = new LinearLayout(this);
        manualRow.setOrientation(LinearLayout.HORIZONTAL);
        manualRow.setGravity(Gravity.CENTER_VERTICAL);
        dManual = editText("192.168.1.50:42010", true, false);
        dManual.setImeOptions(EditorInfo.IME_ACTION_DONE);
        dManual.setOnEditorActionListener((v, actionId, ev) -> {
            // let the IME commit its composing text before reading the field
            dManual.post(this::addManualFromInput);
            return true;
        });
        manualRow.addView(dManual, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        Button addBtn = Ui.button(this, "ADD", 0, 42);
        LinearLayout.LayoutParams addLp = new LinearLayout.LayoutParams(WRAP_CONTENT, Ui.dp(this, 42));
        addLp.leftMargin = Ui.dp(this, 8);
        addBtn.setLayoutParams(addLp);
        addBtn.setOnClickListener(v -> addManualFromInput());
        manualRow.addView(addBtn);
        addToCol(col, manualRow, 8);

        // SETTINGS
        addToCol(col, Ui.caption(this, "SETTINGS"), 20);
        addToCol(col, settingLabel("POINTER SPEED", true), 10);
        SeekBar sens = seekBar(280, Math.max(0, Math.min(280, pointerSens - 20)));
        sens.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar sb, int progress, boolean fromUser) {
                pointerSens = 20 + progress;
                touchpad.setSensitivity(pointerSens / 100f);
                dSensVal.setText(String.format(Locale.US, "%.2fx", pointerSens / 100f));
                prefs.edit().putInt("sens", pointerSens).apply();
            }

            @Override
            public void onStartTrackingTouch(SeekBar sb) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar sb) {
            }
        });
        addToCol(col, sens, 2);

        addToCol(col, settingLabel("SCROLL STEP", false), 10);
        SeekBar scroll = seekBar(30, Math.max(0, Math.min(30, scrollStep - 10)));
        scroll.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar sb, int progress, boolean fromUser) {
                scrollStep = 10 + progress;
                touchpad.setScrollStepDp(scrollStep);
                dScrollVal.setText(scrollStep + " dp");
                prefs.edit().putInt("scroll", scrollStep).apply();
            }

            @Override
            public void onStartTrackingTouch(SeekBar sb) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar sb) {
            }
        });
        addToCol(col, scroll, 2);

        swHaptic = makeSwitch("Haptic feedback");
        swHaptic.setOnCheckedChangeListener((b, on) -> {
            touchpad.setHaptics(on);
            prefs.edit().putBoolean("haptic", on).apply();
        });
        addToCol(col, swHaptic, 10);

        swKeep = makeSwitch("Keep screen on");
        swKeep.setOnCheckedChangeListener((b, on) -> {
            prefs.edit().putBoolean("keep", on).apply();
            updateUi();
        });
        addToCol(col, swKeep, 8);

        // DEVICE NETWORK
        addToCol(col, Ui.caption(this, "DEVICE NETWORK"), 20);
        dSsid = editText("SSID", false, false);
        addToCol(col, dSsid, 8);
        dPass = editText("Password", false, true);
        addToCol(col, dPass, 6);
        dSsidApply = Ui.button(this, "APPLY AND REBOOT", 0, 42);
        dSsidApply.setOnClickListener(v -> applyNetwork());
        addToCol(col, dSsidApply, 8);

        // ABOUT
        addToCol(col, Ui.caption(this, "ABOUT"), 20);
        TextView about = Ui.text(this, "HDL v1  /  UDP 42010  /  ESP-01 + CH9329", 10f, Ui.DIM, false, true);
        addToCol(col, about, 8);
    }

    private LinearLayout settingLabel(String label, boolean sens) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.addView(Ui.caption(this, label), new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        TextView val = Ui.text(this, sens ? String.format(Locale.US, "%.2fx", pointerSens / 100f)
                : (scrollStep + " dp"), 10.5f, Ui.MUTED, true, true);
        row.addView(val);
        if (sens) dSensVal = val;
        else dScrollVal = val;
        return row;
    }

    private SwitchCompat makeSwitch(String label) {
        SwitchCompat sw = new SwitchCompat(this);
        sw.setText(label);
        sw.setTextColor(Ui.TEXT);
        sw.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        sw.setTypeface(Typeface.create("sans-serif", Typeface.NORMAL));
        int[][] states = new int[][]{{android.R.attr.state_checked}, {}};
        sw.setTrackTintList(new ColorStateList(states, new int[]{0x994C8DFF, 0xFF2E3849}));
        sw.setThumbTintList(new ColorStateList(states, new int[]{Ui.ACCENT_HI, 0xFF8B95A7}));
        sw.setPadding(0, Ui.dp(this, 4), 0, Ui.dp(this, 4));
        return sw;
    }

    private SeekBar seekBar(int max, int progress) {
        SeekBar s = new SeekBar(this);
        s.setMax(max);
        s.setProgress(progress);
        s.setProgressTintList(ColorStateList.valueOf(Ui.ACCENT));
        s.setProgressBackgroundTintList(ColorStateList.valueOf(Ui.BORDER));
        s.setThumbTintList(ColorStateList.valueOf(Ui.ACCENT));
        s.setPadding(0, 0, 0, 0);
        return s;
    }

    private EditText editText(String hint, boolean mono, boolean password) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setHintTextColor(Ui.DIM);
        e.setTextColor(Ui.TEXT);
        e.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        e.setBackground(Ui.round(Ui.INPUT, Ui.BORDER, 8f, this));
        e.setPadding(Ui.dp(this, 10), Ui.dp(this, 10), Ui.dp(this, 10), Ui.dp(this, 10));
        if (mono) e.setTypeface(Typeface.create("monospace", Typeface.NORMAL));
        e.setSingleLine(true);
        e.setInputType(password
                ? InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD
                : InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        return e;
    }

    private void addToCol(LinearLayout col, View v, int topDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        lp.topMargin = Ui.dp(this, topDp);
        col.addView(v, lp);
    }

    private class ModeRow extends LinearLayout {
        final int mode;
        final TextView title;
        final TextView sub;
        final View dot;

        ModeRow(int mode, String t, String s) {
            super(MainActivity.this);
            this.mode = mode;
            setOrientation(HORIZONTAL);
            setGravity(Gravity.CENTER_VERTICAL);
            setPadding(Ui.dp(MainActivity.this, 12), Ui.dp(MainActivity.this, 10),
                    Ui.dp(MainActivity.this, 12), Ui.dp(MainActivity.this, 10));
            setClickable(true);

            dot = new View(MainActivity.this);
            LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(Ui.dp(MainActivity.this, 9), Ui.dp(MainActivity.this, 9));
            dlp.rightMargin = Ui.dp(MainActivity.this, 11);
            dot.setLayoutParams(dlp);
            addView(dot);

            LinearLayout col = new LinearLayout(MainActivity.this);
            col.setOrientation(VERTICAL);
            title = Ui.text(MainActivity.this, t, 12.5f, Ui.TEXT, true, false);
            sub = Ui.text(MainActivity.this, s, 10.5f, Ui.MUTED, false, false);
            col.addView(title);
            LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
            slp.topMargin = Ui.dp(MainActivity.this, 2);
            col.addView(sub, slp);
            addView(col, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));

            setOnClickListener(v -> {
                if (!isEnabled()) return;
                net.setMode(mode);
            });
        }

        void setState(boolean selected, boolean enabled) {
            setEnabled(enabled);
            setAlpha(enabled ? 1f : 0.45f);
            setBackground(Ui.ripple(Ui.round(selected ? 0x224C8DFF : Ui.PANEL,
                    selected ? Ui.ACCENT : Ui.BORDER, 8f, MainActivity.this)));
            dot.setBackground(Ui.round(selected ? Ui.ACCENT : (enabled ? Ui.BORDER_HI : Ui.BORDER), 5f, MainActivity.this));
            title.setTextColor(selected ? Ui.TEXT : 0xFFC5CEDC);
        }
    }

    // ------------------------------------------------------------------ drawer actions
    private void addManualFromInput() {
        String raw = dManual.getText().toString().trim();
        if (raw.isEmpty()) return;
        String norm = NetClient.normalizeTarget(raw);
        if (norm == null) {
            Toast.makeText(this, "Invalid address", Toast.LENGTH_SHORT).show();
            return;
        }
        net.addManual(norm);
        saveManualTargets();
        dManual.setText("");
        rebuildDevices();
        logDebug("INFO", "Manual target added: " + norm);
    }

    private void applyNetwork() {
        String ssid = dSsid.getText().toString().trim();
        String pass = dPass.getText().toString();
        if (ssid.isEmpty()) {
            Toast.makeText(this, "SSID required", Toast.LENGTH_SHORT).show();
            return;
        }
        resetInputLocal(true);
        net.setConfig(ssid, pass, true);
        dPass.setText("");
        Toast.makeText(this, "Config sent, device rebooting", Toast.LENGTH_SHORT).show();
    }

    private void confirm(String title, String msg, String positive, Runnable action) {
        new AlertDialog.Builder(this)
                .setTitle(title)
                .setMessage(msg)
                .setNegativeButton("CANCEL", null)
                .setPositiveButton(positive, (d, w) -> action.run())
                .show();
    }

    private void openDrawer() {
        if (drawerOpen) return;
        drawerOpen = true;
        drawer.setTranslationX(-drawerWidth);
        drawer.setVisibility(View.VISIBLE);
        scrim.setVisibility(View.VISIBLE);
        scrim.setAlpha(0f);
        drawer.animate().translationX(0f).setDuration(170).start();
        scrim.animate().alpha(1f).setDuration(170).start();
        rebuildDevices();
        updateUi();
    }

    private void closeDrawer() {
        if (!drawerOpen) return;
        drawerOpen = false;
        drawer.animate().translationX(-drawerWidth).setDuration(150)
                .withEndAction(() -> drawer.setVisibility(View.GONE)).start();
        scrim.animate().alpha(0f).setDuration(150)
                .withEndAction(() -> scrim.setVisibility(View.GONE)).start();
    }

    private void rebuildDevices() {
        if (dDeviceList == null) return;
        dDeviceList.removeAllViews();
        List<Protocol.DeviceInfo> list = net.snapshotDevices();
        Collections.sort(list, (a, b) -> {
            boolean ao = net.isOnline(a.uid);
            boolean bo = net.isOnline(b.uid);
            if (ao != bo) return ao ? -1 : 1;
            return Integer.compare(a.uid, b.uid);
        });
        int shown = 0;
        for (Protocol.DeviceInfo d : list) {
            addToCol(dDeviceList, deviceRow(d), shown == 0 ? 0 : 6);
            shown++;
        }
        for (String hp : net.snapshotManual()) {
            boolean matched = false;
            for (Protocol.DeviceInfo d : list) {
                if (hp.equals(d.ip + ":" + d.port)) {
                    matched = true;
                    break;
                }
            }
            if (!matched) {
                addToCol(dDeviceList, manualRow(hp), shown == 0 ? 0 : 6);
                shown++;
            }
        }
        if (shown == 0) {
            TextView hint = Ui.text(this, "Searching LAN...", 11f, Ui.DIM, false, false);
            addToCol(dDeviceList, hint, 6);
        }
    }

    private LinearLayout deviceRow(Protocol.DeviceInfo d) {
        boolean online = net.isOnline(d.uid);
        boolean selected = d.uid == net.getTargetUid();
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(Ui.dp(this, 10), Ui.dp(this, 9), Ui.dp(this, 10), Ui.dp(this, 9));
        row.setBackground(Ui.ripple(Ui.round(selected ? 0x224C8DFF : Ui.PANEL,
                selected ? Ui.ACCENT : Ui.BORDER, 8f, this)));
        row.setClickable(true);

        View dot = new View(this);
        boolean live = d.uid == net.getTargetUid() && net.isControlled();
        int dotColor = !online ? Ui.DIM : (live ? Ui.ACCENT : (d.ctrl == 1 ? Ui.WARN : Ui.OK));
        dot.setBackground(Ui.round(dotColor, 4f, this));
        LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(Ui.dp(this, 8), Ui.dp(this, 8));
        dlp.rightMargin = Ui.dp(this, 10);
        row.addView(dot, dlp);

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        String rowTitle = (d.host != null && !d.host.isEmpty()) ? d.host : Protocol.formatUid(d.uid);
        col.addView(Ui.text(this, rowTitle, 13f, Ui.TEXT, true, true));
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        slp.topMargin = Ui.dp(this, 2);
        col.addView(Ui.text(this, Protocol.formatUid(d.uid) + "  ·  " + d.ip + ":" + d.port,
                10.5f, Ui.MUTED, false, true), slp);
        row.addView(col, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));

        LinearLayout right = new LinearLayout(this);
        right.setOrientation(LinearLayout.VERTICAL);
        right.setGravity(Gravity.END);
        TextView tag = Ui.text(this, Protocol.modeName(d.mode), 10f, Ui.ACCENT_HI, true, false);
        tag.setLetterSpacing(0.1f);
        tag.setGravity(Gravity.END);
        right.addView(tag);
        String st;
        int stColor;
        if (!online) {
            st = "OFFLINE";
            stColor = Ui.DIM;
        } else if (d.uid == net.getTargetUid() && net.isControlled()) {
            st = "LIVE";
            stColor = Ui.OK;
        } else if (d.ctrl == 1) {
            st = "BUSY";
            stColor = Ui.WARN;
        } else {
            st = "FREE";
            stColor = Ui.OK;
        }
        TextView state = Ui.text(this, st, 10f, stColor, true, false);
        state.setLetterSpacing(0.08f);
        state.setGravity(Gravity.END);
        LinearLayout.LayoutParams stlp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        stlp.topMargin = Ui.dp(this, 3);
        right.addView(state, stlp);
        row.addView(right);

        row.setOnClickListener(v -> {
            resetInputLocal(false);
            net.selectTargetUid(d.uid);
            closeDrawer();
        });
        return row;
    }

    private LinearLayout manualRow(String hp) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(Ui.dp(this, 10), Ui.dp(this, 9), Ui.dp(this, 10), Ui.dp(this, 9));
        boolean selected = net.getTargetUid() < 0 && hp.equals(net.getTargetIp() + ":" + net.getTargetPort());
        row.setBackground(Ui.ripple(Ui.round(selected ? 0x224C8DFF : Ui.PANEL,
                selected ? Ui.ACCENT : Ui.BORDER, 8f, this)));
        row.setClickable(true);

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.addView(Ui.text(this, "MANUAL TARGET", 11.5f, Ui.TEXT, true, true));
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        slp.topMargin = Ui.dp(this, 2);
        col.addView(Ui.text(this, hp, 10.5f, Ui.MUTED, false, true), slp);
        row.addView(col, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));

        TextView remove = Ui.text(this, "REMOVE", 10f, Ui.DIM, true, false);
        remove.setLetterSpacing(0.1f);
        remove.setPadding(Ui.dp(this, 8), Ui.dp(this, 6), 0, Ui.dp(this, 6));
        remove.setClickable(true);
        remove.setOnClickListener(v -> {
            net.removeManual(hp);
            saveManualTargets();
            rebuildDevices();
            updateUi();
        });
        row.addView(remove);

        row.setOnClickListener(v -> {
            resetInputLocal(false);
            net.selectManual(hp);
            closeDrawer();
        });
        return row;
    }

    // ------------------------------------------------------------------ log overlay
    private void buildLogOverlay() {
        logOverlay = new FrameLayout(this);
        logOverlay.setBackgroundColor(0xE605070A);
        logOverlay.setVisibility(View.GONE);
        logOverlay.setClickable(true);
        root.addView(logOverlay, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));
        ViewCompat.setOnApplyWindowInsetsListener(logOverlay, (v, insets) -> {
            Insets sb = insets.getInsets(WindowInsetsCompat.Type.systemBars());
            int p = Ui.dp(this, 10);
            v.setPadding(p + sb.left, p + sb.top, p + sb.right, p + sb.bottom);
            return insets;
        });

        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(Ui.dp(this, 13), Ui.dp(this, 10), Ui.dp(this, 13), Ui.dp(this, 13));
        panel.setBackground(Ui.round(Ui.PANEL, Ui.BORDER, 12f, this));
        logOverlay.addView(panel, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));

        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        logTabInput = Ui.text(this, "INPUT", 11f, Ui.TEXT, true, false);
        logTabDebug = Ui.text(this, "DEBUG", 11f, Ui.MUTED, true, false);
        for (TextView t : new TextView[]{logTabInput, logTabDebug}) {
            t.setLetterSpacing(0.14f);
            t.setPadding(0, Ui.dp(this, 6), Ui.dp(this, 16), Ui.dp(this, 6));
            t.setClickable(true);
        }
        logTabInput.setOnClickListener(v -> switchLogTab(0));
        logTabDebug.setOnClickListener(v -> switchLogTab(1));
        head.addView(logTabInput);
        head.addView(logTabDebug);

        View spacer = new View(this);
        head.addView(spacer, new LinearLayout.LayoutParams(0, 1, 1f));

        TextView clear = Ui.text(this, "CLEAR", 10f, Ui.MUTED, true, false);
        clear.setLetterSpacing(0.12f);
        clear.setPadding(Ui.dp(this, 10), Ui.dp(this, 8), Ui.dp(this, 10), Ui.dp(this, 8));
        clear.setClickable(true);
        clear.setOnClickListener(v -> {
            if (logTab == 0) inputLogBuf.clear();
            else debugLogBuf.clear();
            refreshLog();
        });
        head.addView(clear);

        ImageButton close = iconButton(R.drawable.ic_close);
        close.setLayoutParams(new LinearLayout.LayoutParams(Ui.dp(this, 34), Ui.dp(this, 34)));
        close.setOnClickListener(v -> hideLog());
        head.addView(close);
        panel.addView(head, new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        logScroll = new ScrollView(this);
        logScroll.setBackground(Ui.round(Ui.INPUT, Ui.BORDER, 8f, this));
        logScroll.setVerticalScrollBarEnabled(false);
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f);
        slp.topMargin = Ui.dp(this, 10);
        panel.addView(logScroll, slp);
        logText = Ui.text(this, "", 11f, Ui.TEXT, false, true);
        logText.setLineSpacing(Ui.dp(this, 3), 1f);
        logText.setPadding(Ui.dp(this, 10), Ui.dp(this, 10), Ui.dp(this, 10), Ui.dp(this, 10));
        logText.setTextIsSelectable(true);
        logScroll.addView(logText, new ScrollView.LayoutParams(MATCH_PARENT, WRAP_CONTENT));
    }

    private void showLog() {
        switchLogTab(logTab);
        logOverlay.setVisibility(View.VISIBLE);
        logOverlay.setAlpha(0f);
        logOverlay.animate().alpha(1f).setDuration(130).start();
    }

    private void hideLog() {
        logOverlay.setVisibility(View.GONE);
    }

    private void switchLogTab(int tab) {
        logTab = tab;
        logTabInput.setTextColor(tab == 0 ? Ui.TEXT : Ui.MUTED);
        logTabDebug.setTextColor(tab == 1 ? Ui.TEXT : Ui.MUTED);
        refreshLog();
    }

    private void refreshLog() {
        if (logText == null) return;
        ArrayDeque<String> buf = logTab == 0 ? inputLogBuf : debugLogBuf;
        StringBuilder sb = new StringBuilder();
        for (String line : buf) {
            if (sb.length() > 0) sb.append('\n');
            sb.append(line);
        }
        logText.setText(sb.toString());
        logScroll.post(() -> logScroll.fullScroll(View.FOCUS_DOWN));
    }

    private static String stamp() {
        return new SimpleDateFormat("HH:mm:ss.SSS", Locale.US).format(new Date());
    }

    private void logInput(String text) {
        Runnable r = () -> {
            if (inputLogBuf.size() >= LOG_MAX) inputLogBuf.pollFirst();
            inputLogBuf.addLast(stamp() + "  " + text);
            if (logOverlay.getVisibility() == View.VISIBLE && logTab == 0) refreshLog();
        };
        if (Looper.myLooper() == Looper.getMainLooper()) r.run();
        else ui.post(r);
    }

    private void logDebug(String level, String text) {
        Runnable r = () -> {
            if (debugLogBuf.size() >= LOG_MAX) debugLogBuf.pollFirst();
            debugLogBuf.addLast(stamp() + "  " + level + "  " + text);
            if (logOverlay.getVisibility() == View.VISIBLE && logTab == 1) refreshLog();
        };
        if (Looper.myLooper() == Looper.getMainLooper()) r.run();
        else ui.post(r);
    }

    // ------------------------------------------------------------------ NetClient.Listener
    @Override
    public void onDevicesChanged() {
        rebuildDevices();
        updateUi();
    }

    @Override
    public void onStateChanged() {
        updateUi();
    }

    @Override
    public void onLog(String level, String text) {
        logDebug(level, text);
    }

    @Override
    public void onControlLost(String reason) {
        resetInputLocal(false);
        logInput("RELEASED  (" + reason + ")");
        updateUi();
    }

    @Override
    public void onControlGained() {
        logInput("CONTROL ACQUIRED");
        updateUi();
    }

    // ------------------------------------------------------------------ state rendering
    private void stylePill(TextView tv, String text, int fg, int bg, int stroke) {
        tv.setText(text);
        tv.setTextColor(fg);
        tv.setBackground(Ui.round(bg, stroke, 12f, this));
    }

    private void updateUi() {
        Protocol.DeviceInfo d = net.getInfo();
        boolean target = net.getTargetIp() != null;
        boolean online = net.isTargetOnline();
        boolean ctl = net.isControlled();
        int expected = net.getExpectedMode();
        int mode = d != null ? d.mode : -1;
        if (expected >= 0) mode = expected;

        tvTitle.setText(d != null ? (d.host != null && !d.host.isEmpty() ? d.host : Protocol.formatUid(d.uid))
                : (target ? "MANUAL" : "NO DEVICE"));
        if (target) {
            tvSub.setText((d != null ? Protocol.formatUid(d.uid) + "  " : "")
                    + net.getTargetIp() + ":" + net.getTargetPort());
        } else {
            tvSub.setText("HDL v1  /  UDP 42010");
        }

        String stateTxt;
        int fg, bg, stroke;
        if (!target) {
            stateTxt = "IDLE";
            fg = Ui.MUTED;
            bg = Ui.PANEL;
            stroke = Ui.BORDER;
        } else if (ctl) {
            stateTxt = "LIVE";
            fg = Ui.OK;
            bg = 0x1F3DD68C;
            stroke = 0x883DD68C;
        } else if (online && d != null && d.ctrl == 1) {
            stateTxt = "BUSY";
            fg = Ui.WARN;
            bg = 0x1FF0B35B;
            stroke = 0x88F0B35B;
        } else if (online) {
            stateTxt = "READY";
            fg = Ui.ACCENT_HI;
            bg = 0x1F4C8DFF;
            stroke = 0x884C8DFF;
        } else {
            stateTxt = "OFFLINE";
            fg = Ui.ERR;
            bg = 0x1FFF6470;
            stroke = 0x88FF6470;
        }
        stylePill(tvState, stateTxt, fg, bg, stroke);

        if (tvKbInfo != null) {
            String hostTxt = (d != null && d.host != null && !d.host.isEmpty()) ? "  " + d.host : "";
            tvKbInfo.setText((d != null ? Protocol.formatUid(d.uid) : (target ? "MANUAL" : "NO DEVICE")) + hostTxt
                    + "  /  " + (mode >= 0 ? Protocol.modeName(mode) : "--") + "  /  " + stateTxt);
        }

        if (dUid != null) {
            dUid.setText(d != null ? (d.host != null && !d.host.isEmpty() ? d.host : Protocol.formatUid(d.uid))
                    : (target ? "MANUAL" : "------"));
            dAddr.setText(target ? ((d != null ? Protocol.formatUid(d.uid) + "  " : "")
                    + net.getTargetIp() + ":" + net.getTargetPort()) : "no device selected");
            dMode.setText("MODE " + (mode >= 0 ? Protocol.modeName(mode) : "--"));
            dState.setText(stateTxt);
            dState.setTextColor(fg);
            updateLease();
        }

        // control buttons
        boolean canTake = target && online && !ctl && d != null && d.ctrl == 0;
        dTake.setEnabled(ctl || canTake);
        dTake.setText(ctl ? "RELEASE CONTROL" : "TAKE CONTROL");
        Ui.applyButtonKind(this, dTake, ctl ? 0 : 1);
        boolean showForce = target && online && d != null && d.ctrl == 1 && !ctl;
        dForce.setVisibility(showForce ? View.VISIBLE : View.INVISIBLE);
        dForce.setEnabled(target && online && !ctl);
        dReleaseKeys.setEnabled(ctl);
        Ui.applyButtonKind(this, dForce, 0);
        Ui.applyButtonKind(this, dReleaseKeys, 0);
        boolean admin = ctl && online;
        dReboot.setEnabled(admin);
        Ui.applyButtonKind(this, dReboot, 0);
        dFactory.setEnabled(admin);
        Ui.applyButtonKind(this, dFactory, 0);
        if (admin) dFactory.setTextColor(Ui.ERR);
        dSsidApply.setEnabled(admin);
        Ui.applyButtonKind(this, dSsidApply, 0);

        boolean canMode = target && online && (ctl || (d != null && d.ctrl == 0)) && expected < 0;
        for (int i = 0; i < modeRows.size(); i++) {
            modeRows.get(i).setState(i == mode, canMode);
        }

        boolean keep = prefs != null && prefs.getBoolean("keep", true);
        if (ctl && keep) {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } else {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
    }

    private void updateLease() {
        if (dLease == null) return;
        if (net.isControlled()) {
            dLease.setText(String.format(Locale.US, "LEASE  %.1fs", net.getLeaseRemainingMs() / 1000f));
            dLease.setTextColor(net.getLeaseRemainingMs() > 1500 ? Ui.MUTED : Ui.WARN);
        } else {
            dLease.setText("LEASE  --");
            dLease.setTextColor(Ui.DIM);
        }
    }

    // ------------------------------------------------------------------ keyboard / mouse input
    private byte[] buildReport() {
        byte[] r = new byte[8];
        r[0] = (byte) (stickyMods | hwMods);
        int idx = 2;
        for (int u : pressedUsage) {
            if (idx >= 8) break;
            r[idx++] = (byte) u;
        }
        for (int u : hwKeys) {
            if (idx >= 8) break;
            if (!pressedUsage.contains(u)) r[idx++] = (byte) u;
        }
        return r;
    }

    private void sendKeyState() {
        net.sendKb(buildReport());
    }

    private void updateModViews() {
        int m = stickyMods | hwMods;
        for (KeyView v : modViews) {
            v.setActive((m & v.spec().modBit) != 0);
        }
        if (chipCtrl != null) {
            styleModChip(chipCtrl, (m & (HidKeyMap.MOD_LCTRL | HidKeyMap.MOD_RCTRL)) != 0);
            styleModChip(chipShift, (m & (HidKeyMap.MOD_LSHIFT | HidKeyMap.MOD_RSHIFT)) != 0);
            styleModChip(chipAlt, (m & (HidKeyMap.MOD_LALT | HidKeyMap.MOD_RALT)) != 0);
        }
    }

    private String modsText(int mod) {
        StringBuilder sb = new StringBuilder();
        if ((mod & (HidKeyMap.MOD_LCTRL | HidKeyMap.MOD_RCTRL)) != 0) sb.append("Ctrl+");
        if ((mod & (HidKeyMap.MOD_LSHIFT | HidKeyMap.MOD_RSHIFT)) != 0) sb.append("Shift+");
        if ((mod & (HidKeyMap.MOD_LALT | HidKeyMap.MOD_RALT)) != 0) sb.append("Alt+");
        if ((mod & (HidKeyMap.MOD_LGUI | HidKeyMap.MOD_RGUI)) != 0) sb.append("Win+");
        return sb.toString();
    }

    private void startRepeat(int usage) {
        stopRepeat();
        repeatUsage = usage;
        ui.postDelayed(repeatRunnable, 380);
    }

    private void stopRepeat() {
        ui.removeCallbacks(repeatRunnable);
        repeatUsage = -1;
    }

    private void resetInputLocal(boolean sendZero) {
        stopRepeat();
        stickyMods = 0;
        hwMods = 0;
        pressedUsage.clear();
        hwKeys.clear();
        updateModViews();
        if (sendZero) {
            net.sendKb(new byte[8]);
            mouseMask = 0;
            net.mouseButtons(0);
        }
    }

    @Override
    public void onKeyDown(KeyView v) {
        KeyView.Spec s = v.spec();
        if (!net.isControlled()) {
            return;
        }
        if (s.modBit != 0) {
            stickyMods ^= s.modBit;
            updateModViews();
            sendKeyState();
            logInput("MOD " + s.label + ((stickyMods & s.modBit) != 0 ? " ON" : " OFF"));
            return;
        }
        if (pressedUsage.contains(s.usage)) return;
        if (pressedUsage.size() >= 6) return;
        pressedUsage.add(s.usage);
        sendKeyState();
        String prefix = modsText(stickyMods | hwMods);
        logInput("KB " + prefix + s.label);
        if (stickyMods != 0) {
            stickyMods = 0;
            updateModViews();
        }
        if (s.repeat) startRepeat(s.usage);
    }

    @Override
    public void onKeyUp(KeyView v) {
        KeyView.Spec s = v.spec();
        if (s.modBit != 0) return;
        if (!pressedUsage.remove(s.usage)) return;
        if (repeatUsage == s.usage) stopRepeat();
        sendKeyState();
        if (pressedUsage.isEmpty()) logInput("KB release");
        else logInput("KB " + s.label + " up");
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int kc = e.getKeyCode();
        int action = e.getAction();
        boolean relevant = kc != KeyEvent.KEYCODE_BACK && kc != KeyEvent.KEYCODE_VOLUME_UP
                && kc != KeyEvent.KEYCODE_VOLUME_DOWN && kc != KeyEvent.KEYCODE_HOME;
        if (relevant && (action == KeyEvent.ACTION_DOWN || action == KeyEvent.ACTION_UP)) {
            boolean editing = getCurrentFocus() instanceof EditText;
            boolean overlay = (logOverlay != null && logOverlay.getVisibility() == View.VISIBLE) || drawerOpen;
            if (!editing && !overlay && net.isControlled()) {
                int[] m = HidKeyMap.map(kc);
                if (m != null) {
                    if (m[0] == 0) {
                        if (action == KeyEvent.ACTION_DOWN) hwMods |= m[1];
                        else hwMods &= ~m[1];
                        updateModViews();
                        sendKeyState();
                        return true;
                    }
                    if (action == KeyEvent.ACTION_DOWN) {
                        if (e.getRepeatCount() == 0) {
                            hwKeys.add(m[0]);
                            logInput("KB " + modsText(stickyMods | hwMods) + HidKeyMap.usageLabel(m[0]));
                        } else {
                            hwKeys.remove(m[0]);
                            hwKeys.add(m[0]);
                        }
                        sendKeyState();
                        return true;
                    } else {
                        if (hwKeys.remove(m[0])) {
                            sendKeyState();
                            return true;
                        }
                    }
                }
            }
        }
        return super.dispatchKeyEvent(e);
    }
}
