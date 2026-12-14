using System.Diagnostics;
using System.Drawing;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace HonTex;

internal static class Program
{
    private const string AppUserModelId = "IvanCuyler.HonTex.Studio";
    private const string BaseUrl = "http://127.0.0.1:8787";

    [DllImport("shell32.dll", SetLastError = true)]
    private static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string appId);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr FindWindow(string? lpClassName, string lpWindowName);

    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hWnd);

    [STAThread]
    private static void Main()
    {
        try { SetCurrentProcessExplicitAppUserModelID(AppUserModelId); } catch { }

        ApplicationConfiguration.Initialize();

        using var singleInstance = new Mutex(true, "Local\\HonTexNativeStudioWindow", out bool createdNew);
        if (!createdNew)
        {
            var existing = FindWindow(null, "HonTex — Local LaTeX Studio");
            if (existing != IntPtr.Zero)
            {
                ShowWindow(existing, 9); // SW_RESTORE
                SetForegroundWindow(existing);
                return;
            }
        }

        string rootDir = ResolveHonTexRoot();
        string serverPy = Path.Combine(rootDir, "app", "server.py");
        if (!File.Exists(serverPy))
        {
            MessageBox.Show($"Could not locate HonTex backend at:\n{serverPy}", "HonTex", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }

        bool startedBackend = EnsureBackendRunning(rootDir, serverPy);
        Application.Run(new HonTexMainForm(rootDir, BaseUrl, startedBackend));
    }

    private static string ResolveHonTexRoot()
    {
        string dir = AppContext.BaseDirectory;
        for (int i = 0; i < 6; i++)
        {
            if (File.Exists(Path.Combine(dir, "app", "server.py")))
                return dir;
            var parent = Directory.GetParent(dir);
            if (parent == null) break;
            dir = parent.FullName;
        }
        return AppContext.BaseDirectory;
    }

    private static string ComputeBackendCodeHash(string rootDir)
    {
        try
        {
            using var inc = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            string pkgDir = Path.Combine(rootDir, "app", "hontex");
            if (Directory.Exists(pkgDir))
            {
                var pyFiles = Directory.GetFiles(pkgDir, "*.py")
                    .OrderBy(p => Path.GetFileName(p), StringComparer.Ordinal);
                foreach (var fp in pyFiles)
                    inc.AppendData(File.ReadAllBytes(fp));
            }
            string serverPy = Path.Combine(rootDir, "app", "server.py");
            if (File.Exists(serverPy))
                inc.AppendData(File.ReadAllBytes(serverPy));
            return Convert.ToHexString(inc.GetHashAndReset()).ToLowerInvariant()[..16];
        }
        catch
        {
            return "";
        }
    }

    private static bool EnsureBackendRunning(string rootDir, string serverPy)
    {
        string expectedHash = ComputeBackendCodeHash(rootDir);
        using var http = new HttpClient { Timeout = TimeSpan.FromMilliseconds(900) };
        http.DefaultRequestHeaders.Add("X-HonTex-Requested-With", "1");

        try
        {
            var json = http.GetStringAsync(BaseUrl + "/health").GetAwaiter().GetResult();
            using var doc = JsonDocument.Parse(json);
            if (doc.RootElement.TryGetProperty("app", out var appProp) && appProp.GetString() == "hontex")
            {
                string runningHash = doc.RootElement.TryGetProperty("codeHash", out var hProp) ? (hProp.GetString() ?? "") : "";
                if (!string.IsNullOrEmpty(expectedHash) && runningHash == expectedHash)
                {
                    return false; // Already running the exact current build
                }
                // Stale server from an older build — gracefully shut it down so we start fresh!
                try
                {
                    http.PostAsync(BaseUrl + "/api/shutdown", new StringContent("{}")).GetAwaiter().GetResult();
                    Thread.Sleep(450);
                }
                catch { }
            }
        }
        catch { }

        string? pyExe = FindPythonExe(rootDir);
        if (string.IsNullOrEmpty(pyExe))
        {
            MessageBox.Show("Python 3.8+ was not found on this PC. Install Python from https://python.org and relaunch HonTex.", "HonTex", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return false;
        }

        var psi = new ProcessStartInfo
        {
            FileName = pyExe,
            Arguments = $"\"{serverPy}\" --port 8787",
            WorkingDirectory = rootDir,
            UseShellExecute = false,
            CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden,
        };
        Process.Start(psi);

        var sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < 9000)
        {
            try
            {
                var r = http.GetAsync(BaseUrl + "/health").GetAwaiter().GetResult();
                if (r.IsSuccessStatusCode) return true;
            }
            catch { }
            Thread.Sleep(120);
        }
        return true;
    }

    private static string? FindPythonExe(string rootDir)
    {
        string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string[] candidates =
        {
            Path.Combine(rootDir, "python", "pythonw.exe"),
            Path.Combine(rootDir, "python", "python.exe"),
            @"C:\Python312\pythonw.exe",
            @"C:\Python313\pythonw.exe",
            @"C:\Python311\pythonw.exe",
            Path.Combine(localApp, @"Programs\Python\Python312\pythonw.exe"),
            Path.Combine(localApp, @"Programs\Python\Python313\pythonw.exe"),
            Path.Combine(localApp, @"Programs\Python\Python311\pythonw.exe"),
        };
        foreach (var c in candidates)
            if (File.Exists(c)) return c;

        foreach (var cmd in new[] { "pythonw.exe", "python.exe" })
        {
            try
            {
                var p = Process.Start(new ProcessStartInfo
                {
                    FileName = "where.exe",
                    Arguments = cmd,
                    RedirectStandardOutput = true,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                });
                string? line = p?.StandardOutput.ReadLine()?.Trim();
                p?.WaitForExit(1500);
                if (!string.IsNullOrEmpty(line) && File.Exists(line)) return line;
            }
            catch { }
        }
        return null;
    }
}

