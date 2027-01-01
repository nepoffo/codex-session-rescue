using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;

[assembly: AssemblyTitle("Codex Session Rescue Setup")]
[assembly: AssemblyProduct("Codex Session Rescue")]
[assembly: AssemblyVersion("0.2.0.1")]
[assembly: AssemblyFileVersion("0.2.0.1")]
[assembly: AssemblyInformationalVersion("0.2.0-beta.1")]

// Per-user installer. The same bundled package handles installation and removal.
internal sealed class Setup : Form
{
    private readonly TextBox store = new TextBox();
    private readonly Button install = new Button(), remove = new Button(), browse = new Button();
    private readonly Label status = new Label();
    private bool running;
    private readonly bool zh = System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "zh";
    private string T(string en, string cn) { return zh ? cn : en; }

    private TControl Place<TControl>(TControl c, string text, int x, int y, int width, int height) where TControl : Control
    {
        c.Text = text; c.SetBounds(x, y, width, height); Controls.Add(c); return c;
    }

    private Setup()
    {
        Text = "Codex Session Rescue " + Application.ProductVersion.Replace("-beta.", " Beta ");
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        Font = new Font("Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(600, 390);
        BackColor = Color.White;
        var heading = Place(new Label(), Text, 26, 20, 545, 46);
        heading.Font = new Font(Font.FontFamily, 18, FontStyle.Bold);
        heading.ForeColor = Color.FromArgb(25, 58, 93);
        Place(new Label(), T("Installs the local plugin, CLI and bundled Python for this user. Adds the launchers to PATH and saves the data directory. No changes to chats or backups.",
            "为当前用户安装本地插件、命令行工具和独立 Python 环境。将启动器加入用户 PATH，保存数据目录设置。不会清理会话或备份。"), 28, 72, 545, 64);
        Place(new Label(), T("Codex data directory (contains sessions)", "Codex 数据目录（包含 sessions 文件夹）"), 28, 140, 540, 23);
        string home = Environment.GetEnvironmentVariable("CODEX_SESSION_RESCUE_HOME", EnvironmentVariableTarget.User)
            ?? Environment.GetEnvironmentVariable("CODEX_SESSION_RESCUE_HOME")
            ?? Environment.GetEnvironmentVariable("CODEX_HOME")
            ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".codex");
        Place(store, home, 28, 167, 441, 31);
        Place(browse, T("Browse", "选择目录"), 479, 164, 93, 32);
        browse.Click += delegate {
            using (var d = new FolderBrowserDialog()) {
                d.ShowNewFolderButton = false;
                d.SelectedPath = store.Text;
                if (d.ShowDialog(this) == DialogResult.OK) store.Text = d.SelectedPath;
            }
        };
        Place(new Label(), T("Short titles may include opening message text. Titles and usage totals go to the model by default. Ask to hide titles or set CODEX_SESSION_RESCUE_HIDE_TITLES=1.",
            "插件默认向模型返回短标题和占用统计。标题可能含首条消息片段。可说「隐藏标题」，或设置 CODEX_SESSION_RESCUE_HIDE_TITLES=1。"), 28, 209, 545, 55);
        Place(status, T("Exit Codex before updating or removing. Restart after setup.", "更新或卸载前请先退出 Codex。安装完成后请重启。"), 28, 269, 545, 53);
        status.ForeColor = Color.FromArgb(30, 82, 108);
        Place(remove, T("Uninstall", "卸载"), 28, 332, 116, 38);
        remove.Enabled = File.Exists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "CodexSessionRescue", "setup-state.json"));
        Place(install, T("Install / Update", "一键安装 / 更新"), 374, 330, 198, 42);
        install.BackColor = Color.FromArgb(18, 86, 146);
        install.FlatStyle = FlatStyle.Flat;
        install.ForeColor = Color.White;
        install.Click += async delegate { await Run(false); };
        remove.Click += async delegate {
            if (MessageBox.Show(this, T("Remove this installation? Sessions and backups are kept.",
                "确定卸载本次安装吗？会话和备份将保留。"), Text, MessageBoxButtons.YesNo) == DialogResult.Yes)
                await Run(true);
        };
        FormClosing += delegate(object sender, FormClosingEventArgs e) { if (running) e.Cancel = true; };
    }

    // Always use a new scratch directory. Never execute a runtime from the working directory.
    private static string Execute(bool uninstall, string directory, bool chinese)
    {
        string temp = Path.Combine(Path.GetTempPath(), "csr-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(temp);
        try
        {
            using (var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            using (var archive = new ZipArchive(resource, ZipArchiveMode.Read))
                archive.ExtractToDirectory(temp);
            var start = new ProcessStartInfo(Path.Combine(temp, @"runtime\python.exe"),
                "-I -B -X utf8 -m install_windows " + (uninstall ? "uninstall" : "install"));
            start.WorkingDirectory = temp;
            start.EnvironmentVariables["RESCUE_INSTALL_STORE"] = directory;
            start.EnvironmentVariables["RESCUE_INSTALL_LANG"] = chinese ? "zh" : "en";
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.RedirectStandardOutput = true;
            start.StandardOutputEncoding = System.Text.Encoding.UTF8;
            using (var p = Process.Start(start)) {
                string message = p.StandardOutput.ReadToEnd().Trim();
                p.WaitForExit();
                if (p.ExitCode != 0) throw new InvalidOperationException(message);
                return message;
            }
        }
        finally { try { Directory.Delete(temp, true); } catch (IOException) {} catch (UnauthorizedAccessException) {} }
    }

    private async Task Run(bool uninstall)
    {
        running = true;
        store.Enabled = browse.Enabled = install.Enabled = remove.Enabled = false;
        status.Text = T("Checking files and local Codex registration…", "正在校验文件并检查本地 Codex 插件注册状态…");
        string directory = store.Text.Trim();
        try
        {
            string message = await Task.Run(() => Execute(uninstall, directory, zh));
            status.Text = message;
            MessageBox.Show(this, message, Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
            running = false; Close();
        }
        catch (Exception ex)
        {
            status.Text = T("Setup could not finish.", "未能完成操作。");
            MessageBox.Show(this, String.IsNullOrWhiteSpace(ex.Message) ? status.Text : ex.Message,
                Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
            store.Enabled = browse.Enabled = install.Enabled = true;
            remove.Enabled = File.Exists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "CodexSessionRescue", "setup-state.json"));
        }
        finally { running = false; }
    }

    [STAThread]
    public static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Setup());
    }
}
