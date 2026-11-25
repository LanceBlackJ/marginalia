package app.marginalia.mobile;

import android.Manifest;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.ComponentActivity;
import androidx.annotation.NonNull;
import androidx.camera.core.CameraSelector;
import androidx.camera.core.ImageAnalysis;
import androidx.camera.core.ImageProxy;
import androidx.camera.core.Preview;
import androidx.camera.lifecycle.ProcessCameraProvider;
import androidx.camera.view.PreviewView;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;

import com.google.common.util.concurrent.ListenableFuture;
import com.google.mlkit.vision.barcode.BarcodeScanner;
import com.google.mlkit.vision.barcode.BarcodeScanning;
import com.google.mlkit.vision.barcode.common.Barcode;
import com.google.mlkit.vision.common.InputImage;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends ComponentActivity {
    private static final int CAMERA_REQUEST = 42;
    private static final long CONNECT_TIMEOUT_MS = 12000L;
    private static final String PREFS = "marginalia_mobile";
    private static final String SERVER_KEY = "server_url";
    private static final int BLACK = Color.rgb(20, 20, 20);
    private static final int MUTED = Color.rgb(95, 95, 95);

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;
    private WebView webView;
    private ExecutorService cameraExecutor;
    private BarcodeScanner barcodeScanner;
    private ProcessCameraProvider cameraProvider;
    private boolean scanning;
    private boolean scanResultDelivered;
    private String currentServer = "";

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        getWindow().setStatusBarColor(Color.WHITE);
        getWindow().setNavigationBarColor(Color.WHITE);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String saved = prefs.getString(SERVER_KEY, "");
        if (saved == null || saved.trim().isEmpty()) showConnectPage("", "");
        else loadReader(saved);
    }

    private int dp(float value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    private TextView text(String value, float size, int color) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        return view;
    }

    private GradientDrawable rounded(int fill, int stroke, float radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(fill);
        drawable.setCornerRadius(dp(radius));
        if (stroke != 0) drawable.setStroke(dp(1), stroke);
        return drawable;
    }

    private Button button(String label) {
        Button button = new Button(this);
        button.setText(label);
        button.setTextColor(Color.WHITE);
        button.setTextSize(14);
        button.setAllCaps(false);
        button.setGravity(Gravity.CENTER);
        button.setPadding(dp(12), 0, dp(12), 0);
        button.setBackground(rounded(BLACK, 0, 10));
        return button;
    }

    private Button quietButton(String label) {
        Button button = new Button(this);
        button.setText(label);
        button.setTextColor(BLACK);
        button.setTextSize(13);
        button.setAllCaps(false);
        button.setGravity(Gravity.CENTER);
        button.setBackground(rounded(Color.WHITE, Color.rgb(215, 215, 215), 9));
        return button;
    }

    private void applyInsets(View root) {
        final int left = root.getPaddingLeft();
        final int top = root.getPaddingTop();
        final int right = root.getPaddingRight();
        final int bottom = root.getPaddingBottom();
        ViewCompat.setOnApplyWindowInsetsListener(root, (view, insets) -> {
            Insets bars = insets.getInsets(WindowInsetsCompat.Type.systemBars());
            view.setPadding(left + bars.left, top + bars.top, right + bars.right, bottom + bars.bottom);
            return insets;
        });
        ViewCompat.requestApplyInsets(root);
    }

    private LinearLayout pageColumn() {
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(24), dp(28), dp(24), dp(28));
        column.setBackgroundColor(Color.WHITE);
        return column;
    }

    private void showConnectPage(String initialValue, String errorMessage) {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.WHITE);
        applyInsets(root);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout content = pageColumn();
        content.setGravity(Gravity.CENTER_HORIZONTAL);
        scroll.addView(content, new ScrollView.LayoutParams(-1, -2));
        root.addView(scroll, new FrameLayout.LayoutParams(-1, -1));

        TextView brand = text("Marginalia", 30, Color.BLACK);
        brand.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        content.addView(brand, new LinearLayout.LayoutParams(-1, -2));

        TextView eyebrow = text("局域网阅读客户端", 13, MUTED);
        eyebrow.setPadding(0, dp(10), 0, 0);
        content.addView(eyebrow, new LinearLayout.LayoutParams(-1, -2));

        TextView title = text("连接电脑端", 25, Color.BLACK);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        title.setPadding(0, dp(40), 0, dp(8));
        content.addView(title, new LinearLayout.LayoutParams(-1, -2));

        TextView desc = text("手机和电脑连接同一个局域网。输入电脑端地址，或扫描电脑设置页显示的二维码。", 15, MUTED);
        desc.setLineSpacing(0, 1.25f);
        content.addView(desc, new LinearLayout.LayoutParams(-1, -2));

        EditText address = new EditText(this);
        address.setSingleLine(true);
        address.setHint("例如 192.168.1.20:8765");
        address.setText(initialValue == null ? "" : initialValue);
        address.setTextSize(16);
        address.setTextColor(BLACK);
        address.setHintTextColor(Color.rgb(155, 155, 155));
        address.setPadding(dp(14), 0, dp(14), 0);
        address.setBackground(rounded(Color.WHITE, Color.rgb(205, 205, 205), 10));
        LinearLayout.LayoutParams inputParams = new LinearLayout.LayoutParams(-1, dp(54));
        inputParams.topMargin = dp(24);
        content.addView(address, inputParams);

        if (errorMessage != null && !errorMessage.isEmpty()) {
            TextView error = text(errorMessage, 13, Color.rgb(170, 35, 35));
            error.setPadding(0, dp(9), 0, 0);
            content.addView(error, new LinearLayout.LayoutParams(-1, -2));
        }

        Button connect = button("连接");
        LinearLayout.LayoutParams connectParams = new LinearLayout.LayoutParams(-1, dp(50));
        connectParams.topMargin = dp(14);
        content.addView(connect, connectParams);

        Button scan = quietButton("扫描电脑二维码");
        LinearLayout.LayoutParams scanParams = new LinearLayout.LayoutParams(-1, dp(48));
        scanParams.topMargin = dp(8);
        content.addView(scan, scanParams);

        LinearLayout tips = new LinearLayout(this);
        tips.setOrientation(LinearLayout.VERTICAL);
        tips.setPadding(dp(16), dp(14), dp(16), dp(14));
        tips.setBackground(rounded(Color.rgb(247, 247, 247), 0, 12));
        TextView tipTitle = text("手机端适合做什么？", 14, BLACK);
        tipTitle.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        tips.addView(tipTitle);
        TextView tipBody = text("专注阅读论文、查看翻译和公式、浏览参考文献、记录笔记。解析和数据仍由电脑端完成。", 13, MUTED);
        tipBody.setLineSpacing(0, 1.2f);
        LinearLayout.LayoutParams tipBodyParams = new LinearLayout.LayoutParams(-1, -2);
        tipBodyParams.topMargin = dp(6);
        tips.addView(tipBody, tipBodyParams);
        LinearLayout.LayoutParams tipsParams = new LinearLayout.LayoutParams(-1, -2);
        tipsParams.topMargin = dp(24);
        content.addView(tips, tipsParams);

        connect.setOnClickListener(v -> connect(address.getText().toString()));
        scan.setOnClickListener(v -> requestScanner());
        setContentView(root);
    }

    private void connect(String raw) {
        String url = normalize(raw);
        if (url == null) {
            showConnectPage(raw, "地址格式不正确，请输入电脑 IP 和端口。");
            return;
        }
        prefs.edit().putString(SERVER_KEY, url).apply();
        loadReader(url);
    }

    private String normalize(String raw) {
        String value = raw == null ? "" : raw.trim();
        if (value.isEmpty()) return null;
        if (value.startsWith("marginalia://")) {
            Uri payload = Uri.parse(value);
            String server = payload.getQueryParameter("server");
            if (server == null) server = payload.getQueryParameter("url");
            if (server == null || server.trim().isEmpty()) return null;
            value = server.trim();
        }
        if (!value.matches("^[a-zA-Z][a-zA-Z0-9+.-]*://.*$")) value = "http://" + value;
        Uri uri = Uri.parse(value);
        String scheme = uri.getScheme();
        if (!("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme)) || uri.getHost() == null) return null;
        String authority = uri.getScheme() + "://" + uri.getAuthority();
        return authority.replaceAll("/+$", "");
    }

    private void loadReader(String server) {
        currentServer = server;
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.WHITE);
        applyInsets(root);

        LinearLayout shell = new LinearLayout(this);
        shell.setOrientation(LinearLayout.VERTICAL);
        shell.setBackgroundColor(Color.WHITE);
        root.addView(shell, new FrameLayout.LayoutParams(-1, -1));

        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(16), dp(4), dp(10), dp(4));
        bar.setBackgroundColor(Color.WHITE);
        TextView title = text("Marginalia", 19, Color.BLACK);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        bar.addView(title, new LinearLayout.LayoutParams(0, dp(48), 1));
        Button refresh = quietButton("刷新");
        Button change = quietButton("切换电脑");
        bar.addView(refresh, new LinearLayout.LayoutParams(dp(68), dp(42)));
        LinearLayout.LayoutParams changeParams = new LinearLayout.LayoutParams(dp(92), dp(42));
        changeParams.leftMargin = dp(6);
        bar.addView(change, changeParams);
        shell.addView(bar, new LinearLayout.LayoutParams(-1, dp(56)));

        FrameLayout content = new FrameLayout(this);
        shell.addView(content, new LinearLayout.LayoutParams(-1, 0, 1));

        WebView reader = new WebView(this);
        webView = reader;
        reader.setBackgroundColor(Color.WHITE);
        WebSettings settings = reader.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setSupportZoom(false);
        settings.setUseWideViewPort(false);
        settings.setLoadWithOverviewMode(false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMediaPlaybackRequiresUserGesture(true);
        settings.setUserAgentString(settings.getUserAgentString() + " MarginaliaMobile/0.2");
        content.addView(reader, new FrameLayout.LayoutParams(-1, -1));

        LinearLayout state = new LinearLayout(this);
        state.setOrientation(LinearLayout.VERTICAL);
        state.setGravity(Gravity.CENTER_HORIZONTAL);
        state.setPadding(dp(30), dp(24), dp(30), dp(24));
        state.setBackgroundColor(Color.WHITE);
        TextView stateTitle = text("正在连接电脑端…", 18, BLACK);
        stateTitle.setGravity(Gravity.CENTER);
        state.addView(stateTitle, new LinearLayout.LayoutParams(-1, -2));
        TextView stateDetail = text(server, 13, MUTED);
        stateDetail.setGravity(Gravity.CENTER);
        stateDetail.setPadding(0, dp(10), 0, dp(18));
        state.addView(stateDetail, new LinearLayout.LayoutParams(-1, -2));
        Button retry = button("重新连接");
        retry.setVisibility(View.GONE);
        state.addView(retry, new LinearLayout.LayoutParams(-1, dp(48)));
        Button changeButton = quietButton("更换电脑");
        changeButton.setVisibility(View.GONE);
        LinearLayout.LayoutParams changeButtonParams = new LinearLayout.LayoutParams(-1, dp(46));
        changeButtonParams.topMargin = dp(8);
        state.addView(changeButton, changeButtonParams);
        content.addView(state, new FrameLayout.LayoutParams(-1, -1));
        reader.setVisibility(View.INVISIBLE);

        Runnable timeout = () -> showReaderError(state, stateTitle, stateDetail, retry, changeButton, server);
        refresh.setOnClickListener(v -> {
            reader.setVisibility(View.INVISIBLE);
            state.setVisibility(View.VISIBLE);
            stateTitle.setText("正在刷新…");
            stateDetail.setText(server);
            retry.setVisibility(View.GONE);
            changeButton.setVisibility(View.GONE);
            mainHandler.removeCallbacks(timeout);
            mainHandler.postDelayed(timeout, CONNECT_TIMEOUT_MS);
            reader.reload();
        });
        change.setOnClickListener(v -> showConnectPage(server, ""));
        retry.setOnClickListener(v -> {
            reader.setVisibility(View.INVISIBLE);
            state.setVisibility(View.VISIBLE);
            stateTitle.setText("正在连接电脑端…");
            stateDetail.setText(server);
            retry.setVisibility(View.GONE);
            changeButton.setVisibility(View.GONE);
            mainHandler.removeCallbacks(timeout);
            mainHandler.postDelayed(timeout, CONNECT_TIMEOUT_MS);
            reader.reload();
        });
        changeButton.setOnClickListener(v -> showConnectPage(server, ""));

        reader.setWebChromeClient(new WebChromeClient());
        reader.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri target = request.getUrl();
                if (isSameServer(target)) return false;
                String scheme = target.getScheme();
                if ("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme)
                        || "mailto".equalsIgnoreCase(scheme) || "tel".equalsIgnoreCase(scheme)) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, target)); } catch (Exception ignored) { }
                    return true;
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (!isSameServer(Uri.parse(url))) return;
                mainHandler.removeCallbacks(timeout);
                reader.setVisibility(View.VISIBLE);
                state.setVisibility(View.GONE);
                view.evaluateJavascript("document.documentElement.style.overflowX='hidden';", null);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, android.webkit.WebResourceError error) {
                if (!request.isForMainFrame()) return;
                showReaderError(state, stateTitle, stateDetail, retry, changeButton, server);
            }

            @Override
            public void onReceivedHttpError(WebView view, WebResourceRequest request, android.webkit.WebResourceResponse response) {
                if (request.isForMainFrame() && response.getStatusCode() >= 400) {
                    showReaderError(state, stateTitle, stateDetail, retry, changeButton, server);
                }
            }
        });

        setContentView(root);
        mainHandler.postDelayed(timeout, CONNECT_TIMEOUT_MS);
        reader.loadUrl(server + "/?mobile=1#/library");
    }

    private boolean isSameServer(Uri target) {
        Uri base = Uri.parse(currentServer);
        return target != null && base.getHost() != null && base.getHost().equalsIgnoreCase(target.getHost())
                && base.getPort() == target.getPort()
                && base.getScheme() != null && base.getScheme().equalsIgnoreCase(target.getScheme());
    }

    private void showReaderError(LinearLayout state, TextView title, TextView detail, Button retry, Button change, String server) {
        mainHandler.removeCallbacksAndMessages(null);
        if (webView != null) webView.setVisibility(View.INVISIBLE);
        state.setVisibility(View.VISIBLE);
        title.setText("电脑端暂时无法访问");
        detail.setText("请确认电脑端已启动，并且手机和电脑连接同一个局域网。\n" + server);
        retry.setVisibility(View.VISIBLE);
        change.setVisibility(View.VISIBLE);
    }

    private void requestScanner() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this, new String[]{Manifest.permission.CAMERA}, CAMERA_REQUEST);
            return;
        }
        showScanner();
    }

    @Override
    public void onRequestPermissionsResult(int request, @NonNull String[] permissions, @NonNull int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == CAMERA_REQUEST && results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) showScanner();
        else Toast.makeText(this, "需要相机权限才能扫描二维码", Toast.LENGTH_LONG).show();
    }

    private void showScanner() {
        scanning = true;
        scanResultDelivered = false;
        cameraExecutor = Executors.newSingleThreadExecutor();
        barcodeScanner = BarcodeScanning.getClient();
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        applyInsets(root);
        PreviewView preview = new PreviewView(this);
        root.addView(preview, new FrameLayout.LayoutParams(-1, -1));
        TextView guide = text("将电脑端二维码放入框内", 16, Color.WHITE);
        guide.setGravity(Gravity.CENTER);
        guide.setBackgroundColor(0x66000000);
        FrameLayout.LayoutParams guideParams = new FrameLayout.LayoutParams(-1, dp(58), Gravity.TOP);
        guideParams.topMargin = dp(18);
        root.addView(guide, guideParams);
        Button close = button("取消");
        FrameLayout.LayoutParams closeParams = new FrameLayout.LayoutParams(dp(110), dp(48), Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        closeParams.bottomMargin = dp(24);
        root.addView(close, closeParams);
        close.setOnClickListener(v -> stopScanner(true));
        setContentView(root);

        ListenableFuture<ProcessCameraProvider> future = ProcessCameraProvider.getInstance(this);
        future.addListener(() -> {
            try {
                cameraProvider = future.get();
                Preview cameraPreview = new Preview.Builder().build();
                cameraPreview.setSurfaceProvider(preview.getSurfaceProvider());
                ImageAnalysis analysis = new ImageAnalysis.Builder()
                        .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST).build();
                analysis.setAnalyzer(cameraExecutor, this::analyze);
                cameraProvider.unbindAll();
                cameraProvider.bindToLifecycle(this, CameraSelector.DEFAULT_BACK_CAMERA, cameraPreview, analysis);
            } catch (Exception ignored) {
                Toast.makeText(this, "无法启动相机", Toast.LENGTH_LONG).show();
                stopScanner(true);
            }
        }, ContextCompat.getMainExecutor(this));
    }

    private void analyze(ImageProxy proxy) {
        if (!scanning || proxy.getImage() == null || barcodeScanner == null) {
            proxy.close();
            return;
        }
        InputImage image = InputImage.fromMediaImage(proxy.getImage(), proxy.getImageInfo().getRotationDegrees());
        barcodeScanner.process(image)
                .addOnSuccessListener(codes -> {
                    if (!scanning || scanResultDelivered) return;
                    for (Barcode code : codes) {
                        String raw = code.getRawValue();
                        String url = normalize(raw);
                        if (url != null) {
                            scanResultDelivered = true;
                            runOnUiThread(() -> {
                                releaseScannerResources();
                                connect(url);
                            });
                            break;
                        }
                    }
                })
                .addOnCompleteListener(done -> proxy.close());
    }

    private void releaseScannerResources() {
        scanning = false;
        if (cameraProvider != null) {
            cameraProvider.unbindAll();
            cameraProvider = null;
        }
        if (cameraExecutor != null) {
            cameraExecutor.shutdownNow();
            cameraExecutor = null;
        }
        if (barcodeScanner != null) {
            barcodeScanner.close();
            barcodeScanner = null;
        }
    }

    private void stopScanner(boolean restore) {
        releaseScannerResources();
        if (!restore) return;
        String saved = prefs.getString(SERVER_KEY, "");
        if (saved == null || saved.isEmpty()) showConnectPage("", "");
        else loadReader(saved);
    }

    @Override
    public void onBackPressed() {
        if (scanning) {
            stopScanner(true);
            return;
        }
        if (webView != null && webView.canGoBack()) webView.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        mainHandler.removeCallbacksAndMessages(null);
        releaseScannerResources();
        if (webView != null) {
            webView.stopLoading();
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }
}
