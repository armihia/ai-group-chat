using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;

namespace Heyi;

[ComImport, Guid("EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface ITaskbarList3
{
    void HrInit();
    void AddTab(nint window);
    void DeleteTab(nint window);
    void ActivateTab(nint window);
    void SetActiveAlt(nint window);
    void MarkFullscreenWindow(nint window, int fullscreen);
    void SetProgressValue(nint window, ulong current, ulong total);
    void SetProgressState(nint window, int state);
    void RegisterTab(nint tab, nint owner);
    void UnregisterTab(nint tab);
    void SetTabOrder(nint tab, nint before);
    void SetTabActive(nint tab, nint owner, uint reserved);
    void ThumbBarAddButtons(nint window, uint count, nint buttons);
    void ThumbBarUpdateButtons(nint window, uint count, nint buttons);
    void ThumbBarSetImageList(nint window, nint images);
    void SetOverlayIcon(nint window, nint icon, [MarshalAs(UnmanagedType.LPWStr)] string description);
}

internal sealed class TaskbarBadge : IDisposable
{
    [DllImport("user32.dll")]
    private static extern bool DestroyIcon(nint handle);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int RegisterWindowMessage(string name);
    internal static readonly int ButtonCreated = RegisterWindowMessage("TaskbarButtonCreated");
    private ITaskbarList3? taskbar;
    private readonly Icon overlay = MakeIcon(null);
    internal Icon TrayIcon { get; }
    internal TaskbarBadge(Icon image) { TrayIcon = MakeIcon(image); }

    private static Icon MakeIcon(Icon? logo)
    {
        int size = logo == null ? 32 : 64;
        using var bitmap = new Bitmap(size, size);
        using var graphics = Graphics.FromImage(bitmap);
        graphics.SmoothingMode = SmoothingMode.AntiAlias;
        if (logo != null) graphics.DrawIcon(logo, new Rectangle(0, 0, 64, 64));
        int x = logo == null ? 1 : 34;
        graphics.FillEllipse(Brushes.White, x, x, 30, 30);
        using var red = new SolidBrush(Color.FromArgb(247, 22, 56));
        graphics.FillEllipse(red, x + 3, x + 3, 24, 24);
        var handle = bitmap.GetHicon();
        try { using var icon = Icon.FromHandle(handle); return (Icon)icon.Clone(); }
        finally { DestroyIcon(handle); }
    }

    internal void Set(nint window, bool visible)
    {
        try
        {
            if (taskbar == null)
            {
                var type = Type.GetTypeFromCLSID(new Guid("56FDF344-FD6D-11D0-958A-006097C9A090"));
                if (type == null) return;
                taskbar = (ITaskbarList3)Activator.CreateInstance(type)!;
                taskbar.HrInit();
            }
            taskbar.SetOverlayIcon(window, visible ? overlay.Handle : 0, visible ? "AI群有未读消息" : "");
        }
        catch (Exception ex) when (ex is COMException or InvalidCastException)
        {
            taskbar = null;
        }
    }
    public void Dispose()
    {
        overlay.Dispose(); TrayIcon.Dispose();
        if (taskbar != null) Marshal.ReleaseComObject(taskbar);
    }
}
