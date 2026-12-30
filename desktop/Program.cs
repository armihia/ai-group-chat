using System.Diagnostics;
using System.Net.Http;
using System.Net.Http.Json;
using System.Runtime.InteropServices;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace Heyi;

internal static class Program
{
    internal const string AppId = "Heyi.Local.Discussion";
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string appId);

    [STAThread]
    static void Main()
    {
        using var instance = new Mutex(true, @"Local\Heyi.Local.Discussion", out var first);
        using var activate = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\Heyi.Local.Activate");
        if (!first) { activate.Set(); return; }
        SetCurrentProcessExplicitAppUserModelID(AppId);
        ApplicationConfiguration.Initialize();
        Application.SetColorMode(SystemColorMode.System);
        var profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Heyi", "WebView2");
        using var window = new MainWindow(new Uri("http://127.0.0.1:18763/"), profile);
        using var signal = new System.Windows.Forms.Timer { Interval = 220 };
        signal.Tick += (_, _) => { if (activate.WaitOne(0)) window.Reveal(); };
        signal.Start();
        Application.Run(window);
    }
}

internal static class Linen
{
    private static Color Pick(Color light, Color dark, Color system) =>
        SystemInformation.HighContrast ? system : Application.IsDarkModeEnabled ? dark : light;
    internal static Color Paper => Pick(Color.FromArgb(251, 250, 246), Color.FromArgb(35, 37, 33), SystemColors.Window);
    internal static Color Ink => Pick(Color.FromArgb(49, 52, 47), Color.FromArgb(241, 238, 230), SystemColors.WindowText);
    internal static Color Muted => Pick(Color.FromArgb(76, 81, 73), Color.FromArgb(215, 216, 205), SystemColors.WindowText);
    internal static Color Accent => Pick(Color.FromArgb(64, 95, 76), Color.FromArgb(187, 212, 189), SystemColors.WindowText);
    internal static Color Attention => Pick(Color.FromArgb(137, 88, 62), Color.FromArgb(239, 192, 164), SystemColors.WindowText);
}

internal sealed class MainWindow : Form
{
    internal readonly WebView2 Browser = new() { Dock = DockStyle.Fill, DefaultBackgroundColor = Linen.Paper };
    private readonly Label loading = new()
    {
        Dock = DockStyle.Fill,
        TextAlign = ContentAlignment.MiddleCenter,
        Text = "正在打开 AI群…",
        ForeColor = Linen.Accent,
        BackColor = Linen.Paper
    };
    private readonly NotifyIcon tray;
    private readonly Uri home;
    private readonly string profile;
    private readonly HttpClient client;
    private readonly System.Windows.Forms.Timer timer = new() { Interval = 1200 };
    private readonly List<Popup> popups = [];
    private readonly CancellationTokenSource closed = new();
    private readonly Chime chime = new();
    private readonly HashSet<string> unread = new();
    private readonly TaskbarBadge badge;
    private readonly Icon logo;
    [DllImport("user32.dll")]
    private static extern nint GetForegroundWindow();
    private bool InFront => Visible && WindowState != FormWindowState.Minimized && GetForegroundWindow() == Handle;
    private bool quitting, polling, loaded, archiving;
    private bool exitRequested;
    private string closeMode = "tray";
    private long? cursor;
    private string room = "";
    private Alert? pending;