internal sealed class HonTexMainForm : Form
{
    private readonly WebView2 _webView;
    private readonly string _url;
    private readonly bool _ownsBackend;
    private readonly string _icoPath;

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    [DllImport("user32.dll")]
    private static extern int GetSystemMetrics(int nIndex);

    [DllImport("user32.dll", CharSet = CharSet.Auto)]
    private static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

    private Icon? _bigIcon;
    private Icon? _smallIcon;

    public HonTexMainForm(string rootDir, string url, bool ownsBackend)
    {
        _url = url;
        _ownsBackend = ownsBackend;
        _icoPath = Path.Combine(rootDir, "app", "assets", "hontex.ico");

        Text = "HonTex — Local LaTeX Studio";
        Width = 1460;
        Height = 930;
        MinimumSize = new Size(920, 620);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(17, 17, 18); // Matches #111112 macOS Graphite (zero white flash)

        try
        {
            if (File.Exists(_icoPath))
            {
                int bigSz = Math.Max(32, GetSystemMetrics(11));   // SM_CXICON (exact DPI taskbar size)
                int smSz  = Math.Max(16, GetSystemMetrics(49));   // SM_CXSMICON (exact DPI caption size)
                _bigIcon = new Icon(_icoPath, bigSz, bigSz);
                _smallIcon = new Icon(_icoPath, smSz, smSz);
                Icon = _bigIcon;
            }
            else if (!string.IsNullOrEmpty(Environment.ProcessPath))
            {
                Icon = Icon.ExtractAssociatedIcon(Environment.ProcessPath);
            }
        }
        catch { }

        _webView = new WebView2
        {
            Dock = DockStyle.Fill,
            DefaultBackgroundColor = Color.FromArgb(17, 17, 18),
        };
        Controls.Add(_webView);

        Load += OnFormLoad;
        FormClosed += OnFormClosed;
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        ApplyNativeTitleBarTheme("dark");
        try
        {
            if (_bigIcon != null) SendMessage(Handle, 0x0080, (IntPtr)1, _bigIcon.Handle);   // WM_SETICON ICON_BIG
            if (_smallIcon != null) SendMessage(Handle, 0x0080, (IntPtr)0, _smallIcon.Handle); // WM_SETICON ICON_SMALL
        }
        catch { }
    }

