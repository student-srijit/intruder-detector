package com.intruderguard.app;

import android.content.Context;
import android.os.Build;
import android.text.InputType;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

/**
 * What a user sees first: the app finds the Intruder Guard service by itself (no address, no codes), then asks for
 * an email and password. The first account created on a fresh service becomes the owner.
 */
class AuthScreen extends Screen {
    private LinearLayout form;
    private ProgressBar spin;
    private TextView status, err, title, toggle;
    private EditText name, email, pass;
    private Button go, retry;
    private boolean started, register, firstRun, signup;
    private int taps;

    AuthScreen(MainActivity a) { super(a); }

    private EditText field(Context c, String hint, int type) {
        EditText e = new EditText(c);
        e.setHint(hint);
        e.setSingleLine(true);
        e.setInputType(type);
        e.setTextColor(UI.TXT);
        e.setHintTextColor(UI.MUTED);
        e.setBackground(UI.shape(UI.PANEL2, 10, UI.LINE));
        e.setPadding(UI.dp(14), UI.dp(12), UI.dp(14), UI.dp(12));
        return e;
    }

    @Override
    View build() {
        Context c = a;
        LinearLayout col = UI.vbox(c);
        col.setPadding(UI.dp(26), UI.dp(56), UI.dp(26), UI.dp(24));
        col.setBackgroundColor(UI.BG);

        ImageView logo = new ImageView(c);
        logo.setImageResource(R.drawable.ic_launcher);
        logo.setOnClickListener(v -> {                                   // hidden: 5 taps = manual connection for IT admins
            if (++taps >= 5) a.showConnect();
        });
        col.addView(logo, UI.lp(76, 76, 0, 0, 0, 16));
        col.addView(UI.tv(c, "Intruder Guard", 30, UI.TXT, true));
        col.addView(UI.tv(c, "AI that watches the cameras, so people don't have to.", 14, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 4, 0, 26));

        LinearLayout st = UI.hbox(c);
        spin = new ProgressBar(c);
        st.addView(spin, UI.lp(22, 22, 0, 0, 12, 0));
        status = UI.tv(c, "Connecting securely...", 14, UI.MUTED, false);
        st.addView(status, UI.weight(1, 0, 0, 0, 0));
        col.addView(st, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));
        retry = UI.primary(c, "Try again", v -> start());
        retry.setVisibility(View.GONE);
        col.addView(retry, UI.lp(UI.MATCH, 48));

        form = UI.vbox(c);
        form.setVisibility(View.GONE);
        title = UI.tv(c, "Sign in", 20, UI.TXT, true);
        form.addView(title, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 12));
        name = field(c, "Full name", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_WORDS | InputType.TYPE_TEXT_VARIATION_PERSON_NAME);
        email = field(c, "Work email", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS);
        pass = field(c, "Password", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        pass.setImeOptions(EditorInfo.IME_ACTION_GO);
        pass.setOnEditorActionListener((v, id, e) -> {
            submit();
            return true;
        });
        form.addView(name, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 10));
        form.addView(email, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 10));
        form.addView(pass, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 8));
        err = UI.tv(c, "", 13, UI.RED, false);
        form.addView(err, UI.lp(UI.MATCH, UI.WRAP, 0, 0, 0, 8));
        go = UI.primary(c, "Sign in", v -> submit());
        form.addView(go, UI.lp(UI.MATCH, 50));
        toggle = UI.tv(c, "", 14, UI.ACCENT, false);
        toggle.setPadding(0, UI.dp(16), 0, UI.dp(8));
        toggle.setOnClickListener(v -> {
            register = !register;
            layoutForm();
        });
        form.addView(toggle);
        col.addView(form, UI.lp(UI.MATCH, UI.WRAP));

        col.addView(UI.tv(c, "Your cameras and alerts stay private to your organisation. Sessions are encrypted in transit.", 11.5f, UI.MUTED, false), UI.lp(UI.MATCH, UI.WRAP, 0, 28, 0, 0));

        ScrollView sv = new ScrollView(c);
        sv.setBackgroundColor(UI.BG);
        sv.setFillViewport(true);
        sv.addView(col);
        root = sv;
        return sv;
    }

    @Override
    void onShow() {
        if (!started) start();
    }

    private void busy(String msg) {
        spin.setVisibility(View.VISIBLE);
        status.setText(msg);
        status.setTextColor(UI.MUTED);
        retry.setVisibility(View.GONE);
    }

    void start() {
        started = true;
        form.setVisibility(View.GONE);
        busy("Connecting securely...");
        Net.async(() -> {
            String url = Backend.resolveBlocking(true);
            if (url == null) throw new Exception("Can't reach the Intruder Guard service right now. Check your internet connection.");
            Store.setServer(url);
            return Net.json(url, "/api/info", 8000);
        }, (info, e) -> {
            if (e != null || info == null) {
                spin.setVisibility(View.GONE);
                status.setText(e == null ? "Connection failed" : e);
                status.setTextColor(UI.AMBER);
                retry.setVisibility(View.VISIBLE);
                return;
            }
            if (!info.optBoolean("login", false)) {                         // an open server (local demo): no account needed
                Store.setOpen(true);
                a.showMain(0);
                return;
            }
            Store.setOpen(false);
            firstRun = info.optBoolean("first_run", false);
            signup = info.optBoolean("signup", true);
            register = firstRun;
            spin.setVisibility(View.GONE);
            status.setText(firstRun ? "Welcome. Set up your organisation." : "Sign in to continue.");
            form.setVisibility(View.VISIBLE);
            layoutForm();
        });
    }

    private void layoutForm() {
        err.setText("");
        err.setTextColor(UI.RED);
        name.setVisibility(register ? View.VISIBLE : View.GONE);
        title.setText(firstRun ? "Create the owner account" : register ? "Create your account" : "Sign in");
        go.setText(register ? "Create account" : "Sign in");
        pass.setHint(register ? "Password (8+ characters)" : "Password");
        toggle.setVisibility(firstRun || !signup ? View.GONE : View.VISIBLE);
        toggle.setText(register ? "Already have an account? Sign in" : "New here? Create an account");
    }

    private void submit() {
        String em = email.getText().toString().trim(), pw = pass.getText().toString(), nm = name.getText().toString().trim();
        if (em.isEmpty() || pw.isEmpty() || (register && nm.isEmpty())) {
            err.setText("Fill in all the fields");
            return;
        }
        err.setText("");
        go.setEnabled(false);
        go.setText("Please wait...");
        final boolean reg = register;
        Net.async(() -> {
            JSONObject b = new JSONObject();
            b.put("email", em);
            b.put("password", pw);
            b.put("name", nm);
            b.put("device", Build.MANUFACTURER + " " + Build.MODEL);
            return Net.postTo(Store.server(), reg ? "/api/auth/register" : "/api/auth/login", b);
        }, (j, e) -> {
            go.setEnabled(true);
            go.setText(register ? "Create account" : "Sign in");
            if (e != null || j == null) {
                err.setText(e == null ? "Something went wrong" : e);
                return;
            }
            if (j.optBoolean("pending")) {                                  // waits for the owner's approval
                register = false;
                layoutForm();
                err.setTextColor(UI.GREEN);
                err.setText(j.optString("message", "Request sent. The owner has to approve your account before you can sign in."));
                return;
            }
            JSONObject u = j.optJSONObject("user");
            Store.setSession(j.optString("token"), u == null ? "" : u.optString("name"), u == null ? "" : u.optString("email"),
                    u == null ? "" : u.optString("role"));
            a.showMain(0);
        });
    }
}
