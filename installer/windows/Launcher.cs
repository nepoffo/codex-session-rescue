using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;

[assembly: AssemblyTitle("Codex Session Rescue Launcher")]
[assembly: AssemblyProduct("Codex Session Rescue")]
[assembly: AssemblyVersion("0.2.0.1")]
[assembly: AssemblyFileVersion("0.2.0.1")]
[assembly: AssemblyInformationalVersion("0.2.0-beta.1")]

// Console launcher. Keep the bundled Python directory off the user's PATH.
internal static class Launcher
{
    private static string Quote(string arg)
    {
        var b = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in arg)
        {
            if (c == '\\') { slashes++; continue; }
            b.Append('\\', c == '"' ? 2 * slashes + 1 : slashes);
            slashes = 0;
            b.Append(c);
        }
        return b.Append('\\', 2 * slashes).Append('"').ToString();
    }

    public static int Main(string[] args)
    {
        string module;
        switch (Path.GetFileNameWithoutExtension(Assembly.GetExecutingAssembly().Location))
        {
            case "codex-session-rescue": module = "codex_session_rescue"; break;
            case "codex-session-rescue-mcp": module = "codex_session_rescue.mcp"; break;
            case "codex-session-rescue-id": module = "codex_session_rescue.local_id"; break;
            default: return 2;
        }
        string python = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"..\runtime\python.exe"));
        var start = new ProcessStartInfo(python, "-I -B -X utf8 -m " + module + " " +
            String.Join(" ", Array.ConvertAll(args, Quote))) { UseShellExecute = false };
        try
        {
            using (var process = Process.Start(start)) { process.WaitForExit(); return process.ExitCode; }
        }
        catch (Exception) { Console.Error.WriteLine("Cannot start the bundled runtime. Run Setup again."); return 1; }
    }
}
