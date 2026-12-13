using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Muse Studio")]
[assembly: AssemblyDescription("Muse Studio Desktop Launcher (Infinite Canvas + Muse AI)")]
[assembly: AssemblyProduct("Muse Studio")]
[assembly: AssemblyVersion("3.0.0.0")]
[assembly: AssemblyFileVersion("3.0.0.0")]

namespace MuseStudio
{
    internal static class Program
    {
        private const string FallbackRoot = @"d:\muserouter";
        private const string DefaultHost = "127.0.0.1";
        private const int DefaultPort = 18620;

        [STAThread]
        private static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            try
            {
                string root = ResolveWorkspaceRoot();
                string previewRoot = Path.Combine(root, @"studio\projects\qc\swarm-plan-1212\sandbox");
                string previewCli = Path.Combine(root, @"studio\infinite_canvas\apps\cli\plan-preview\index.js");
                bool preview = Array.IndexOf(args, "--preview") >= 0 && Array.IndexOf(args, "--classic") < 0 &&
                    File.Exists(previewCli) && Directory.Exists(Path.Combine(previewRoot, "projects"));
                string host = GetEnvOrDefault("MUSE_STUDIO_HOST", DefaultHost);
                int port = GetEnvIntOrDefault("MUSE_STUDIO_PORT", DefaultPort);
                string dataDir = GetEnvOrDefault("MUSE_STUDIO_DATA_DIR", Path.Combine(root, @"studio\projects"));

                if (preview)
                {
                    host = DefaultHost;
                    port = 18762;
                    dataDir = Path.Combine(previewRoot, "projects");
                }
                string studioUrl = string.Format("http://{0}:{1}", host, port);
                string healthUrl = studioUrl + "/health";

                if (!IsServerResponding(healthUrl, studioUrl, 1200))
                {
                    string cliEntry = preview ? previewCli : Path.Combine(root, @"studio\infinite_canvas\apps\cli\dist\index.js");
                    if (!File.Exists(cliEntry))
                    {
                        MessageBox.Show(
                            "Không tìm thấy bản build Infinite Canvas CLI tại:\n" + cliEntry +
                            "\n\nHãy chạy `pnpm build:cli` trong `studio\\infinite_canvas` trước khi mở.",
                            "Muse Studio",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Error
                        );
                        return 1;
                    }

                    string nodeExe = ResolveNodeExecutable();
                    if (string.IsNullOrEmpty(nodeExe))
                    {
                        MessageBox.Show(
                            "Không tìm thấy Node.js (`node.exe`) trên máy.\n" +
                            "Vui lòng cài đặt Node.js (>= 20) để chạy Muse Studio.",
                            "Muse Studio",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Error
                        );
                        return 1;
                    }

                    Directory.CreateDirectory(dataDir);
                    string logDir = Path.Combine(root, "studio");
                    Directory.CreateDirectory(logDir);
                    string logFile = Path.Combine(logDir, "studio.log");

                    
                    StartInfiniteCanvasServer(root, nodeExe, cliEntry, dataDir, logFile, port, preview);

                    // Poll /health (or /) up to 15 seconds until ready
                    bool ready = false;
                    var sw = Stopwatch.StartNew();
                    while (sw.ElapsedMilliseconds < 15000)
                    {
                        if (IsServerResponding(healthUrl, studioUrl, 800))
                        {
                            ready = true;
                            break;
                        }
                        Thread.Sleep(300);
                    }

                    if (!ready && preview) throw new TimeoutException("Swarm preview unavailable at " + studioUrl);
                    if (!ready)
                    {
                        MessageBox.Show(
                            "Muse Studio chưa phản hồi tại " + studioUrl + " sau 15 giây.\n" +
                            "Trình duyệt vẫn sẽ được mở; hãy kiểm tra log tại:\n" + logFile,
                            "Muse Studio",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Warning
                        );
                    }
                }

                OpenAppWindow(preview ? studioUrl + "/swarm" : studioUrl);
                return 0;
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "Không thể khởi động Muse Studio:\n" + ex.Message,
                    "Muse Studio",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }
        }

        private static string ResolveWorkspaceRoot()
        {
            string baseDir = (AppDomain.CurrentDomain.BaseDirectory ?? "").TrimEnd('\\', '/');
            if (!string.IsNullOrEmpty(baseDir))
            {
                if (File.Exists(Path.Combine(baseDir, @"studio\infinite_canvas\apps\cli\dist\index.js")) ||
                    Directory.Exists(Path.Combine(baseDir, "studio")))
                {
                    return baseDir;
                }
            }

            if (Directory.Exists(FallbackRoot))
            {
                return FallbackRoot;
            }

            return string.IsNullOrEmpty(baseDir) ? Environment.CurrentDirectory : baseDir;
        }

