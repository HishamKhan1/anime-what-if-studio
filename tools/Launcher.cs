using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[assembly: AssemblyTitle("Anime What If Studio")]
[assembly: AssemblyProduct("Anime What If Studio")]
[assembly: AssemblyVersion("0.3.0.0")]
static class Launcher
{
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern int SetCurrentProcessExplicitAppUserModelID(string id);

    [STAThread]
    static int Main()
    {
        SetCurrentProcessExplicitAppUserModelID("AnimeWhatIfStudio.Desktop");
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string py = Path.Combine(dir, "runtime", "pythonw.exe"), app = Path.Combine(dir, "app.py");
        if (!File.Exists(py) || !File.Exists(app))
        {
            MessageBox.Show("Some studio files are missing next to this program.\n\n" + (File.Exists(py) ? app : py), "Anime What If Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        var info = new ProcessStartInfo(py, "-s \"" + app + "\"") { WorkingDirectory = dir, UseShellExecute = false };
        info.EnvironmentVariables.Remove("PYTHONHOME");
        info.EnvironmentVariables.Remove("PYTHONPATH");
        Process.Start(info);
        return 0;
    }
}
