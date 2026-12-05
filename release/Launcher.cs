using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Windows.Forms;

internal static class Launcher
{
    [DllImport("nvcuda.dll", CallingConvention = CallingConvention.Winapi)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int cuInit(uint flags);
    [DllImport("nvcuda.dll", CallingConvention = CallingConvention.Winapi)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int cuDeviceGetCount(out int count);

    private static bool HasCuda()
    {
        try { int count; return cuInit(0) == 0 && cuDeviceGetCount(out count) == 0 && count > 0; }
        catch (DllNotFoundException) { return false; }
        catch (EntryPointNotFoundException) { return false; }
        catch (BadImageFormatException) { return false; }
    }

    private static string FindPython(string root, string runtime)
    {
        string folder = Path.Combine(root, ".phase02", runtime);
        string portable = Path.Combine(folder, "pythonw.exe");
        if (File.Exists(portable)) return portable;
        string venv = Path.Combine(folder, "Scripts", "pythonw.exe");
        string config = Path.Combine(folder, "pyvenv.cfg");
        if (!File.Exists(venv) || !File.Exists(config)) return null;
        foreach (string line in File.ReadLines(config))
        {
            string[] entry = line.Split(new[] { '=' }, 2);
            if (entry.Length == 2 && entry[0].Trim().Equals("home", StringComparison.OrdinalIgnoreCase))
                return File.Exists(Path.Combine(entry[1].Trim(), "pythonw.exe")) ? venv : null;
        }
        return null;
    }

    private static bool Verify(string payloadFile, string signatureFile)
    {
        using (Stream key = Assembly.GetExecutingAssembly().GetManifestResourceStream("Freeman.UpdateKey.xml"))
        using (var reader = new StreamReader(key))
        using (var rsa = new RSACryptoServiceProvider(new CspParameters(24)))
        {
            rsa.PersistKeyInCsp = false;
            rsa.FromXmlString(reader.ReadToEnd());
            return rsa.VerifyData(File.ReadAllBytes(payloadFile), CryptoConfig.MapNameToOID("SHA256"),
                                  File.ReadAllBytes(signatureFile));
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length == 3 && args[0] == "--verify-update")
        {
            try { return Verify(args[1], args[2]) ? 0 : 1; }
            catch (Exception) { return 1; }
        }
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string version = File.ReadAllText(Path.Combine(root, "current-version.txt")).Trim();
            if (!Regex.IsMatch(version, @"\A[0-9]+(?:\.[0-9]+){1,2}\z"))
                throw new InvalidDataException("程序版本文件无效。");
            string app = Path.Combine(root, "versions", version);
            string backend = "xpu";
            string python = null;
            if (HasCuda())
            {
                python = FindPython(root, "venv-cuda");
                if (python != null) backend = "cuda";
            }
            if (python == null) python = FindPython(root, "venv");
            if (!File.Exists(Path.Combine(app, "version.txt"))) throw new FileNotFoundException("缺少程序文件，请完整解压发布包。");
            if (python == null)
            {
                python = Path.Combine(root, "ui-runtime", "pythonw.exe");
                backend = "ui";
                if (!File.Exists(python)) throw new FileNotFoundException("缺少界面运行文件，请完整解压发布包。");
            }

            var start = new ProcessStartInfo(python,
                "-E -B -c \"import sys; sys.path.insert(0,sys.argv[1]); import portable_launcher; sys.argv=sys.argv[1:]; portable_launcher.run()\" \"" + app + "\" " + backend);
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.WorkingDirectory = root;
            start.EnvironmentVariables["FREEMAN_RELEASE_ROOT"] = root;
            Process.Start(start);
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Freeman Mark Cleaner", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