    private void ApplyNativeTitleBarTheme(string theme)
    {
        try
        {
            int dark = theme == "light" ? 0 : 1;
            DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int)); // DWMWA_USE_IMMERSIVE_DARK_MODE
            int captionColor = theme switch
            {
                "light" => 0x00F6F4F3,    // #F3F4F6 Light topbar (BGR)
                "midnight" => 0x00121010, // #101012 Obsidian topbar (BGR)
                _ => 0x00181616,          // #161618 Graphite topbar (BGR)
            };
            DwmSetWindowAttribute(Handle, 35, ref captionColor, sizeof(int)); // DWMWA_CAPTION_COLOR
            int textColor = theme == "light" ? 0x001B1818 : 0x00F7F5F5;
            DwmSetWindowAttribute(Handle, 36, ref textColor, sizeof(int)); // DWMWA_TEXT_COLOR
            int borderColor = theme == "light" ? 0x00D8D6D4 : 0x00262424;
            DwmSetWindowAttribute(Handle, 34, ref borderColor, sizeof(int)); // DWMWA_BORDER_COLOR
            // Force immediate non-client titlebar repaint
            SetWindowPos(Handle, IntPtr.Zero, 0, 0, 0, 0, 0x0027); // SWP_NOMOVE|SWP_NOSIZE|SWP_NOZORDER|SWP_FRAMECHANGED
            var bg = theme switch
            {
                "light" => Color.FromArgb(231, 233, 238),
                "midnight" => Color.FromArgb(9, 9, 10),
                _ => Color.FromArgb(17, 17, 18),
            };
            BackColor = bg;
            if (_webView != null) _webView.DefaultBackgroundColor = bg;
        }
        catch { }
    }

    private async void OnFormLoad(object? sender, EventArgs e)
    {
        try
        {
            string userDataDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "HonTex",
                "WebView2"
            );
            Directory.CreateDirectory(userDataDir);
            var env = await CoreWebView2Environment.CreateAsync(null, userDataDir);
            await _webView.EnsureCoreWebView2Async(env);

            _webView.CoreWebView2.Settings.AreDefaultContextMenusEnabled = true;
            _webView.CoreWebView2.Settings.AreDevToolsEnabled = true;
            _webView.CoreWebView2.Settings.IsStatusBarEnabled = false;
            _webView.CoreWebView2.Settings.IsZoomControlEnabled = false;

            // Keep top-level WebView2 navigation strictly pinned to local HonTex server
            _webView.CoreWebView2.NavigationStarting += (_, args) =>
            {
                if (Uri.TryCreate(args.Uri, UriKind.Absolute, out var navUri))
                {
                    bool isLocalHonTex = navUri.Scheme == Uri.UriSchemeHttp
                        && (navUri.Host == "127.0.0.1" || navUri.Host == "localhost")
                        && navUri.Port == 8787;
                    if (!isLocalHonTex && navUri.Scheme != "about")
                    {
                        args.Cancel = true;
                        if (navUri.Scheme == Uri.UriSchemeHttp || navUri.Scheme == Uri.UriSchemeHttps)
                        {
                            try { Process.Start(new ProcessStartInfo(navUri.AbsoluteUri) { UseShellExecute = true }); } catch { }
                        }
                    }
                }
            };

            // Open safe external http(s) URLs (Google Sign-In, GitHub Issues, Native PDF new tab) in system browser
            _webView.CoreWebView2.NewWindowRequested += (_, args) =>
            {
                args.Handled = true;
                if (Uri.TryCreate(args.Uri, UriKind.Absolute, out var extUri)
                    && (extUri.Scheme == Uri.UriSchemeHttp || extUri.Scheme == Uri.UriSchemeHttps))
                {
                    try { Process.Start(new ProcessStartInfo(extUri.AbsoluteUri) { UseShellExecute = true }); } catch { }
                }
            };

            _webView.CoreWebView2.WebMessageReceived += (_, args) =>
            {
                try
                {
                    using var doc = JsonDocument.Parse(args.TryGetWebMessageAsString());
                    if (doc.RootElement.TryGetProperty("type", out var tp) && tp.GetString() == "theme")
                    {
                        string theme = doc.RootElement.TryGetProperty("theme", out var th) ? (th.GetString() ?? "dark") : "dark";
                        BeginInvoke(() => ApplyNativeTitleBarTheme(theme));
                    }
                }
                catch { }
            };

            _webView.CoreWebView2.Navigate(_url);
        }
        catch (Exception ex)
        {
            // Fallback to default browser if WebView2 fails for any reason
            try { Process.Start(new ProcessStartInfo(_url) { UseShellExecute = true }); } catch { }
            MessageBox.Show($"WebView2 could not initialize ({ex.Message}). Opened HonTex in your default browser instead.", "HonTex", MessageBoxButtons.OK, MessageBoxIcon.Information);
            Close();
        }
    }

    private void OnFormClosed(object? sender, FormClosedEventArgs e)
    {
        if (!_ownsBackend) return;
        try
        {
            using var http = new HttpClient { Timeout = TimeSpan.FromMilliseconds(800) };
            http.DefaultRequestHeaders.Add("X-HonTex-Requested-With", "1");
            http.PostAsync(_url + "/api/shutdown", new StringContent("{}")).GetAwaiter().GetResult();
        }
        catch { }
    }
}