    public MainWindow(Uri home, string profile)
    {
        this.home = home;
        this.profile = profile;
        client = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false })
        {
            BaseAddress = home,
            Timeout = TimeSpan.FromSeconds(4)
        };
        Text = "AI群";
        var iconPath = Path.Combine(AppContext.BaseDirectory, "AI群.ico");
        logo = File.Exists(iconPath)
            ? new Icon(iconPath, 48, 48)
            : Icon.ExtractAssociatedIcon(Application.ExecutablePath) ?? SystemIcons.Application;
        Icon = logo;
        badge = new TaskbarBadge(logo);
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(780, 550);
        var area = Screen.PrimaryScreen!.WorkingArea;
        Size = new Size(Math.Min(1510 * DeviceDpi / 96, (int)(area.Width * .94)), Math.Min(980 * DeviceDpi / 96, (int)(area.Height * .94)));
        Controls.Add(Browser);
        Controls.Add(loading);
        loading.BringToFront();
        var menu = new ContextMenuStrip();
        menu.Items.Add("打开 AI群", null, (_, _) => Reveal());
        menu.Items.Add("桌面与提醒", null, (_, _) => { Reveal(); Send(new { type = "settings" }); });
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("退出 AI群", null, (_, _) => { exitRequested = true; Close(); });
        tray = new NotifyIcon { Icon = Icon, Text = "AI群", ContextMenuStrip = menu, Visible = true };
        tray.MouseClick += (_, e) => { if (e.Button == MouseButtons.Left) Reveal(); };
        timer.Tick += async (_, _) => await Poll();
        Shown += async (_, _) => await Start();
    }

    protected override void WndProc(ref Message message)
    {
        base.WndProc(ref message);
        if (message.Msg == TaskbarBadge.ButtonCreated && badge != null && !quitting)
            badge.Set(Handle, unread.Count != 0);
    }

    private void UpdateBadge()
    {
        var has = unread.Count > 0;
        Icon = tray.Icon = has ? badge.TrayIcon : logo;
        tray.Text = has ? $"AI群 · {unread.Count} 个讨论有未读消息" : "AI群";
        badge.Set(Handle, has);
        Send(new { type = "unread", rooms = unread.ToArray() });
    }

    private async Task<bool> IsRunning()
    {
        try
        {
            using var response = await client.GetAsync("/", closed.Token);
            if (!response.IsSuccessStatusCode) return false;
            var html = await response.Content.ReadAsStringAsync(closed.Token);
            if (!html.Contains("heyi-local", StringComparison.Ordinal))
                throw new InvalidOperationException("本机端口已被其他应用占用。请关闭占用 18763 端口的程序再试。");
            return true;
        }
        catch (HttpRequestException) { return false; }
    }

    private async Task EnsureService()
    {
        if (await IsRunning()) return;
        var root = Directory.GetParent(AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar))!.FullName;
        var script = Path.Combine(root, "start.py");
        if (!File.Exists(script)) throw new InvalidOperationException("找不到启动文件。请将桌面版文件夹保留在 AI群项目内。");
        var python = Environment.GetEnvironmentVariable("AI_GROUP_PYTHON")
            ?? Path.Combine(root, ".venv", "Scripts", "python.exe");
        var start = new ProcessStartInfo(File.Exists(python) ? python : "python.exe")
        {
            WorkingDirectory = root,
            UseShellExecute = false,
            CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden
        };
        foreach (var arg in new[] { "-X", "utf8", script, "--no-browser" }) start.ArgumentList.Add(arg);
        using var child = Process.Start(start) ?? throw new InvalidOperationException("无法启动本机讨论室。");
        for (var attempt = 0; attempt < 65; attempt++)
        {
            await Task.Delay(350, closed.Token);
            if (await IsRunning()) return;
            if (child.HasExited) break;
        }
        throw new InvalidOperationException("本地服务未能启动，请用「启动讨论室.cmd」查看错误。");
    }

    private async Task Start()
    {
        try
        {
            await EnsureService();
            var environment = await CoreWebView2Environment.CreateAsync(null, profile);
            await Browser.EnsureCoreWebView2Async(environment);
            Browser.ZoomFactor = Math.Clamp(Math.Min(ClientSize.Width * 96d / DeviceDpi / 1200, ClientSize.Height * 96d / DeviceDpi / 765), .8, 1);
            var web = Browser.CoreWebView2;
            web.Settings.AreHostObjectsAllowed = false;
            web.Settings.IsStatusBarEnabled = false;
            web.Settings.IsZoomControlEnabled = true;
            web.Settings.IsWebMessageEnabled = true;
            web.PermissionRequested += (_, e) => e.State = CoreWebView2PermissionState.Deny;
            web.NavigationStarting += (_, e) =>
            {
                if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out var uri) || uri.GetLeftPart(UriPartial.Authority) != home.GetLeftPart(UriPartial.Authority))
                {
                    e.Cancel = true;
                    if (e.IsUserInitiated) External(e.Uri);
                }
            };
            web.NewWindowRequested += (_, e) =>
            {
                e.Handled = true;
                if (e.IsUserInitiated) External(e.Uri);
            };
            web.DocumentTitleChanged += (_, _) => Text = web.DocumentTitle;
            web.WebMessageReceived += Message;
            web.NavigationCompleted += (_, e) =>
            {
                if (e.IsSuccess)
                {
                    loaded = true;
                    loading.Hide();
                    if (Visible) Browser.Focus();
                    Send(new { type = "unread", rooms = unread.ToArray() });
                    if (pending != null) OpenAlert(pending);
                }
                else if (!loaded) loading.Text = "AI群加载失败，按 F5 重试。";
            };
            await Poll();
            timer.Start();
            web.Navigate(home.AbsoluteUri);
        }
        catch (Exception ex) when (!quitting)
        {
            MessageBox.Show(this, ex.Message, "AI群启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Quit();
        }
        catch (Exception) when (quitting) { }
    }

    private static void External(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || uri.Scheme is not ("http" or "https")) return;
        try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); }
        catch (System.ComponentModel.Win32Exception) { }
    }

    private void Message(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (!Uri.TryCreate(e.Source, UriKind.Absolute, out var origin) || origin.GetLeftPart(UriPartial.Path) != home.AbsoluteUri) return;
        try
        {
            using var json = JsonDocument.Parse(e.WebMessageAsJson);
            var value = json.RootElement;
            if (value.ValueKind != JsonValueKind.Object || !value.TryGetProperty("type", out var op)) return;
            switch (op.GetString())
            {
                case "room":
                    if (value.TryGetProperty("room", out var rid)) room = rid.GetString() ?? "";
                    if (InFront && unread.Remove(room)) UpdateBadge();
                    break;
                case "test":
                    bool popup = value.TryGetProperty("popup", out var p) && p.ValueKind == JsonValueKind.True;
                    bool sound = value.TryGetProperty("sound", out var s) && s.ValueKind == JsonValueKind.True;
                    Notify(new Alert(0, room, "decision", "AI群提醒测试", 0, "点击这里回到讨论室", "AI群"), popup, sound);
                    break;
                case "closeMode":
                    if (value.TryGetProperty("mode", out var mode) && mode.GetString() is "tray" or "taskbar" or "exit")
                        closeMode = mode.GetString()!;
                    break;
                case "shutdown":
                    Quit();
                    break;
            }
        }
        catch (JsonException) { }
        catch (InvalidOperationException) { }
    }

    private void Send(object data)
    {
        if (loaded && !quitting) Browser.CoreWebView2.PostWebMessageAsJson(JsonSerializer.Serialize(data));
    }

    private async Task Poll()
    {
        if (polling || quitting) return;
        polling = true;
        try
        {
            var path = "api/notifications" + (cursor.HasValue ? "?after=" + cursor.Value : "");
            var result = await client.GetFromJsonAsync<AlertBatch>(path, closed.Token);
            if (result == null || quitting) return;
            cursor = result.Cursor;
            bool changed = InFront && unread.Remove(room);
            if (!result.Settings.Badge && unread.Count > 0) { unread.Clear(); changed = true; }
            foreach (var alert in result.Events)
            {
                bool viewing = InFront && room == alert.Room;
                if (!viewing && result.Settings.Badge) changed |= unread.Add(alert.Room);
                if (viewing && result.Settings.Background) continue;
                Notify(alert, result.Settings.Popup && alert.Popup && alert.Kind != "answer", result.Settings.Sound && alert.Sound);
            }
            if (changed) UpdateBadge();
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException or JsonException or ObjectDisposedException)
        {
            // 服务重启时保留最近的消息位置。
        }
        finally { polling = false; }
    }

    private void Notify(Alert alert, bool show, bool sound)
    {
        if (sound) chime.Play(alert.Kind);
        if (!show) return;
        if (popups.Count == 3) popups[0].Close();
        var popup = new Popup(alert, logo, () => OpenAlert(alert));
        popups.Add(popup);
        popup.FormClosed += (_, _) => { popups.Remove(popup); StackPopups(); };
        StackPopups();
        popup.Show();
    }

    private void StackPopups()
    {
        var bounds = Screen.FromControl(this).WorkingArea;
        var y = bounds.Bottom - 15;
        foreach (var popup in popups.AsEnumerable().Reverse())
        {
            y -= popup.Height;
            popup.Location = new Point(bounds.Right - popup.Width - 15, y);
            y -= 10;
        }
    }

    private void OpenAlert(Alert alert)
    {
        Reveal();
        if (!loaded) { pending = alert; return; }
        pending = null;
        if (unread.Remove(alert.Room)) UpdateBadge();
        Send(new { type = "open", room = alert.Room, id = alert.Id, task = alert.Task, kind = alert.Kind });
    }

    internal void Reveal()
    {
        if (quitting || IsDisposed) return;
        if (!Visible) Show();
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Activate(); Browser.Focus();
    }

    private void Quit() { quitting = true; Close(); }

    private async Task ArchiveTemporaryRooms()
    {
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(2));
            using var request = new HttpRequestMessage(HttpMethod.Post, "api/desktop/exit");
            request.Headers.Add("X-Heyi", "local");
            request.Content = JsonContent.Create(new { unread = unread.ToArray() });
            using var response = await client.SendAsync(request, timeout.Token);
        }
        catch (Exception error) when (error is HttpRequestException or OperationCanceledException or ObjectDisposedException)
        {
            // 后台不可用时不阻止退出，讨论仍保留在原列表。
        }
        finally
        {
            if (!IsDisposed && IsHandleCreated) BeginInvoke(() => { archiving = false; Close(); });
        }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        base.OnFormClosing(e);
        if (e.Cancel) return;
        if (e.CloseReason == CloseReason.UserClosing)
        {
            if (archiving) { e.Cancel = true; return; }
            // 收起窗口时保留原页面、未读状态和提醒轮询。只有真正退出才归档。
            if (!quitting && !exitRequested && closeMode != "exit")
            {
                e.Cancel = true;
                if (closeMode == "taskbar") WindowState = FormWindowState.Minimized;
                else Hide();
                return;
            }
            if (loaded && !quitting)
            {
                e.Cancel = true;
                archiving = quitting = true;
                timer.Stop();
                Hide();
                _ = ArchiveTemporaryRooms();
                return;
            }
        }
        quitting = true;
        timer.Stop(); timer.Dispose(); closed.Cancel();
        foreach (var popup in popups.ToArray()) popup.Close();
        tray.Visible = false; tray.ContextMenuStrip?.Dispose(); tray.Dispose();
        badge.Dispose(); chime.Dispose(); client.Dispose();
    }
}
