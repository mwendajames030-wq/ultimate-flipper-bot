package com.kanha.ultimateflipper;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.net.HttpURLConnection;
import java.net.URL;

public class MainActivity extends Activity {

    private static final int BG = Color.rgb(7, 10, 15);
    private static final int INPUT_BG = Color.rgb(11, 17, 25);
    private static final int LINE = Color.rgb(29, 40, 55);
    private static final int TXT = Color.rgb(248, 250, 252);
    private static final int MUTED = Color.rgb(139, 155, 176);
    private static final int GREEN = Color.rgb(74, 222, 128);
    private static final int GREEN_DARK = Color.rgb(47, 190, 105);
    private static final int RED = Color.rgb(248, 113, 113);

    private SharedPreferences prefs;
    private WebView web;
    private ScrollView setup;
    private EditText serverInput;
    private EditText tokenInput;
    private TextView errorView;
    private Button connectButton;
    private ProgressBar progress;
    private String activeServer;
    private String activeToken;
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Window window = getWindow();
        window.setStatusBarColor(BG);
        window.setNavigationBarColor(BG);
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);

        prefs = getSharedPreferences("flipper", MODE_PRIVATE);
        buildUi();

        String server = prefs.getString("server", "");
        String token = prefs.getString("token", "");
        if (server.length() > 0 && token.length() > 0) {
            openPanel(server, token);
        } else {
            showSetup("");
        }
    }

    // ------------------------------------------------------------------ ui
    private void buildUi() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        setContentView(root);

        web = new WebView(this);
        web.setBackgroundColor(BG);
        web.setVisibility(View.GONE);
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        ws.setCacheMode(WebSettings.LOAD_DEFAULT);
        ws.setLoadWithOverviewMode(true);
        ws.setUseWideViewPort(true);
        ws.setSupportZoom(false);
        ws.setBuiltInZoomControls(false);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleUrl(request.getUrl());
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleUrl(Uri.parse(url));
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                injectToken();
            }
        });
        web.setWebChromeClient(new WebChromeClient());
        web.addJavascriptInterface(new Bridge(), "Android");
        root.addView(web, full());

        setup = buildSetup();
        root.addView(setup, full());
    }

    private ScrollView buildSetup() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BG);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_HORIZONTAL);
        box.setPadding(dp(26), dp(56), dp(26), dp(32));
        scroll.addView(box, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView logo = new TextView(this);
        logo.setText("UF");
        logo.setTextColor(Color.rgb(4, 18, 10));
        logo.setTextSize(24);
        logo.setTypeface(null, Typeface.BOLD);
        logo.setGravity(Gravity.CENTER);
        GradientDrawable logoBg = new GradientDrawable();
        logoBg.setShape(GradientDrawable.RECTANGLE);
        logoBg.setCornerRadius(dp(18));
        logoBg.setColors(new int[]{GREEN, GREEN_DARK});
        logo.setBackground(logoBg);
        LinearLayout.LayoutParams logoLp = new LinearLayout.LayoutParams(dp(64), dp(64));
        logoLp.gravity = Gravity.CENTER_HORIZONTAL;
        box.addView(logo, logoLp);

        TextView title = new TextView(this);
        title.setText("ULTIMATE FLIPPER");
        title.setTextColor(TXT);
        title.setTextSize(22);
        title.setTypeface(null, Typeface.BOLD);
        title.setLetterSpacing(0.12f);
        title.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        titleLp.topMargin = dp(18);
        box.addView(title, titleLp);

        TextView sub = new TextView(this);
        sub.setText("Connect to the agent running on your MT5 host.");
        sub.setTextColor(MUTED);
        sub.setTextSize(14);
        sub.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        subLp.topMargin = dp(8);
        subLp.bottomMargin = dp(20);
        box.addView(sub, subLp);

        box.addView(label("AGENT URL"));
        serverInput = input("http://192.168.1.10:8080", InputType.TYPE_TEXT_VARIATION_URI);
        box.addView(serverInput);

        box.addView(label("PAIRING TOKEN"));
        tokenInput = input("token printed by the agent", InputType.TYPE_CLASS_TEXT);
        box.addView(tokenInput);

        connectButton = new Button(this);
        connectButton.setText("CONNECT");
        connectButton.setAllCaps(true);
        connectButton.setTextColor(Color.rgb(4, 18, 10));
        connectButton.setTextSize(13);
        connectButton.setTypeface(null, Typeface.BOLD);
        connectButton.setLetterSpacing(0.08f);
        GradientDrawable btnBg = new GradientDrawable();
        btnBg.setShape(GradientDrawable.RECTANGLE);
        btnBg.setCornerRadius(dp(13));
        btnBg.setColors(new int[]{GREEN, GREEN_DARK});
        connectButton.setBackground(btnBg);
        LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(52));
        btnLp.topMargin = dp(20);
        box.addView(connectButton, btnLp);
        connectButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                connect();
            }
        });

        progress = new ProgressBar(this);
        progress.setVisibility(View.GONE);
        LinearLayout.LayoutParams progressLp = new LinearLayout.LayoutParams(dp(28), dp(28));
        progressLp.topMargin = dp(12);
        progressLp.gravity = Gravity.CENTER_HORIZONTAL;
        box.addView(progress, progressLp);

        errorView = new TextView(this);
        errorView.setTextColor(RED);
        errorView.setTextSize(13);
        errorView.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams errLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        errLp.topMargin = dp(12);
        box.addView(errorView, errLp);

        TextView hint = new TextView(this);
        hint.setText("Start the agent on the machine that runs MetaTrader 5, then paste the URL and token. The token is written to agent/pairing.txt when the agent boots.");
        hint.setTextColor(MUTED);
        hint.setTextSize(12);
        hint.setLineSpacing(dp(2), 1f);
        hint.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams hintLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hintLp.topMargin = dp(26);
        box.addView(hint, hintLp);

        return scroll;
    }

    private TextView label(String text) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextColor(MUTED);
        v.setTextSize(10);
        v.setTypeface(null, Typeface.BOLD);
        v.setLetterSpacing(0.16f);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(14);
        v.setLayoutParams(lp);
        return v;
    }

    private EditText input(String hint, int inputType) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setHintTextColor(MUTED);
        e.setTextColor(TXT);
        e.setTextSize(15);
        e.setInputType(inputType);
        e.setSingleLine(true);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(INPUT_BG);
        bg.setCornerRadius(dp(12));
        bg.setStroke(dp(1), LINE);
        e.setBackground(bg);
        e.setPadding(dp(14), dp(13), dp(14), dp(13));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(6);
        e.setLayoutParams(lp);
        return e;
    }

    private void showSetup(String error) {
        setup.setVisibility(View.VISIBLE);
        web.setVisibility(View.GONE);
        errorView.setText(error == null ? "" : error);
        connectButton.setEnabled(true);
        connectButton.setText("CONNECT");
        progress.setVisibility(View.GONE);
        tokenInput.setText("");
        String saved = prefs.getString("server", "");
        if (saved.length() > 0 && serverInput.getText().length() == 0) {
            serverInput.setText(saved);
        }
    }

    private void openPanel(String server, String token) {
        activeServer = server;
        activeToken = token;
        setup.setVisibility(View.GONE);
        web.setVisibility(View.VISIBLE);
        web.loadUrl(server + "/m#token=" + Uri.encode(token));
    }

    @SuppressLint("JavascriptInterface")
    private void injectToken() {
        if (activeToken == null) return;
        String js = "try{localStorage.setItem('flipper_token',"
                + JSONObject.quote(activeToken) + ");}catch(e){}";
        web.evaluateJavascript(js, null);
    }

    private boolean handleUrl(Uri uri) {
        if (uri == null) return false;
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase();
        if (scheme.equals("http") || scheme.equals("https")) {
            String host = uri.getHost();
            String panelHost = null;
            try {
                panelHost = Uri.parse(activeServer).getHost();
            } catch (Exception ignored) {
            }
            if (host != null && panelHost != null && host.equalsIgnoreCase(panelHost)) {
                return false;
            }
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, uri));
            } catch (Exception ignored) {
            }
            return true;
        }
        if (scheme.equals("whatsapp") || scheme.equals("tg")
                || scheme.equals("mailto") || scheme.equals("tel")) {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, uri));
            } catch (Exception ignored) {
            }
            return true;
        }
        return false;
    }

    // ------------------------------------------------------------- connect
    private void connect() {
        String raw = serverInput.getText().toString().trim();
        String token = tokenInput.getText().toString().trim();
        if (raw.length() == 0) {
            errorView.setText("Agent URL is required.");
            return;
        }
        if (token.length() == 0) {
            errorView.setText("Pairing token is required.");
            return;
        }
        final String server = normalize(raw);
        errorView.setText("");
        connectButton.setEnabled(false);
        connectButton.setText("CONNECTING");
        progress.setVisibility(View.VISIBLE);

        new Thread(new Runnable() {
            @Override
            public void run() {
                String error = null;
                try {
                    int code = probe(server, token);
                    if (code == 200) {
                        prefs.edit().putString("server", server).putString("token", token).apply();
                        ui.post(new Runnable() {
                            @Override
                            public void run() {
                                progress.setVisibility(View.GONE);
                                openPanel(server, token);
                            }
                        });
                        return;
                    }
                    if (code == 401) {
                        error = "Token rejected by the agent.";
                    } else {
                        error = "Agent returned HTTP " + code + ".";
                    }
                } catch (Exception e) {
                    String msg = e.getMessage();
                    error = "Cannot reach agent" + (msg == null ? "." : (": " + msg));
                }
                final String finalError = error;
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        progress.setVisibility(View.GONE);
                        connectButton.setEnabled(true);
                        connectButton.setText("CONNECT");
                        errorView.setText(finalError);
                    }
                });
            }
        }).start();
    }

    private int probe(String server, String token) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(server + "/api/status").openConnection();
        conn.setConnectTimeout(10000);
        conn.setReadTimeout(10000);
        conn.setRequestMethod("GET");
        conn.setRequestProperty("Authorization", "Bearer " + token);
        conn.setRequestProperty("Accept", "application/json");
        int code = conn.getResponseCode();
        conn.disconnect();
        return code;
    }

    private String normalize(String raw) {
        String s = raw.trim();
        if (!s.startsWith("http://") && !s.startsWith("https://")) {
            s = "http://" + s;
        }
        while (s.endsWith("/")) {
            s = s.substring(0, s.length() - 1);
        }
        return s;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private FrameLayout.LayoutParams full() {
        return new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
    }

    // --------------------------------------------------------------- bridge
    private class Bridge {
        @JavascriptInterface
        public void reconfigure() {
            ui.post(new Runnable() {
                @Override
                public void run() {
                    prefs.edit().clear().apply();
                    activeServer = null;
                    activeToken = null;
                    web.loadUrl("about:blank");
                    showSetup("");
                }
            });
        }

        @JavascriptInterface
        public String version() {
            return "1.0";
        }
    }

    // --------------------------------------------------------------- lifecycle
    @Override
    public void onBackPressed() {
        if (web.getVisibility() == View.VISIBLE && web.canGoBack()) {
            web.goBack();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onPause() {
        if (web != null) web.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.loadUrl("about:blank");
            web.destroy();
        }
        super.onDestroy();
    }
}