        private static string ResolveNodeExecutable()
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string dir in pathEnv.Split(';'))
            {
                if (string.IsNullOrWhiteSpace(dir)) continue;
                try
                {
                    string candidate = Path.Combine(dir.Trim(), "node.exe");
                    if (File.Exists(candidate)) return candidate;
                }
                catch { }
            }

            string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
            string[] fallbacks = new[]
            {
                Path.Combine(pf, @"nodejs\node.exe"),
                Path.Combine(pf86, @"nodejs\node.exe")
            };
            foreach (string f in fallbacks)
            {
                if (!string.IsNullOrEmpty(f) && File.Exists(f)) return f;
            }

            return null;
        }

        private static string GetEnvOrDefault(string name, string fallback)
        {
            string val = Environment.GetEnvironmentVariable(name);
            return string.IsNullOrWhiteSpace(val) ? fallback : val.Trim();
        }

        private static int GetEnvIntOrDefault(string name, int fallback)
        {
            string val = Environment.GetEnvironmentVariable(name);
            int parsed;
            if (!string.IsNullOrWhiteSpace(val) && int.TryParse(val.Trim(), out parsed) && parsed > 0 && parsed <= 65535)
            {
                return parsed;
            }
            return fallback;
        }

        private static bool ProbeUrl(string url, int timeoutMs)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = "GET";
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
                req.Proxy = null;
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    return (int)resp.StatusCode >= 200 && (int)resp.StatusCode < 400;
                }
            }
            catch
            {
                return false;
            }
        }

        private static bool IsServerResponding(string healthUrl, string rootUrl, int timeoutMs)
        {
            return ProbeUrl(healthUrl, timeoutMs) || ProbeUrl(rootUrl, timeoutMs);
        }

        private static void StartInfiniteCanvasServer(
            string root,
            string nodeExe,
            string cliEntry,
            string dataDir,
            string logFile,
            int port, bool preview)
        {
            if (preview)
            {
                var server = new ProcessStartInfo(nodeExe,
                    string.Format("\"{0}\" serve --skip-plugins --port {1} --data-dir \"{2}\"", cliEntry, port, dataDir));
                server.WorkingDirectory = root;
                server.UseShellExecute = false;
                server.CreateNoWindow = true;
                server.EnvironmentVariables["MUSE_STUDIO_PREVIEW"] = "1";
                server.EnvironmentVariables["MUSE_SWARM_TEMPLATES_DIR"] = Path.Combine(Path.GetDirectoryName(dataDir), "swarm_templates");
                server.EnvironmentVariables["MUSE_ASSETS_DIR"] = Path.Combine(root, @"studio\assets");
                server.EnvironmentVariables["MUSE_PYTHON_PATH"] = Path.Combine(root, @".venv\Scripts\python.exe");
                server.EnvironmentVariables["MUSE_FFMPEG_PATH"] = Path.Combine(root, @"bin\ffmpeg.exe");
                Process.Start(server);
                return;
            }
            // Redirect stdout/stderr directly to studio\studio.log via hidden cmd.exe so the Node
            // server stays alive cleanly after musestudio.exe exits.
            string cmdArgs = string.Format(
                "/d /c \"\"{0}\" \"{1}\" serve --port {2} --data-dir \"{3}\" >> \"{4}\" 2>&1\"",
                nodeExe,
                cliEntry,
                port,
                dataDir,
                logFile
            );

            var psi = new ProcessStartInfo
            {
                FileName = Environment.GetEnvironmentVariable("ComSpec") ?? "cmd.exe",
                Arguments = cmdArgs,
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };

            string embeddedPython = Path.Combine(root, @"python\python.exe");
            if (File.Exists(embeddedPython) && String.IsNullOrEmpty(Environment.GetEnvironmentVariable("MUSE_PYTHON_PATH")))
                psi.EnvironmentVariables["MUSE_PYTHON_PATH"] = embeddedPython;
            Process.Start(psi);
        }

        private static void OpenAppWindow(string url)
        {
            string pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
            string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);

            string[] candidates = new[]
            {
                Path.Combine(pf86, @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(pf, @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(pf, @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(pf86, @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(localAppData, @"Google\Chrome\Application\chrome.exe")
            };

            foreach (string exe in candidates)
            {
                if (!string.IsNullOrEmpty(exe) && File.Exists(exe))
                {
                    Process.Start(new ProcessStartInfo
                    {
                        FileName = exe,
                        Arguments = string.Format("--app={0} --new-window", url),
                        UseShellExecute = true
                    });
                    return;
                }
            }

            Process.Start(new ProcessStartInfo
            {
                FileName = url,
                UseShellExecute = true
            });
        }
    }
}

