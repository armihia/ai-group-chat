using System.Media;
using System.Text;

namespace Heyi;

internal sealed record Alert(long Id, string Room, string Kind, string Title, long Task, string Body, string RoomName, bool Popup = true, bool Sound = true);
internal sealed record Options(bool Popup, bool Sound, bool Background, bool Badge);
internal sealed record AlertBatch(long Cursor, Options Settings, List<Alert> Events);

internal sealed class Popup : Form
{
    private readonly System.Windows.Forms.Timer lifetime = new();
    protected override bool ShowWithoutActivation => true;
    protected override CreateParams CreateParams
    {
        get
        {
            var p = base.CreateParams;
            p.ExStyle |= 0x08000000 | 0x80;
            return p;
        }
    }

    internal Popup(Alert alert, Icon logo, Action open)
    {
        StartPosition = FormStartPosition.Manual;
        FormBorderStyle = FormBorderStyle.None;
        TopMost = true;
        ShowInTaskbar = false;
        BackColor = Linen.Paper;
        var scale = DeviceDpi / 96f;
        int S(int x) => (int)Math.Round(x * scale);
        ClientSize = new Size(S(365), S(116));
        Cursor = Cursors.Hand;
        var accent = alert.Kind == "decision" ? Linen.Attention : Linen.Accent;
        void Clicked(object? sender, EventArgs e) { Close(); open(); }
        Click += Clicked;
        Paint += (_, e) =>
        {
            using var border = new Pen(Linen.Muted, 1);
            e.Graphics.DrawRectangle(border, 0, 0, Width - 1, Height - 1);
            using var strip = new SolidBrush(accent);
            e.Graphics.FillRectangle(strip, 0, 0, S(4), Height);
            e.Graphics.DrawIcon(logo, new Rectangle(S(16), S(15), S(32), S(32)));
        };
        Label Line(string value, int top, int width, int height, float fontSize, bool bold, Color color)
        {
            var control = new Label
            {
                Text = value,
                Location = new Point(S(59), S(top)),
                Size = new Size(S(width), S(height)),
                Font = new Font("Microsoft YaHei UI", fontSize, bold ? FontStyle.Bold : FontStyle.Regular),
                ForeColor = color,
                UseMnemonic = false,
                AutoEllipsis = true
            };
            control.Click += Clicked;
            Controls.Add(control);
            return control;
        }
        Line(alert.RoomName, 12, 250, 20, 9f, false, accent);
        Line(alert.Title, 35, 279, 24, 11f, true, Linen.Ink);
        Line(alert.Body, 62, 286, 44, 9.4f, false, Linen.Muted);
        var close = Line("×", 8, 26, 27, 13f, false, Linen.Muted);
        close.AccessibleName = "关闭提醒";
        close.Left = S(332);
        close.Click -= Clicked;
        close.Click += (_, _) => Close();
        lifetime.Interval = alert.Kind == "decision" ? 13500 : 6500;
        lifetime.Tick += (_, _) => { if (!Bounds.Contains(MousePosition)) Close(); };
        Shown += (_, _) => lifetime.Start();
        FormClosed += (_, _) => lifetime.Dispose();
    }
}

internal sealed class Chime : IDisposable
{
    private readonly Dictionary<string, SoundPlayer> sounds = new(){
        {"answer", Tone(740,988)}, {"finished",Tone(659,880)}, {"work",Tone(523,659,784)}, {"decision",Tone(880,659,880)}
    };

    private static SoundPlayer Tone(params int[] notes)
    {
        const int rate = 24000;
        int length = (int)((.34 + .135 * (notes.Length - 1)) * rate);
        var wave = new MemoryStream();
        using (var w = new BinaryWriter(wave, Encoding.ASCII, true))
        {
            w.Write("RIFF"u8); w.Write(36 + length * 2); w.Write("WAVEfmt "u8); w.Write(16);
            w.Write((short)1); w.Write((short)1); w.Write(rate); w.Write(rate * 2);
            w.Write((short)2); w.Write((short)16); w.Write("data"u8); w.Write(length * 2);
            for (int i = 0; i < length; i++)
            {
                double sample = 0;
                for (int n = 0; n < notes.Length; n++)
                {
                    double t = (double)i / rate - .135 * n;
                    if (t < 0 || t > .34) continue;
                    sample += Math.Sin(2 * Math.PI * notes[n] * t) * Math.Min(t / .009, 1) * Math.Exp(-13 * t) * Math.Min(1, (.34 - t) / .02);
                }
                w.Write((short)(4700 * sample));
            }
        }
        wave.Position = 0;
        var player = new SoundPlayer(wave);
        player.Load();
        return player;
    }

    public void Play(string kind)
    {
        try { if (sounds.TryGetValue(kind, out var player)) player.Play(); }
        catch (InvalidOperationException) { }
    }
    public void Dispose() { foreach (var player in sounds.Values) { player.Stream?.Dispose(); player.Dispose(); } }
}
