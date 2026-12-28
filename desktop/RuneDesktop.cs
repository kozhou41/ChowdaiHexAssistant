using System;
using System.IO;
using System.Text;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Reflection;
using System.Diagnostics;
using System.ComponentModel;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Xml;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static partial class Program {
    internal static readonly string Root = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
    internal static string Bundle;
    internal static readonly string Profile = ChooseProfile();
    internal static readonly string Output = Path.Combine(Profile, "out");
    internal static string Python { get { return Path.Combine(Bundle, @"runtime\python\pythonw.exe"); } }
    internal static EventWaitHandle ShowRequest, RetireRequest, UninstallRequest;
    static string ChooseProfile() {
        string requested = Environment.GetEnvironmentVariable("LOL_PROBE");
        string[] candidates = new string[] { requested,
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"LOLHextechAssistant\run"),
            Path.Combine(Path.GetTempPath(), "LOLHextechAssistant"), Path.Combine(Root, "user-data") };
        foreach (string candidate in candidates) {
            if (String.IsNullOrWhiteSpace(candidate)) continue;
            try {
                string output = Path.Combine(candidate, "out"); Directory.CreateDirectory(output);
                string probe = Path.Combine(output, ".write-" + Guid.NewGuid().ToString("N"));
                using (var file = new FileStream(probe, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None, 1, FileOptions.DeleteOnClose)) file.WriteByte(1);
                return candidate;
            } catch (Exception) { }
        }
        return requested ?? Path.Combine(Root, "user-data");
    }

    internal static bool RolledBack;
    [STAThread] static int Main(string[] args) {
        try {
            if (args.Length>0 && args[0]==LeagueAutoStart.UninstallWorkerArg) return LeagueAutoStart.RunUninstallWorker(args);
            if (args.Length==1 && args[0]=="--uninstall") return ShowUninstall();
            if (args.Length>0 && args[0]==UpgradeHandoff.Argument) {
                // Updates are distributed manually; never activate an upgrade handoff.
                return 2;
            }
            // A double click or a listener wake-up during preflight must not
            // publish a version or change shortcuts behind the coordinator.
            if (UpgradeHandoff.InProgress) return 0;
            if (args.Length==1 && args[0]=="--upgrade-rolled-back") {
                if (!LeagueAutoStart.IsManagedDesktop) return 2;
                RolledBack=true;
                args=new string[0];
            }
            return UpgradeHandoff.Finish(Launch(args));
        } catch (Exception e) { Log("upgrade startup: "+e.Message); return 2; }
    }
    static int Launch(string[] args) {
        if (args.Length>0 && args[0]==DesktopAccess.Confirmed) {
            // Reject a different account or an unelevated child. Never ask twice.
            if (!DesktopAccess.Accept(args)) return 2;
            args=args.Length==1 ? new string[0] : new[] { LeagueAutoStart.ClientArgument,args[2] };
        }
        if (args.Length > 0 && args[0] == LeagueAutoStart.ClientArgument) {
            if (args.Length != 2) return 2;
            try {
                using (var client = LeagueAutoStart.OpenClient(args[1])) {
                    if (client == null || !LeagueAutoStart.LinkedTarget()) return 0;
                    if (DesktopAccess.Request(client,DesktopShowName())) return 0;
                    return RunDesktop(client);
                }
            } catch (Exception error) { Log("league client launch: " + error.Message); return 2; }
        }
        if (args.Length > 0 && args[0] == LeagueAutoStart.SetupArgument) return 0;
        // Stale login entries must never turn into a desktop or a background worker.
        if (args.Length > 0 && (args[0] == LeagueAutoStart.WatchArgument || args[0] == LeagueAutoStart.StartArgument)) return 0;
        if (args.Length==0) {
            try { if (LeagueAutoStart.OpenInstalled()) return 0; }
            catch (LeagueAutoStart.OlderPackageException error) {
                MessageBox.Show(error.Message, "周大海斗助手", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return 0;
            }
            catch (InvalidDataException error) {
                Log("league package: "+error.Message);
                MessageBox.Show(error.Message, "周大海斗助手", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }
            catch (Exception error) { Log("league local copy: "+error.Message); }
            if (DesktopAccess.Request(null,DesktopShowName())) return 0;
        }
        return RunDesktop(null);
    }
    // The event identifies its owner as well as carrying the show request.
    // An older desktop's unversioned event cannot wake the wrong window.
    static string DesktopShowName() {
        var release = (AssemblyInformationalVersionAttribute)Attribute.GetCustomAttribute(
            Assembly.GetExecutingAssembly(), typeof(AssemblyInformationalVersionAttribute));
        Version version;
        return release != null && Version.TryParse(release.InformationalVersion, out version)
            ? @"Local\LOLHextechAssistant.Show.v2." + version : null;
    }
    static EventWaitHandle CreateShowRequest(string name) {
        try { return new EventWaitHandle(false, EventResetMode.AutoReset, name); }
        catch (Exception error) {
            Log("desktop show event: " + error.Message);
            return new EventWaitHandle(false, EventResetMode.AutoReset);
        }
    }
    static bool ShowMatchingDesktop(string name) {
        if (name == null) return false;
        // Another launch can be between acquiring the desktop mutex and
        // creating its event. Retry only on a second manual launch.
        for (int attempt = 0; attempt < 4; attempt++) {
            try { using (var request = EventWaitHandle.OpenExisting(name)) return request.Set(); }
            catch (WaitHandleCannotBeOpenedException) { if (attempt < 3) Thread.Sleep(15); }
            catch (Exception error) { Log("desktop show request: " + error.Message); break; }
        }
        return false;
    }
    static bool DesktopReady(string name) {
        try { using (var ready = EventWaitHandle.OpenExisting(name + ".ready")) return true; }
        catch (WaitHandleCannotBeOpenedException) { return false; }
        catch (Exception error) { Log("desktop ready check: " + error.Message); return false; }
    }
    // Only called by the newer, already installed manual desktop, after its
    // runtime has been prepared. The caller must still acquire Desktop.v1.
    static bool TryRetirePreviousDesktop(string showName) {
        try {
            if (!LeagueAutoStart.IsManagedDesktop || UpgradeHandoff.Pending || UpgradeHandoff.InProgress
                || showName==null || showName!=DesktopShowName()) return false;
            return PreviousDesktop.TryRetire(showName);
        } catch (Exception error) {
            Log("desktop takeover: "+error.GetType().Name);
            return false;
        }
    }
    static class PreviousDesktop {
        const string DesktopFile="海克斯符文助手.exe";
        const string ShowPrefix=@"Local\LOLHextechAssistant.Show.v2.";
        const uint QueryAndWait=0x1000|0x100000, Terminate=1, Timeout=258;
        delegate bool WindowVisitor(IntPtr hwnd,IntPtr context);
        [DllImport("user32.dll")] static extern bool EnumWindows(WindowVisitor visit,IntPtr context);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
        [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd,StringBuilder text,int count);
        [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd,StringBuilder text,int count);
        [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access,bool inherit,int pid);
        [DllImport("kernel32.dll")] static extern uint GetProcessId(IntPtr handle);
        [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr handle,uint ms);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr handle,uint flags,StringBuilder path,ref uint size);
        [DllImport("advapi32.dll")] static extern bool OpenProcessToken(IntPtr process,uint rights,out IntPtr token);

        // Do not infer ownership from a process name. The installed foreground
        // and tray-only forms both have this caption and a WinForms HWND.
        static IntPtr FormOf(int pid) {
            IntPtr found=IntPtr.Zero;
            bool complete=EnumWindows(delegate(IntPtr hwnd,IntPtr unused) {
                uint owner;
                if (GetWindowThreadProcessId(hwnd,out owner)==0 || owner!=pid) return true;
                var name=new StringBuilder(256);
                if (GetClassName(hwnd,name,name.Capacity)==0 ||
                    !name.ToString().StartsWith("WindowsForms10.Window.",StringComparison.Ordinal)) return true;
                if (GetWindowText(hwnd,name,name.Capacity)==0 || name.ToString()!="周大海斗助手") return true;
                if (found!=IntPtr.Zero) return false;
                found=hwnd;
                return true;
            },IntPtr.Zero);
            return complete ? found : IntPtr.Zero;
        }
        static int UniquePid() {
            using (var self=Process.GetCurrentProcess()) {
                int pid=0;
                var candidates=Process.GetProcessesByName(Path.GetFileNameWithoutExtension(DesktopFile));
                try {
                    foreach (var p in candidates) {
                        if (p.Id==self.Id || p.SessionId!=self.SessionId) continue;
                        if (pid!=0) return 0;
                        pid=p.Id;
                    }
                    return pid;
                } finally { foreach (var p in candidates) p.Dispose(); }
            }
        }
        static string OwnedImage(IntPtr process,int pid) {
            if (GetProcessId(process)!=pid || WaitForSingleObject(process,0)!=Timeout) return null;
            IntPtr token;
            if (!OpenProcessToken(process,8,out token)) return null;
            try {
                using (var owner=new System.Security.Principal.WindowsIdentity(token))
                using (var self=System.Security.Principal.WindowsIdentity.GetCurrent()) {
                    if (owner.User==null || !owner.User.Equals(self.User)) return null;
                }
            } finally { Native.CloseHandle(token); }
            var path=new StringBuilder(32768);
            uint size=(uint)path.Capacity;
            return QueryFullProcessImageName(process,0,path,ref size) ? path.ToString() : null;
        }
        static bool HasEvent(string name) {
            try {
                using (var ev=EventWaitHandle.OpenExisting(name,System.Security.AccessControl.EventWaitHandleRights.Synchronize))
                    return true;
            } catch (WaitHandleCannotBeOpenedException) { return false; }
        }
        static bool PreviousReady(Version version,string name) {
            if (version<new Version(0,2,9)) return HasEvent(@"Local\LOLHextechAssistant.Show.v1");
            return HasEvent(name) && (version<new Version(0,2,13) || HasEvent(name+".ready"));
        }
        internal static bool TryRetire(string showName) {
            Version next;
            if (!showName.StartsWith(ShowPrefix,StringComparison.Ordinal)
                || !Version.TryParse(showName.Substring(ShowPrefix.Length),out next)) return false;
            int pid=UniquePid();
            if (pid<=0) return false;
            IntPtr process=OpenProcess(QueryAndWait,false,pid);
            if (process==IntPtr.Zero) return false;
            try {
                string path=OwnedImage(process,pid);
                Version old;
                if (path==null || !String.Equals(Path.GetFileName(path),DesktopFile,StringComparison.OrdinalIgnoreCase)
                    || !Version.TryParse(Path.GetFileName(Path.GetDirectoryName(path)),out old)
                    || old>=next || old.Build<0 || old.Revision>=0) return false;
                string previous=ShowPrefix+old;
                if (!PreviousReady(old,previous)) return false;
                IntPtr hwnd=FormOf(pid);
                if (hwnd==IntPtr.Zero) return false;
                // Hold the file against replacement while verifying the product,
                // version, trusted digest and managed path, through to signalling.
                using (var pin=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read)) {
                    if (!ManagedRetirement.IsVerifiedOlderDesktop(path)) return false;
                    bool acquired;
                    using (var lease=new EventWaitHandle(false,EventResetMode.ManualReset,
                        @"Local\LOLHextechAssistant.Upgrade.v1",out acquired)) {
                        if (!acquired || HasEvent(showName) || UniquePid()!=pid || FormOf(pid)!=hwnd
                            || !PreviousReady(old,previous) || OwnedImage(process,pid)!=path) return false;
                        if (old>=new Version(0,2,18)) {
                            // A timeout or missing event is never permission to force
                            // a cooperating version to exit while it is saving state.
                            using (var request=EventWaitHandle.OpenExisting(previous+".retire."+pid))
                                if (!request.Set()) return false;
                            return WaitForSingleObject(process,9000)==0;
                        }
                        // Through 0.2.17 WM_CLOSE only hides to tray. The original
                        // pinned handle remains live throughout this second open.
                        // Never stop a helper by name or follow a reused PID.
                        IntPtr legacy=OpenProcess(QueryAndWait|Terminate,false,pid);
                        if (legacy==IntPtr.Zero) return false;
                        try {
                            if (OwnedImage(legacy,pid)!=path || FormOf(pid)!=hwnd ||
                                WaitForSingleObject(process,0)!=Timeout) return false;
                            Log("desktop takeover: verified legacy desktop "+old+" pid="+pid);
                            if (!Native.TerminateProcess(legacy,0)) return WaitForSingleObject(process,0)==0;
                            return WaitForSingleObject(process,5000)==0;
                        } finally { Native.CloseHandle(legacy); }
                    }
                }
            } finally { Native.CloseHandle(process); }
        }
    }
    static int OpenExistingDesktop(string name) {
        bool shown = ShowMatchingDesktop(name);
        // The owner already has the wakeup. During startup let it finish
        // preparing the runtime and perform its own initial link sync.
        if (shown && !DesktopReady(name)) return 0;
        bool refresh = false, failed = false;
        var notices = new List<string>();
        try {
            if (!shown) { LeagueAutoStart.ConfirmInstalled(true); LeagueAutoStart.RegisterUninstall(); }
            refresh = true;
            var link = LeagueAutoStart.SyncLink(null, LeagueAutoStart.ClientImage());
            if (link.Repair) notices.Add(link.Text + (shown ? "，请在「启动与诊断」中检查联动。" : "。"));
        } catch (Exception error) {
            failed = true;
            notices.Add("联动更新未完成。" + error.Message);
        }
        if (refresh) {
            try { LeagueAutoStart.RefreshManualShortcuts(); }
            catch (Exception error) {
                failed = true;
                notices.Add("快捷方式更新未完成。" + error.Message);
            }
        }
        if (!shown) notices.Add("已有窗口的版本不同或无法确认。请先从系统托盘退出周大海斗助手，再手动打开新版。请勿在旧窗口开启或恢复联动。");
        if (notices.Count != 0) {
            string message = String.Join(Environment.NewLine, notices);
            Log("league link update: " + message);
            MessageBox.Show(message, "周大海斗助手", MessageBoxButtons.OK,
                failed ? MessageBoxIcon.Warning : MessageBoxIcon.Information);
        }
        return failed ? 2 : 0;
    }
    static int RunDesktop(LeagueAutoStart.ClientLifetime client) {
        bool automatic = client != null;
        ConfigureDpi();
        System.Windows.Media.RenderOptions.ProcessRenderMode = System.Windows.Interop.RenderMode.SoftwareOnly;
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        string showName = DesktopShowName();
        bool first;
        using (var mutex = new Mutex(true, @"Local\LOLHextechAssistant.Desktop.v1", out first)) {
            if (!first && automatic) {
                if (!LeagueAutoStart.TakeOverClosingDesktop(mutex, client)) return 0;
                first = true;
            }
            if (!first && UpgradeHandoff.Pending) return 2;
            if (!first && !automatic && !RolledBack && LeagueAutoStart.IsManagedDesktop
                    && showName!=null && !ShowMatchingDesktop(showName)) {
                // Keep the previous desktop running until this copy has passed extraction.
                Bundle=StandaloneBundle.Ensure();
                if (TryRetirePreviousDesktop(showName)) {
                    try { first=mutex.WaitOne(4000); }
                    catch (AbandonedMutexException) { first=true; }
                    if (!first) { Log("desktop takeover: another instance won"); return 0; }
                }
            }
            if (!first) return automatic ? 0 : OpenExistingDesktop(showName);
            // Expose ownership before extracting the runtime. A second launch
            // during first-run extraction must be able to wait for this one.
            using (var managed = automatic ? new Mutex(false, LeagueAutoStart.ManagedInstanceMutex) : null)
            using (RetireRequest = CreateShowRequest(showName+".retire."+Process.GetCurrentProcess().Id))
            using (UninstallRequest = CreateShowRequest(showName+".uninstall"))
            using (ShowRequest = CreateShowRequest(showName))
                {
                    try {
                        if (!UpgradeHandoff.Pending && Bundle==null) Bundle = StandaloneBundle.Ensure();
                        if (!automatic && !UpgradeHandoff.Pending) {
                            try { LeagueAutoStart.ConfirmInstalled(); }
                            catch (LeagueAutoStart.OlderPackageException error) {
                                // A newer package won the race while this bundle was loading.
                                Log("install confirmation: " + error.Message);
                                MessageBox.Show(error.Message, "周大海斗助手", MessageBoxButtons.OK, MessageBoxIcon.Information);
                                return 0;
                            }
                            catch (Exception ex) { Log("install confirmation: " + ex.Message); }
                            try { LeagueAutoStart.RefreshManualShortcuts(); }
                            catch (Exception ex) { Log("shortcut update: "+ex.Message); }
                        }
                        if (automatic && client.WaitOne(0)) return 0;
                        if (!UpgradeHandoff.Pending && LeagueAutoStart.IsManagedDesktop)
                            LeagueAutoStart.RegisterUninstall();
                        Log("desktop launch: " + (automatic ? "league-client pid=" + client.Pid : UpgradeHandoff.Pending ? "upgrade" : RolledBack ? "rollback" : "manual") + " | " + Root);
                        bool backgroundUpgrade=(UpgradeHandoff.Pending || RolledBack) && AssistantWindow.KeepUpgradeHidden();
                        using (var ready = showName == null ? null : CreateShowRequest(showName + ".ready"))
                        using (var window = new AssistantWindow(false, automatic || backgroundUpgrade)) {
                            if (backgroundUpgrade) {
                                using (var context = new ApplicationContext()) {
                                    window.FormClosed += delegate { context.ExitThread(); };
                                    window.BeginHiddenUpgrade();
                                    Application.Run(context);
                                }
                            } else if (automatic) {
                                using (var context = new ApplicationContext()) {
                                    window.FormClosed += delegate { context.ExitThread(); };
                                    window.BeginBackgroundLaunch();
                                    using (client.WhenExited(window.OnClientExited)) Application.Run(context);
                                }
                            } else Application.Run(window);
                        }
                    } catch (Exception error) {
                        Log("startup: " + error);
                        string log = Path.Combine(Output, "desktop.log");
                        string details = File.Exists(log) ? "\r\n\r\n启动日志\r\n" + log : "";
                        if (!automatic && !UpgradeHandoff.Pending)
                            MessageBox.Show(error.Message + details, "周大海斗助手", MessageBoxButtons.OK, MessageBoxIcon.Error);
                        return 2;
                    }
                }
        }
        return 0;
    }
    internal static void ConfigureDpi() {
        // .NET Framework otherwise keeps legacy system-DPI behavior for
        // ElementHost, even when the EXE manifest already says PerMonitorV2.
        AppContext.SetSwitch("Switch.System.Windows.DoNotScaleForDpiChanges",false);
        AppContext.SetSwitch("Switch.System.Windows.DoNotUsePresentationDpiCapabilityTier2OrGreater",false);
        try { Native.SetProcessDpiAwarenessContext(new IntPtr(-4)); }
        catch(EntryPointNotFoundException) { Native.SetProcessDPIAware(); }
    }
    internal static string Quote(string value) { return "\"" + value.Replace("\"", "\\\"") + "\""; }
    internal static ProcessStartInfo PythonCommand(string script, string arguments) {
        var info = new ProcessStartInfo(Python, Quote(Path.Combine(Bundle, @"mvp\vision", script)) + " " + arguments);
        info.WorkingDirectory = Bundle; info.UseShellExecute = false; info.CreateNoWindow = true;
        foreach (string key in new[]{"PYTHONPATH","PYTHONHOME","PYTHONSTARTUP","NODE_OPTIONS","NODE_PATH","NODE_REPL_EXTERNAL_MODULE"})
            info.EnvironmentVariables.Remove(key);
        info.EnvironmentVariables["LOL_PROBE"] = Profile;
        info.EnvironmentVariables["LOL_NODE"] = Path.Combine(Bundle, @"runtime\node\node.exe");
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        info.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
        // These small image operations do not need a full BLAS thread pool.
        // Keep this local to our child processes; never change system settings.
        foreach (string key in new string[] { "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS" })
            info.EnvironmentVariables[key] = "1";
        return info;
    }
    internal static T ReadJson<T>(string path) {
        using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            return (T)new DataContractJsonSerializer(typeof(T)).ReadObject(stream);
    }
    internal static bool Alive(int pid) {
        bool? running = LeagueAutoStart.WorkerRunning(pid);
        if (running.HasValue) return running.Value;
        try { using (var process = Process.GetProcessById(pid)) return !process.HasExited; }
        catch (ArgumentException) { return false; }
        catch (InvalidOperationException) { return false; }
        catch (Win32Exception) { return false; }
    }
    internal static void Log(string message) {
        try { Directory.CreateDirectory(Output); File.AppendAllText(Path.Combine(Output, "desktop.log"), DateTime.Now.ToString("s") + " " + message + Environment.NewLine, Encoding.UTF8); }
        catch (Exception) { /* Diagnostic logging must never crash the app. */ }
    }
}
[DataContract] internal sealed class CheckResult {
    [DataMember] public string state;
    [DataMember] public bool ready;
    [DataMember] public string error;
    [DataMember] public CheckTimings timingsMs;
}
[DataContract] internal sealed class CheckTimings {
    [DataMember] public double imports, recommendation, render, ocr, probe, total;
    public override string ToString() {
        return String.Format(System.Globalization.CultureInfo.InvariantCulture,
            "total={0:F1} imports={1:F1} recommendation={2:F1} render={3:F1} ocr={4:F1} probe={5:F1}",
            total, imports, recommendation, render, ocr, probe);
    }
}
[DataContract] internal sealed class Worker {
    [DataMember] public string name;
    [DataMember] public int pid;
    [DataMember] public bool alive;
}
[DataContract] internal sealed class Health {
    [DataMember] public int pid;
    [DataMember] public double wall;
    [DataMember] public string state;
    [DataMember] public Worker[] workers;
}
[DataContract] internal sealed class GameState {
    [DataMember] public string state;
    [DataMember] public string gameMode;
    [DataMember] public object heroId;
    [DataMember] public double wall;
    [DataMember] public bool lobbyConfirmed;
    [DataMember] public bool lobbyIdle;
    [DataMember] public string lobbyPhase;
    [DataMember] public int? partySize;
    [DataMember] public string lobbyMode;
    [DataMember] public string hero;
}
[DataContract] internal sealed class DataUpdateStatus {
    [DataMember] public string gameBuild,channel;
    [DataMember] public string state;
    [DataMember] public string checkedAt, change;
    [DataMember] public string snapshotAt;
    [DataMember] public string error;
    [DataMember] public double nextCheck;
    [DataMember] public DataWindow window;
    [DataMember] public DataMeta installed;
    [DataMember] public int? sourceSeq;
    [DataMember] public HeadlinerReview headlinerRules;
    [DataMember] public StatisticsCoverage statisticsCoverage;
    [DataMember] public RegionalStatisticsWindow regionalWindow;
}
[DataContract] internal sealed class RegionalStatisticsWindow {
    [DataMember] public string title, start, endExclusive, sampleScope;
    [DataMember] public bool active, sampleGap;
}
[DataContract] internal sealed class StatisticsCoverage {
    [DataMember] public string gameBuild;
    [DataMember] public string status;
    [DataMember] public string[] sampleBuilds;
}
[DataContract] internal sealed class HeadlinerReview {
    [DataMember] public string gameBuild;
    [DataMember] public string status;
    [DataMember] public int headlinerCount;
}
[DataContract] internal sealed class DataMetaRoot {
    [DataMember] public DataMeta meta;
}
[DataContract] internal sealed class CardLayoutIndex {
    [DataMember] public string defaultId { get; set; }
    [DataMember] public CardLayoutOption[] layouts { get; set; }
}
[DataContract] internal sealed class CardLayoutOption {
    [DataMember] public string id { get; set; }
    [DataMember] public string name { get; set; }
}
[DataContract] internal sealed class DataMeta {
    [DataMember] public string patch;
    [DataMember] public int? sourceSeq;
    [DataMember] public string snapshotAt;
    [DataMember] public string balanceScope;
    [DataMember] public DataWindow window;
}
[DataContract] internal sealed class DataWindow {
    [DataMember] public string start;
    [DataMember] public string end_exclusive;
}

internal sealed partial class AssistantWindow : Form {
    internal static readonly Color Paper = ColorTranslator.FromHtml("#0A151E");
    internal static readonly Color Ink = ColorTranslator.FromHtml("#F0E6D2");
    internal static readonly Color Muted = ColorTranslator.FromHtml("#A09B8C");
    internal static readonly Color Line = ColorTranslator.FromHtml("#39342A");
    internal static readonly Color Accent = ColorTranslator.FromHtml("#C8AA6E");
    internal static readonly Color Green = ColorTranslator.FromHtml("#A4D6B2");
    readonly bool preview;
    string currentTitle;
    AssistantUpdate.Result lastVersion;
    Exception lastDataError;
    bool matchConfirmed, dataUpdateBlocked;
    LeagueSkin skin;
    LeagueTrayMenu trayMenu;
    bool paused;
    bool leagueAutoLaunch, autoLaunchBusy, linkRepair, offerLinkRepair;
    bool autoLaunchEnabled = true, autoExitEnabled = true;
    bool clientSeen, clientExitRequested;
    int absentSamples;
    bool loadingChoiceSettings;
    readonly NotifyIcon tray;
    readonly System.Windows.Forms.Timer pulse;
    readonly OwnedJob job = new OwnedJob();
    readonly OwnedJob perfJob = new OwnedJob();
    readonly System.Windows.Forms.Timer perfTimer = new System.Windows.Forms.Timer { Interval = 5000 };
    Process perfWorker;
    DateTime nextPerfStart = DateTime.MinValue;
    double displayedPerfWall = -1;
    readonly object helperGate = new object();
    Process supervisor;
    bool closing, allowClose, busy, running, exitRequested;
    string screen = "checking";
    Health lastHeartbeat;
    int stable;
    DateTime startedAt, faultSince;
    CheckResult environment;
    bool updatingData;
    // Keep the client watcher and data feed alive in standby. No OCR, overlay,
    // advisor, live-feed or supervisor process until a client is present.
    bool standby;
    bool ActiveOrWaiting { get { return running || standby; } }
    int emptyChecks;
    static bool DefinitelyOffline() {
        try {
            LeagueAutoStart.LeagueProcesses snapshot;
            return LeagueAutoStart.ReadLeagueProcesses((uint)desktopSessionId, 0, null, out snapshot)
                && snapshot.Complete && !snapshot.Present;
        } catch (System.ComponentModel.Win32Exception) { return false; }
    }
    async void LeaveStandby() {
        if (!standby || busy || paused || closing || exitRequested) return;
        standby = false;
        await StartAssistant();
    }
    async void ReturnToStandby() {
        if (!running || busy || updatingData || closing || exitRequested || UpgradeHandoff.Pending || upgradeDownload!=null) return;
        if (!DefinitelyOffline()) return;
        busy = true;
        running = false;
        await Task.Run(delegate { StopOwnedHelpers(); });
        if (closing || IsDisposed) return;
        busy = false;
        if (!DefinitelyOffline()) { await StartAssistant(); return; }
        EnterStandby();
    }
    void EnterStandby() {
        paused = false;
        standby = true;
        emptyChecks = 0;
        dataUpdateBlocked = matchConfirmed = false;
        nextPresenceCheck = 0;
        SetScreen("ready");
        if (skin != null) skin.HeroSummary(null,0);
        Program.Log("standby: waiting for League");
    }
    bool checkingVersion, manualVersionCheck;
    Version pendingRelease;
    DateTime nextDataCheck=DateTime.MinValue;
    DateTime nextWindowModeCheck, nextConfigLookup;
    bool checkingWindowMode;
    string gameConfig;
    Size fixedFrame;
    bool movingFrame, fittingFrame, refitQueued;
    internal const int DesignWidth = 1120, DesignHeight = 640;
    // Use the original standalone layout, independent of League client visibility.
    const double DesktopScale = 9.0 / 8.0;

    internal AssistantWindow(bool visualPreview) : this(visualPreview, false) { }
    internal AssistantWindow(bool visualPreview, bool deferWindow) {
        preview = visualPreview;
        Text = "周大海斗助手";
        BackColor = Paper;
        AutoScaleMode = AutoScaleMode.None;
        FormBorderStyle = FormBorderStyle.None;
        HandleCreated += delegate {
            try { int rounded = 2; Native.DwmSetWindowAttribute(Handle,33,ref rounded,4); }
            catch (DllNotFoundException) { } catch (EntryPointNotFoundException) { }
        };
        Screen target = Screen.FromHandle(Native.GetForegroundWindow());
        fixedFrame = WindowSize(target.WorkingArea, MonitorScale(target));
        ClientSize = fixedFrame;
        MinimumSize = MaximumSize = fixedFrame;
        StartPosition = FormStartPosition.Manual;
        Location = new Point(target.WorkingArea.Left + (target.WorkingArea.Width - ClientSize.Width) / 2,
                             target.WorkingArea.Top + (target.WorkingArea.Height - ClientSize.Height) / 2);
        MaximizeBox = false; DoubleBuffered = true;
        Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
        tray = new NotifyIcon { Icon = Icon, Text = "周大海斗助手 · 正在准备", Visible = !preview };
        // This bridge never paints: it forwards native tray mouse/keyboard
        // menu activation after the canceled WinForms opening has unwound.
        var trayBridge=new ContextMenuStrip();
        trayBridge.Items.Add(new ToolStripMenuItem("周大海斗助手"));
        trayBridge.Opening+=delegate(object sender,System.ComponentModel.CancelEventArgs e) {
            e.Cancel=true;
            var anchor=TrayPopupAnchor.Capture(tray);
            if(!closing)BeginInvoke((Action)delegate {if(!closing){EnsureTrayMenu();trayMenu.OpenFromTray(anchor);}});
        };
        tray.ContextMenuStrip=trayBridge;
        tray.MouseClick += delegate(object sender, MouseEventArgs e) { if (e.Button == MouseButtons.Left) RestoreWindow(); };
        pulse = new System.Windows.Forms.Timer { Interval = 600 };
        pulse.Tick += delegate {
            if (removing) return;
            if (!closing && Program.UninstallRequest!=null && Program.UninstallRequest.WaitOne(0)) {
                RestoreWindow();
                skin.ShowPage("uninstall");
            }
            if (!closing) RefreshProcessPresence((DateTime.UtcNow-new DateTime(1970,1,1)).TotalSeconds);
            // The requester holds the upgrade lease until our exit or timeout.
            // Drop a stale request, and defer consuming a live one during writes.
            if (!closing && Program.RetireRequest!=null && !confirmingUpgrade && !UpgradeHandoff.Pending
                && upgradeDownload==null && !autoLaunchBusy && !updatingData && !EditingPlan && Program.RetireRequest.WaitOne(0)
                && UpgradeHandoff.InProgress) {
                exitRequested=true; Close(); return;
            }
            if (Program.ShowRequest != null && Program.ShowRequest.WaitOne(0)) RestoreWindow();
            if (!closing && running) RefreshHealth();
            if (UpgradeHandoff.Pending) ConfirmUpgrade();
            else if (!closing && !exitRequested) { RefreshReleaseNotice(); TryRetirement(); }
            if (!closing && Visible && WindowState == FormWindowState.Normal && skin!=null && skin.CurrentPage=="draft")
                skin.RefreshTeamPosition();
            if (!closing && Visible && WindowState == FormWindowState.Normal && skin!=null && skin.CurrentPage=="status") {
                skin.AdminStatus(playbookReader.Status,playbookReader.CanRetry);
                RefreshWindowMode();
            }
            if(!preview&&!closing&&(ActiveOrWaiting||paused)&&!busy) MaybeUpdateData();
        };
        if (!preview) pulse.Start();
        Resize += delegate { if (WindowState == FormWindowState.Minimized) HideToTray(); };
        FormClosing += OnClosing;
        VisibleChanged += delegate { UpdatePerfSubscription(); };
        perfTimer.Tick += delegate { RefreshPerformance(); };
        Shown += async delegate {
            if (preview || (incomingStarted && !Program.RolledBack)) return;
            if (UpgradeHandoff.Pending) {
                await StartIncoming();
            } else if (leagueAutoLaunch || (incomingStarted && Program.RolledBack)) CheckLaunchOnShow();
            else {
                StartupNotification.Notify(this, false, false);
                if (Program.RolledBack) skin.EndUpgrade("新版未能启动，已恢复原版本");
                await Task.WhenAll(CheckAndStart(false), UpdateAutoLaunch(null));
            }
        };
        SetScreen("checking");
        if (!deferWindow) EnsureSurface();
    }
    // A client launch may remain in the tray for several games. Build the two
    // WPF trees independently on the UI thread only when each is requested.
    void EnsureTrayMenu() {
        if (trayMenu != null) return;
        trayMenu=new LeagueTrayMenu(delegate { RestoreWindow(); },TogglePause,
            delegate { exitRequested=true;Close(); });
        trayMenu.SetState(currentTitle,paused,!busy&&(ActiveOrWaiting||paused),screen=="ready");
    }
    void EnsureSurface() {
        if (skin != null) return;
        skin = new LeagueSkin(Icon);
        var host = new System.Windows.Forms.Integration.ElementHost { Dock = DockStyle.Fill };
        // This host only ever has a solid backdrop. The interop translators
        // otherwise rasterize window-size background images on every resize.
        host.PropertyMap.Remove("BackColor");
        host.PropertyMap.Remove("BackgroundImage");
        host.PropertyMap.Remove("BackgroundImageLayout");
        host.BackColor = Paper;
        var surface = skin.ScaledSurface();
        var background = new System.Windows.Media.SolidColorBrush(
            System.Windows.Media.Color.FromArgb(Paper.A, Paper.R, Paper.G, Paper.B));
        background.Freeze();
        surface.Background = background;
        host.Child = surface;
        Controls.Add(host);
        skin.Primary.View.Click += delegate { PrimaryAction(); };
        skin.Settings.View.Click += delegate {
            try { Process.Start(new ProcessStartInfo("ms-settings:regionlanguage") { UseShellExecute = true }); }
            catch (Exception error) { Program.Log("settings: " + error.Message); SetScreen("error"); }
        };
        skin.Minimize.Click += delegate { HideToTray(); };
        skin.Close.Click += delegate { HideToTray(); };
        if (LeagueAutoStart.IsManagedDesktop) skin.RequestUpgrade=RequestUpgrade;
        skin.RemoveAssistant=RemoveAssistant;
        // Warm on navigation intent. Direct navigation still calls library.Open().
        skin.NavLibrary.MouseEnter += delegate { if (!preview && !closing) skin.PrepareLibrary(); };
        skin.NavLibrary.GotKeyboardFocus += delegate { if (!preview && !closing) skin.PrepareLibrary(); };
        skin.NavStatus.Click += delegate { nextConfigLookup = nextWindowModeCheck = DateTime.MinValue; };
        Activated += delegate {
            nextWindowModeCheck = DateTime.MinValue;
            if (String.IsNullOrEmpty(gameConfig)) nextConfigLookup = DateTime.MinValue;
        };
        skin.Caption.MouseLeftButtonDown += delegate(object sender, System.Windows.Input.MouseButtonEventArgs click) {
            if (click.ClickCount != 1) return;
            Native.ReleaseCapture(); Native.SendMessage(Handle, 0xA1, new IntPtr(2), IntPtr.Zero);
        };
        skin.NavSettings.Click += delegate {
            ShowChoiceSettings(ReadShortcutSettings());
        };
        skin.ChangePreference = SavePreference;
        skin.NavChoiceLight.Click += delegate { ShowChoiceSettings(ReadShortcutSettings()); };
        skin.NavGameBadge.Click += delegate { ShowChoiceSettings(ReadShortcutSettings()); };
        foreach(var option in new [] {skin.PortraitOnCards,skin.HoverBlueEdge,skin.RecommendationSound,skin.DraftRankFrame}) {
            option.Checked += SaveChoiceSettings;
            option.Unchecked += SaveChoiceSettings;
        }
        skin.DraftRankFrameWidth.ValueChanged += SaveChoiceSettings;
        skin.NavAutoLaunch.Click += async delegate {
           
            skin.ShowPage("autolaunch");
            await UpdateAutoLaunch(null);
        };
        skin.AutoLaunchToggle.Click += async delegate { await UpdateAutoLaunch(skin.AutoLaunchToggle.IsChecked == true); };
        skin.AutoLaunchDetect.Click += async delegate {
            await Task.WhenAll(UpdateAutoLaunch(offerLinkRepair ? (bool?)true : null), CheckAndStart(false, true));
        };
        skin.AutoExitToggle.Click += async delegate { await UpdateAutoLaunch(null, skin.AutoExitToggle.IsChecked == true); };
        skin.Pause.Click += async delegate { await TogglePause(); };
        skin.HomeAction("WindowMode").Click += delegate {
            if (closing || checkingWindowMode) return;
            nextConfigLookup=nextWindowModeCheck=DateTime.MinValue;
            RefreshWindowMode(true);
        };
        skin.HomeAction("Launch").Click += async delegate {
            if (!skin.AutoLaunchToggle.IsEnabled) return;
            // Only an explicit enable or repair may change the saved preference.
            await UpdateAutoLaunch(skin.RequestLinkEnable ? (bool?)true : null);
        };
        skin.HomeAction("Ocr").Click += delegate {
            if (closing || preview || busy || upgradeDownload!=null || UpgradeHandoff.Pending) return;
            var action=screen=="policy"?skin.Settings.View:skin.OcrAction;
            if (action.IsEnabled) action.RaiseEvent(new System.Windows.RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
        };
        skin.HomeAction("Admin").Click += delegate {
            if (closing || preview || upgradeDownload!=null || UpgradeHandoff.Pending) return;
            playbookReader.Retry();
            skin.AdminStatus(playbookReader.Status,playbookReader.CanRetry);
        };
        skin.HomeAction("Data").Click += delegate {
            if (closing || preview) return;
            if (!skin.CanRetryData) { skin.ButtonForData.RaiseEvent(new System.Windows.RoutedEventArgs(System.Windows.Controls.Button.ClickEvent)); return; }
            if (updatingData || busy || pendingRelease!=null || upgradeDownload!=null || UpgradeHandoff.Pending) {
                skin.DataNotice("当前任务完成后可重新检查。"); return;
            }
            if (gamePresent || (running && (screen!="ready" || dataUpdateBlocked))) {
                manualDataQueued=true;
                skin.DataNotice("本次运行将在空闲时重新检查。",true); return;
            }
            MaybeUpdateData(true);
        };
        skin.OcrAction.Click += async delegate {
           
            bool install = screen == "missing" || screen == "cancelled" || screen == "denied" || screen == "download" || screen == "failed";
            await CheckAndStart(install, true);
        };
        SetUpCardLayouts();
        skin.NavPerformance.Click += delegate { UpdatePerfSubscription(); };
        ((System.Windows.FrameworkElement)skin.View.FindName("PerformanceView")).IsVisibleChanged += delegate { UpdatePerfSubscription(); };
        skin.PerfContinue.Click += delegate { UpdatePerfSubscription(); };
        ApplyScreen(screen);
        skin.AdminStatus(playbookReader.Status,playbookReader.CanRetry);
        if (running && screen=="ready") UpdateGameState((DateTime.UtcNow-new DateTime(1970,1,1)).TotalSeconds);
        ApplyCommittedLink();
        if (checkingVersion) skin.BeginVersionCheck();
        else if (lastVersion!=null) skin.ShowVersionResult(lastVersion, false);
        if (UpgradeHandoff.Pending) { skin.BeginUpgrade(); skin.ShowUpgradeProgress(100); }
        else if (upgradeDownload!=null) { skin.BeginUpgrade(); skin.ShowUpgradeProgress(lastDownloadPercent); }
        RefreshDataView(null,lastDataError);
    }
    bool incomingStarted, launchCheckDeferred;
    Tuple<LeagueAutoStart.LinkState,string> committedLink;
    void ApplyCommittedLink() {
        // A hidden upgrade can finish before the window exists. Reuse the verified
        // task and client path once, without a second registration or task write.
        if (skin==null || committedLink==null) return;
        var state=committedLink.Item1;
        autoLaunchEnabled=state.Enabled;
        skin.AutoLaunchStatus(state.Enabled,committedLink.Item2,state.Repair,state.Text);
        skin.AutoExitStatus(autoExitEnabled);
        committedLink=null;
    }
    async void CheckLaunchOnShow() {
        // Shown fires once. If the original desktop stays after a failed download,
        // resume the skipped check when the download releases its guard.
        launchCheckDeferred=upgradeDownload!=null;
        if (!launchCheckDeferred && !closing && !exitRequested && !IsDisposed && skin!=null)
            await UpdateAutoLaunch(null);
    }
    internal static bool KeepUpgradeHidden() {
        if (UpgradeHandoff.Pending && UpgradeHandoff.Incoming.RequestedTray()) return true;
        bool client; int pid;
        try { return !TryDesktopPresence(out client,out pid) || pid!=0; }
        catch { return true; }
    }
    internal void BeginHiddenUpgrade() {
        ShowInTaskbar=false;
        if (!IsHandleCreated) CreateHandle();
        BeginInvoke((MethodInvoker)(async delegate {
            if (closing || IsDisposed) return;
            if (Program.RolledBack) {
                if (incomingStarted) return;
                incomingStarted=true;
                Program.Log("upgrade rollback: restored to tray");
                StartupNotification.NotifyRollback(this,RestoreWindow);
                await CheckAndStart(false);
                return;
            }
            await StartIncoming();
        }));
    }
    async Task StartIncoming() {
        if (incomingStarted) return;
        incomingStarted=true;
        upgradeTimer.Start();
        if (skin!=null) { skin.BeginUpgrade(); skin.ShowUpgradeProgress(100); }
        await CheckAndStart(false);
        ConfirmUpgrade();
    }
    internal void BeginBackgroundLaunch() {
        leagueAutoLaunch = true;
        clientSeen = true;
        ShowInTaskbar = false;
        if (!IsHandleCreated) CreateHandle();
        BeginInvoke((MethodInvoker)(async delegate {
            if (closing || IsDisposed) return;
            StartupNotification.Notify(this, false, true);
            await CheckAndStart(false);
        }));
    }
    // Both startup paths run on the UI thread. A manual click while the startup
    // request is pending asks for its result without starting a second request.
    CancellationTokenSource upgradeDownload;
    Task<UpgradeHandoff> preparingUpgrade;
    bool confirmingUpgrade;
    volatile bool retirementQueued;
    int retirementAttempts, lastDownloadPercent;
    DateTime retryRetirementAfter;
    bool EditingPlan { get { return skin!=null && skin.EditingPlan; } }
    bool CanRestartForUpgrade() {
        // Opening a newer assistant is also supported in a live match. Serialize
        // the assistant's own writes; never close the game or change its files.
        return !closing && !removing && !exitRequested && !busy && !autoLaunchBusy && !confirmingUpgrade && !EditingPlan;
    }
    void ShowUpgradeResult(string message,bool installed=false) {
        return; // Updates are distributed manually by the maintainer.
        if (skin!=null) skin.EndUpgrade(message,installed);
        StartupNotification.UpdateRelease(message);
        if (!Visible && !StartupNotification.IsShowing && !closing && !IsDisposed) {
            Version version=installed ? new Version(Application.ProductVersion) :
                (lastVersion==null ? null : lastVersion.Available);
            if (version!=null) {
                StartupNotification.NotifyRelease(this,version,RestoreWindow);
                StartupNotification.UpdateRelease(message);
            }
        }
    }
    async void RequestUpgrade() {
        return; // Updates are distributed manually by the maintainer.
        if (preview || closing || exitRequested || checkingVersion || UpgradeHandoff.Pending || upgradeDownload!=null
            || lastVersion==null || lastVersion.Available==null || !LeagueAutoStart.IsManagedDesktop) return;
        if (!CanRestartForUpgrade()) {
            pendingRelease=lastVersion.Available;
            if (EditingPlan) skin.EndUpgrade("保存或取消套路编辑后自动更新");
            return;
        }
        pendingRelease=null;
        var offer=lastVersion;
        var target=offer.Available;
        lastDownloadPercent=0;
        var cancel=upgradeDownload=new CancellationTokenSource();
        if (skin!=null) skin.BeginUpgrade();
        StartupNotification.NotifyRelease(this,target,RestoreWindow);
        var progress=new Progress<int>(delegate(int percent) {
            if (closing || IsDisposed || upgradeDownload!=cancel) return;
            lastDownloadPercent=percent;
            if (skin!=null) skin.ShowUpgradeProgress(percent);
            StartupNotification.UpdateRelease(percent>=100 ? "已校验，正在准备重启助手" :
                percent<=0 ? "正在自动下载，完成后将重启助手" : "正在下载 "+percent+"%，完成后将重启助手");
        });
        UpgradeHandoff prepared=null;
        try {
            // A startup data sync owns the worker job. Wait for its bounded
            // operation without asking for a second click or overlapping I/O.
            if (updatingData) {
                if (skin!=null) skin.WaitForDataSync();
                StartupNotification.UpdateRelease("数据同步完成后将自动更新助手");
            }
            while (updatingData || !CanRestartForUpgrade()) await Task.Delay(250,cancel.Token);
            cancel.Token.ThrowIfCancellationRequested();
            preparingUpgrade=Task.Run(delegate {
                return UpgradeHandoff.Prepare(target,((IProgress<int>)progress).Report,cancel.Token,offer);
            });
            prepared=await preparingUpgrade;
            if (closing || IsDisposed || exitRequested) return;
            // Never force a tray-only launch or an active game back to the foreground.
            if (!CanRestartForUpgrade()) { ShowUpgradeResult("助手正忙，已保留当前版本"); return; }
            if (!Visible || gamePresent) prepared.KeepInTray();
            ShowUpgradeResult("已校验，正在重启…");
            Program.Log("upgrade prepared "+target);
            UpgradeHandoff.Outgoing=prepared;
            prepared=null;
            exitRequested=true;
            Close();
        } catch (Exception error) {
            Program.Log("upgrade failed: "+error.GetType().Name+" "+error.Message);
            if (!closing && !IsDisposed) ShowUpgradeResult(error is AssistantUpdate.UpdateFailure ? error.Message :
                error is TimeoutException ? "更新超时，请重试" :
                error is InvalidDataException && error.Message=="本地更新文件校验失败。" ?
                "本地版本文件冲突，请从发布页重新安装" : error is InvalidDataException ?
                "校验失败，已保留当前版本" : "更新失败，已保留当前版本");
        } finally {
            if (prepared!=null) { prepared.Abort(); prepared.Dispose(); }
            preparingUpgrade=null;
            upgradeDownload=null;
            cancel.Dispose();
            if (launchCheckDeferred) CheckLaunchOnShow();
        }
    }
    readonly Stopwatch upgradeTimer=new Stopwatch();
    async void ConfirmUpgrade() {
        var transaction=UpgradeHandoff.Incoming;
        if (transaction==null || confirmingUpgrade || closing || exitRequested || IsDisposed) return;
        if (transaction.Cancelled || upgradeTimer.ElapsedMilliseconds>120000
            || (!busy && !running && screen!="checking" && screen!="starting")) {
            exitRequested=true;
            Close();
            return;
        }
        if (busy || !running || screen!="ready" || stable<2 || !IsHandleCreated) return;
        confirmingUpgrade=true;
        try {
            var verified=await Task.Run(delegate {
                if (transaction.Cancelled) throw new OperationCanceledException();
                return LeagueAutoStart.CommitUpgrade();
            });
            transaction.Accept();
            committedLink=verified;
            LeagueAutoStart.RegisterUninstall();
            Program.Log("upgrade committed");
        } catch (Exception error) {
            Program.Log("upgrade rollback: "+error.Message);
            exitRequested=true;
        } finally { confirmingUpgrade=false; }
        if (exitRequested) { Close(); return; }
        try { playbookReader.Start(); }
        catch (Exception error) { Program.Log("playbook reader: "+error.Message); }
        ReadLinkPreferences();
        ApplyCommittedLink();
        ShowUpgradeResult("已更新到 "+Application.ProductVersion,true);
        TryRetirement();
    }
    bool CanRetireNow() {
        return !preview && !closing && !removing && !exitRequested && !busy && !autoLaunchBusy && !linkRepair && !updatingData
            && !UpgradeHandoff.Pending && upgradeDownload==null && pendingRelease==null
            && (standby || (running && screen=="ready" && stable>=2));
    }
    async void TryRetirement() {
        if (retirementQueued || retirementAttempts>=3 || !CanRetireNow() || DateTime.UtcNow<retryRetirementAfter) return;
        retirementQueued=true;
        try {
            // The job is scheduled once per launch, with two bounded retries
            // for delayed process release. Never overlap a download or a rebind.
            await Task.Delay(2000);
            if (!CanRetireNow()) return;
            retirementAttempts++;
            bool done=await Task.Run(delegate {
                return ManagedRetirement.SweepOnce(delegate {
                    return !closing && !removing && !exitRequested && !updatingData && !autoLaunchBusy && upgradeDownload==null
                        && !UpgradeHandoff.InProgress;
                });
            });
            if (done) retirementAttempts=3;
        } catch (Exception error) { Program.Log("retirement: "+error.Message); }
        finally {
            retryRetirementAfter=DateTime.UtcNow.AddSeconds(retirementAttempts<=1 ? 15 : 60);
            retirementQueued=false;
        }
    }
    async void CheckVersion(bool manual) {
        return; // Updates are distributed manually by the maintainer.
        if (upgradeDownload!=null || UpgradeHandoff.Pending) return;
        if (closing || exitRequested || IsDisposed || (Program.RolledBack && !manual)) return;
        if (manual) manualVersionCheck = true;
        if (checkingVersion) return;
        checkingVersion = true;
        if (skin!=null) skin.BeginVersionCheck();
        var release = (AssemblyInformationalVersionAttribute)Attribute.GetCustomAttribute(
            Assembly.GetExecutingAssembly(), typeof(AssemblyInformationalVersionAttribute));
        string label = release == null ? null : release.InformationalVersion;
        var attempts = new List<string>();
        AssistantUpdate.Result result;
        try {
            result = await Task.Run(() => AssistantUpdate.InspectWithLog(label, attempts.Add));
        } catch (Exception error) {
            attempts.Add(error.GetType().Name);
            result = new AssistantUpdate.Result(AssistantUpdate.Failure(error), null, true);
        } finally { checkingVersion = false; }
        if (closing || exitRequested || IsDisposed) return;
        Program.Log("assistant update " + (manualVersionCheck ? "manual" : "startup") + " " + label + " | " +
            result.Message.Replace('\n',' ') + " | " + String.Join(" ",attempts));
        ApplyVersionResult(result, manualVersionCheck);
        manualVersionCheck = false;
    }
    void ApplyVersionResult(AssistantUpdate.Result result, bool manual) {
        return; // Updates are distributed manually by the maintainer.
        if (!result.Failed) {
            lastVersion = result;
            // One request per launch. A manual check sharing the same HTTP
            // request must not swallow an available release or launch it twice.
            pendingRelease = result.Available;
        }
        // The managed tray launch can finish before the first window exists.
        if (result.Failed && (lastVersion==null || lastVersion.Available==null)) lastVersion=result;
        if (skin != null) skin.ShowVersionResult(result, manual);
        if (result.Failed && !manual && !gamePresent && !preview && !closing)
            StartupNotification.NotifyCheckFailure(this,result.Message,RestoreWindow);
        if (!result.Failed && pendingRelease!=null && LeagueAutoStart.IsManagedDesktop && EditingPlan)
            skin.EndUpgrade("保存或取消套路编辑后自动更新");
    }
    void RefreshReleaseNotice() {
        return; // Updates are distributed manually by the maintainer.
        if (UninstallVisible || pendingRelease==null || preview || closing || exitRequested || checkingVersion || UpgradeHandoff.InProgress
            || UpgradeHandoff.Pending || upgradeDownload!=null || !CanRestartForUpgrade()) return;
        if (LeagueAutoStart.IsManagedDesktop) {
            RequestUpgrade();
            return;
        }
        if (skin==null || StartupNotification.IsShowing) return;
        StartupNotification.NotifyRelease(this,pendingRelease,delegate {
            if (!closing && !exitRequested && !IsDisposed) { RestoreWindow(); skin.VisitRelease(); }
        });
        StartupNotification.UpdateRelease("点击打开官方发布页下载新版");
        pendingRelease=null;
    }
    internal void OnClientExited() {
        try {
            BeginInvoke((MethodInvoker)delegate {
                if (closing || removing || IsDisposed || !leagueAutoLaunch) return;
                // Give a restarting client or a still-running game time to take over.
                nextPresenceCheck = 0;
                RefreshProcessPresence((DateTime.UtcNow-new DateTime(1970,1,1)).TotalSeconds);
            });
        } catch (Exception error) {
            Program.Log("league auto-exit check: " + error.Message);
        }
    }
    void ReadLinkPreferences() {
        // Keep the last known choices when Windows cannot report the task state.
        try { autoLaunchEnabled = LeagueAutoStart.WantsClient(); }
        catch (Exception error) { Program.Log("launch preference: " + error.Message); }
        try { autoExitEnabled = LeagueAutoStart.IsExitWithLeagueEnabled(); }
        catch (Exception error) { Program.Log("exit preference: " + error.Message); }
    }
    async Task UpdateAutoLaunch(bool? request, bool? exitRequest = null, bool showIssue = false) {
        if (preview || closing || autoLaunchBusy || UpgradeHandoff.Pending || upgradeDownload!=null) return;
        autoLaunchBusy = true;
        skin.AutoLaunchToggle.IsEnabled = false;
        skin.AutoLaunchDetect.IsEnabled = false;
        skin.AutoExitToggle.IsEnabled = false;
        ReadLinkPreferences();
        skin.AutoExitStatus(exitRequest ?? autoExitEnabled);
        skin.AutoLaunchStatus(request ?? autoLaunchEnabled, "正在定位 LeagueClient.exe…", false, "正在核验");
        string image = null;
        try {
            var status = await Task.Run(delegate {
                if (exitRequest.HasValue) LeagueAutoStart.SetExitWithLeague(exitRequest.Value);
                image = LeagueAutoStart.ClientImage();
                var link = LeagueAutoStart.SyncLink(request, image);
                return Tuple.Create(link, LeagueAutoStart.IsExitWithLeagueEnabled());
            });
            autoLaunchEnabled = status.Item1.Enabled;
            autoExitEnabled = status.Item2;
            if (!closing && !IsDisposed) {
                linkRepair = offerLinkRepair = status.Item1.Repair;
                skin.AutoLaunchDetect.Content = linkRepair ? "恢复联动" : "重新检测";
                System.Windows.Automation.AutomationProperties.SetName(skin.AutoLaunchDetect,(string)skin.AutoLaunchDetect.Content);
                skin.AutoLaunchStatus(autoLaunchEnabled, image, linkRepair, status.Item1.Text);
                skin.AutoExitStatus(autoExitEnabled);
                if (showIssue && linkRepair) { skin.ShowPage("autolaunch"); }
            }
        } catch (Exception error) {
            Program.Log("league autostart: " + error.Message);
            if (!closing && !IsDisposed) {
                ReadLinkPreferences();
                linkRepair = autoLaunchEnabled;
                offerLinkRepair = false;
                skin.AutoLaunchDetect.Content="重新检测";
                System.Windows.Automation.AutomationProperties.SetName(skin.AutoLaunchDetect,"重新检测");
                if (showIssue) { skin.ShowPage("autolaunch"); }
                skin.AutoLaunchStatus(autoLaunchEnabled, image, true,
                    error is InvalidOperationException ? error.Message : "绑定未核实，请重新检测");
                skin.AutoExitStatus(autoExitEnabled);
            }
        } finally {
            autoLaunchBusy = false;
            if (!closing && !IsDisposed) {
                skin.AutoLaunchToggle.IsEnabled = true;
                skin.AutoLaunchDetect.IsEnabled = true;
                skin.AutoExitToggle.IsEnabled = true;
            }
        }
    }
    internal static double ContentScale(double logicalWidth, double logicalHeight) {
        return Math.Min(logicalWidth / DesignWidth, logicalHeight / DesignHeight);
    }
    internal static Size WindowSize(Rectangle work, double dpiScale) {
        // Keep the design scale unless the current work area needs a smaller frame.
        double width = DesignWidth * dpiScale * DesktopScale;
        double height = DesignHeight * dpiScale * DesktopScale;
        int margin = (int)Math.Round(48 * dpiScale);
        int roomX = Math.Max(1, work.Width - margin), roomY = Math.Max(1, work.Height - margin);
        double fit = Math.Min(1.0, Math.Min(roomX / width, roomY / height));
        return new Size(Math.Max(1, (int)Math.Round(width * fit)), Math.Max(1, (int)Math.Round(height * fit)));
    }
    static double MonitorScale(Screen screen) {
        try {
            var point=new TrayNative.Point {x=screen.Bounds.Left+screen.Bounds.Width/2,y=screen.Bounds.Top+screen.Bounds.Height/2};
            uint x,y;
            if(Native.GetDpiForMonitor(TrayNative.MonitorFromPoint(point,2),0,out x,out y)==0&&x>=72)return x/96.0;
        } catch(DllNotFoundException){}catch(EntryPointNotFoundException){}
        return TrayNative.SystemScale();
    }
    internal static Rectangle FitFrame(Rectangle bounds, Rectangle area, double scale) {
        var desired = WindowSize(area, scale);
        int x = bounds.X + (bounds.Width - desired.Width) / 2;
        int y = bounds.Y + (bounds.Height - desired.Height) / 2;
        if (!area.IntersectsWith(bounds)) {
            x = area.X + (area.Width - desired.Width) / 2;
            y = area.Y + (area.Height - desired.Height) / 2;
        }
        return new Rectangle(Math.Max(area.Left, Math.Min(area.Right - desired.Width, x)),
                             Math.Max(area.Top, Math.Min(area.Bottom - desired.Height, y)),
                             desired.Width, desired.Height);
    }
    void FitCurrentScreen() {
        if (movingFrame || fittingFrame || closing || preview || IsDisposed || !Visible ||
            WindowState != FormWindowState.Normal || fixedFrame.IsEmpty) return;
        Screen target = Screen.FromRectangle(Bounds);
        Rectangle next = FitFrame(Bounds, target.WorkingArea, MonitorScale(target));
        if (next == Bounds && MinimumSize == next.Size && MaximumSize == next.Size) return;
        fittingFrame = true;
        try {
            SuspendLayout();
            fixedFrame = next.Size;
            MinimumSize = Size.Empty;
            MaximumSize = Size.Empty;
            Bounds = next;
            MinimumSize = MaximumSize = fixedFrame;
        } finally {
            fittingFrame = false;
            ResumeLayout(true);
        }
    }
    void ScheduleScreenFit() {
        if (refitQueued || movingFrame || fittingFrame || closing || preview || !IsHandleCreated ||
            IsDisposed || Disposing || fixedFrame.IsEmpty || !Visible) return;
        refitQueued = true;
        BeginInvoke((MethodInvoker)delegate {
            refitQueued = false;
            FitCurrentScreen();
        });
    }
    protected override void SetClientSizeCore(int width, int height) {
        // WinForms caches the requested client size even when the outer bounds are locked.
        if (!fixedFrame.IsEmpty) { width = fixedFrame.Width; height = fixedFrame.Height; }
        base.SetClientSizeCore(width, height);
    }
    protected override void WndProc(ref Message message) {
        const int WM_SYSCOMMAND = 0x0112, WM_NCLBUTTONDBLCLK = 0x00A3, WM_DPICHANGED = 0x02E0;
        const int SC_SIZE = 0xF000, SC_MAXIMIZE = 0xF030, HTCAPTION = 2;
        int command = (int)(message.WParam.ToInt64() & 0xFFF0);
        if ((message.Msg == WM_SYSCOMMAND && (command == SC_SIZE || command == SC_MAXIMIZE)) ||
            (message.Msg == WM_NCLBUTTONDBLCLK && message.WParam.ToInt64() == HTCAPTION)) {
            message.Result = IntPtr.Zero;
            return;
        }
        const int WM_ENTERSIZEMOVE = 0x0231, WM_EXITSIZEMOVE = 0x0232;
        const int WM_DISPLAYCHANGE = 0x007E, WM_SETTINGCHANGE = 0x001A, SPI_SETWORKAREA = 47;
        if (message.Msg == WM_ENTERSIZEMOVE) movingFrame = true;
        base.WndProc(ref message);
        // WPF should see the DPI change. Fit once when the drag has actually ended,
        // including moves between monitors with equal DPI but different work areas.
        if (message.Msg == WM_EXITSIZEMOVE) movingFrame = false;
        if (message.Msg == WM_EXITSIZEMOVE || message.Msg == WM_DPICHANGED ||
            message.Msg == WM_DISPLAYCHANGE ||
            (message.Msg == WM_SETTINGCHANGE && message.WParam.ToInt64() == SPI_SETWORKAREA))
            ScheduleScreenFit();
    }

    internal void SetScreen(string value) {
        screen = value;
        if (!preview && !closing) RefreshProcessPresence((DateTime.UtcNow-new DateTime(1970,1,1)).TotalSeconds);
        if (value!="ready") matchConfirmed=false;
        ApplyScreen(screen);
    }
    void ApplyScreen(string value) {
        string detail, action;
        bool showSettings = false;
        switch (value) {
            case "ready":
                currentTitle = ConnectionLabel(null,false,!preview && clientPresent,!preview && gamePresent); detail = "";
                action = "收起到托盘"; break;
            case "paused":
                currentTitle = "助手已暂停"; detail = "继续运行后会自动识别选人和对局。";
                action = "继续运行"; break;
            case "missing": case "cancelled": case "denied": case "download": case "failed":
                currentTitle = value == "missing" ? "需要安装中文识别" : value == "download" ? "下载未完成" : value == "cancelled" ? "安装已取消" : "识别尚未就绪";
                detail = value == "missing" ? "由 Windows 下载简体中文识别组件。" : "确认网络和系统权限后可以重试。";
                action = "安装中文识别"; showSettings = true; break;
            case "policy": case "restart":
                currentTitle = value == "restart" ? "等待系统重启" : "下载受到限制";
                detail = value == "restart" ? "重启后重新打开助手即可。" : "请在 Windows 设置中检查语言组件。";
                action = "重新检测"; showSettings = true; break;
            case "installing":
                currentTitle = "正在安装中文识别"; detail = "请确认 Windows 权限提示，安装后自动继续。";
                action = "收起到托盘"; break;
            case "starting": case "recovering":
                currentTitle = value == "starting" ? "正在启动助手" : "正在恢复运行";
                detail = "正在准备识别与游戏内面板。";
                action = "收起到托盘"; break;
            case "stopping":
                currentTitle = "正在退出"; detail = "正在关闭识别与游戏内面板。";
                action = "正在停止…"; break;
            case "runtime-error":
                currentTitle = "推荐服务未能运行";
                detail = "请重新启动推荐服务。";
                action = "重新启动推荐"; break;
            case "error":
                currentTitle = "启动检查未完成";
                detail = "暂时无法确认运行环境，可重新检查。";
                action = "重新检测"; break;
            default:
                currentTitle = "正在检测环境"; detail = "检测完成后将自动开始运行。";
                action = "收起到托盘"; break;
        }
        if (skin != null) {
            skin.Status(value, environment != null && environment.ready);
            skin.CanPause(!busy && (ActiveOrWaiting || paused));
            skin.Primary.Enabled = value!="stopping";
            skin.Primary.Text = action;
            skin.Description.Text = detail;
            if(value=="ready")skin.Phase(gamePresent?3:clientPresent?1:0,null,environment!=null && environment.ready,gamePresent);
            skin.Settings.Visible = showSettings;
            if (value!="ready") skin.HeroSummary(null,0);
        }
        UpdateCaption();
    }
    void UpdateCaption() {
        // The tray retains its full sentence. The home view has independent phase and service labels.
        tray.Text = "周大海斗助手 · " + currentTitle;
        if (trayMenu!=null) trayMenu.SetState(currentTitle,paused,!busy&&(ActiveOrWaiting||paused),screen=="ready");
    }
    async void PrimaryAction() {
        if (closing) return;
        if (screen == "paused") { await TogglePause(); return; }
        if (screen == "ready" || screen == "recovering" || screen == "checking" || screen == "starting" || screen == "installing") { HideToTray(); return; }
        if (busy) return;
        if (screen == "runtime-error" && environment != null && environment.ready) { await StartAssistant(); return; }
        bool install = screen == "missing" || screen == "cancelled" || screen == "denied" || screen == "download" || screen == "failed";
        await CheckAndStart(install);
    }
    readonly PlaybookReader playbookReader=new PlaybookReader();
    async Task CheckAndStart(bool install, bool keepPaused = false) {
        if (busy || closing || removing) return;
        standby = false;
        if (!preview) {
            playbookReader.Prepare();
            if (!UpgradeHandoff.Pending) playbookReader.Start();
        }
        busy = true; SetScreen(install ? "installing" : "checking");
        CheckResult result = null;
        string report = Path.Combine(Program.Output, "desktop-check-" + Guid.NewGuid().ToString("N") + ".json");
        long owner = Handle.ToInt64();
        try {
            if (!File.Exists(Program.Python) || !File.Exists(Path.Combine(Program.Bundle, @"mvp\vision\desktop_backend.py")))
                throw new IOException("请先完整解压压缩包，再打开周大海斗助手。");
            Directory.CreateDirectory(Program.Output);
            result = await Task.Run(delegate {
                if (closing) return new CheckResult { state = "cancelled" };
                string args = "--report " + Program.Quote(report) + (install ? " --install --owner " + owner.ToString() : "");
                // Servicing is outside the helper Job. Closing our app must not
                // interrupt Windows installing a language capability.
                using (var process = install ? Process.Start(Program.PythonCommand("desktop_backend.py", args)) : job.Start(Program.PythonCommand("desktop_backend.py", args))) {
                    if (install) process.WaitForExit();
                    else if (!process.WaitForExit(65000)) { process.Kill(); throw new TimeoutException("环境检查超时"); }
                    var check = Program.ReadJson<CheckResult>(report);
                    if (check != null && check.timingsMs != null)
                        Program.Log("environment check ms: " + check.timingsMs);
                    return check;
                }
            });
        } catch (Exception error) { Program.Log("check: " + error.Message); result = new CheckResult { state = "error" }; }
        finally { try { File.Delete(report); } catch (Exception) { } }
        if (closing || IsDisposed) return;
        busy = false; environment = result;
        if (result != null && result.ready && keepPaused && paused) SetScreen("paused");
        else if (result != null && result.ready && running && supervisor != null && !supervisor.HasExited) SetScreen("ready");
        else if (result != null && result.ready && !running && !leagueAutoLaunch && !UpgradeHandoff.Pending
                && !clientPresent && !gamePresent && DefinitelyOffline()) EnterStandby();
        else if (result != null && result.ready) await StartAssistant();
        else SetScreen(result == null ? "error" : result.state ?? "error");
    }
    // A PID can refer to a new process after a crash or reboot. Never signal
    // an older portable assistant until its original process has been identified.
    internal static bool PreviousSupervisor(string pidPath, int pid) {
        if (pid <= 0 || !File.Exists(pidPath)) return false;
        try {
            DateTime written = File.GetLastWriteTimeUtc(pidPath);
            using (var process = Process.GetProcessById(pid)) {
                if (process.HasExited || process.StartTime.ToUniversalTime() > written) return false;
                string executable = process.MainModule.FileName;
                string name = Path.GetFileNameWithoutExtension(executable);
                if (!String.Equals(name,"python",StringComparison.OrdinalIgnoreCase)
                    && !String.Equals(name,"pythonw",StringComparison.OrdinalIgnoreCase)) return false;
                var folder = new DirectoryInfo(Path.GetDirectoryName(executable));
                if (folder.Parent == null || folder.Parent.Parent == null ||
                    !folder.Name.Equals("python",StringComparison.OrdinalIgnoreCase) ||
                    !folder.Parent.Name.Equals("runtime",StringComparison.OrdinalIgnoreCase) ||
                    !File.Exists(Path.Combine(folder.Parent.Parent.FullName,@"mvp\vision\start.py"))) return false;
                return !process.HasExited && File.GetLastWriteTimeUtc(pidPath)==written &&
                       File.ReadAllText(pidPath).Trim()==pid.ToString();
            }
        } catch (ArgumentException) { return false; }
          catch (InvalidOperationException) { return false; }
          catch (FileNotFoundException) { return false; }
    }
    async Task StartAssistant() {
        if (closing || busy) return;
        emptyChecks = 0;
        standby = paused = false; busy = true; SetScreen("starting");
        try {
            // Cooperate with an older portable run through its own STOP contract.
            // Never kill an arbitrary PID that might have been reused.
            await Task.Run(delegate {
                string pidPath = Path.Combine(Program.Output, "assistant.pid");
                int old;
                if (File.Exists(pidPath) && Int32.TryParse(File.ReadAllText(pidPath).Trim(), out old) && PreviousSupervisor(pidPath, old)) {
                    File.WriteAllText(Path.Combine(Program.Output, "STOP"), "");
                    var until = DateTime.UtcNow.AddSeconds(8);
                    while (PreviousSupervisor(pidPath, old) && DateTime.UtcNow < until) Thread.Sleep(100);
                    if (PreviousSupervisor(pidPath, old)) throw new IOException("上一个助手尚未退出，请稍后重试。");
                }
            });
            if (closing) return;
            Directory.CreateDirectory(Program.Output);
            var start=Program.PythonCommand("start.py", "");
            playbookReader.Attach(start);
            supervisor = job.Start(start);
            startedAt = faultSince = DateTime.UtcNow;
            lastHeartbeat = null; stable = 0; running = true;
            Program.Log("supervisor started: " + supervisor.Id);
        } catch (Exception error) { Program.Log("start: " + error.Message); running = false; SetScreen("runtime-error"); }
        finally { busy = false; }
    }
    static bool Healthy(Health health, int supervisorPid, double now) {
        if (health == null || health.pid != supervisorPid || health.state != "running"
            || !(health.wall <= now + 2 && now - health.wall < 7)
            || health.workers == null || health.workers.Length != 4) return false;
        for (int i = 0; i < health.workers.Length; i++) {
            Worker worker = health.workers[i];
            if (worker == null || !worker.alive || worker.pid <= 0 || worker.pid == supervisorPid) return false;
            for (int j = 0; j < i; j++)
                if (health.workers[j].pid == worker.pid) return false;
            if (!Program.Alive(worker.pid)) return false;
        }
        return true;
    }
    static bool SameWorkers(Health a, Health b) {
        if (a == null) return false;
        for (int i = 0; i < b.workers.Length; i++)
            if (a.workers[i].pid != b.workers[i].pid) return false;
        return true;
    }
    void RefreshHealth() {
        try {
            if (supervisor == null || supervisor.HasExited) { FailRuntime(); return; }
            var health = Program.ReadJson<Health>(Path.Combine(Program.Output, "assistant-health.json"));
            double now = (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds;
            bool good = Healthy(health, supervisor.Id, now);
            if (!good) {
                stable = 0;
            } else if (lastHeartbeat == null || health.wall != lastHeartbeat.wall) {
                stable = SameWorkers(lastHeartbeat, health) ? Math.Min(2, stable + 1) : 1;
                lastHeartbeat = health;
                if (stable >= 2 && screen != "ready") { SetScreen("ready"); }
            }
            // A stalled UI timer can miss a worker exit and only see its replacement.
            if (stable < 2 && screen == "ready") { faultSince = DateTime.UtcNow; SetScreen("recovering"); }
            if (stable >= 2 && good) { faultSince = DateTime.UtcNow; UpdateGameState(now); }
            if (screen != "ready" && (DateTime.UtcNow - faultSince).TotalSeconds > 35) FailRuntime();
        } catch (IOException) { if ((DateTime.UtcNow - faultSince).TotalSeconds > 35) FailRuntime(); }
          catch (UnauthorizedAccessException) { FailRuntime(); }
          catch (SerializationException) { if ((DateTime.UtcNow - faultSince).TotalSeconds > 35) FailRuntime(); }
          catch (XmlException) { if ((DateTime.UtcNow - faultSince).TotalSeconds > 35) FailRuntime(); }
          catch (ArgumentException) { FailRuntime(); }
    }
    async void FailRuntime() {
        if (closing || busy) return;
        busy = true; running = false; SetScreen("stopping");
        await Task.Run(delegate { StopOwnedHelpers(); });
        if (closing || IsDisposed) return;
        busy = false; SetScreen("runtime-error");
    }
    double nextPresenceCheck;
    bool clientPresent, gamePresent;
    int gamePid;
    static readonly int desktopSessionId = CurrentSessionId();
    static int CurrentSessionId() {
        using (var process = Process.GetCurrentProcess()) return process.SessionId;
    }
    static int SessionProcessId(string name) {
        Process[] processes = Process.GetProcessesByName(name);
        try {
            foreach (var process in processes) {
                try { if (process.SessionId == desktopSessionId) return process.Id; }
                catch (InvalidOperationException) { }
            }
        } finally { foreach (var process in processes) process.Dispose(); }
        return 0;
    }
    static bool TryDesktopPresence(out bool client, out int pid) {
        // Take the same session-scoped snapshot as the launch watcher. The
        // status timer does not need process handles or executable paths.
        LeagueAutoStart.LeagueProcesses sample;
        LeagueAutoStart.ReadLeagueProcesses((uint)desktopSessionId, 0, null, out sample);
        client = sample.Client;
        pid = sample.GamePid;
        if (sample.Complete) return true;
        // An incomplete snapshot can prove presence, never absence. Cross-check
        // missing entries through the previous API for restricted environments.
        try {
            if (!client) client = SessionProcessId("LeagueClientUx") != 0 || SessionProcessId("LeagueClient") != 0;
            if (pid == 0) pid = SessionProcessId("League of Legends");
            return true;
        } catch (System.ComponentModel.Win32Exception) {
            return false;
        }
    }
    internal static bool ConfirmClientExit(ref bool seen, ref int misses, bool client, bool game) {
        if (client || game) { seen = true; misses = 0; return false; }
        if (!seen || ++misses < 2) return false;
        seen = false;
        misses = 0;
        return true;
    }
    void RefreshProcessPresence(double now) {
        if (now < nextPresenceCheck) return;
        nextPresenceCheck = standby ? now : now + 2;
        try {
            bool client;
            int pid;
            if (!TryDesktopPresence(out client, out pid)) {
                absentSamples = emptyChecks = 0;
                if (standby) LeaveStandby();
                return;
            }
            if (pid!=gamePid) {
                matchConfirmed=false;
                RetireGameEvidence();
            }
            if (client!=clientPresent || pid!=gamePid)
                nextConfigLookup = nextWindowModeCheck = DateTime.MinValue;
            clientPresent=client;
            gamePid=pid;
            gamePresent=pid!=0;
            if (clientPresent || gamePresent) {
                emptyChecks = 0;
                if (standby) LeaveStandby();
            } else if (running && !busy && screen=="ready" && ++emptyChecks >= 3
                       && (!clientSeen || !LeagueAutoStart.IsExitWithLeagueEnabled())) {
                emptyChecks = 0;
                ReturnToStandby();
            }
            if (!preview && !closing && !removing && !UninstallVisible && !EditingPlan && !exitRequested && upgradeDownload==null && !UpgradeHandoff.Pending &&
                ConfirmClientExit(ref clientSeen, ref absentSamples, clientPresent, gamePresent)) {
                if (!LeagueAutoStart.IsExitWithLeagueEnabled()) return;
                Program.Log("desktop exit: League client and game closed");
                clientExitRequested = exitRequested = true;
                Close();
            }
        } catch (System.ComponentModel.Win32Exception) { if (standby) LeaveStandby(); }
    }
    // Read the saved preference, never guess from the lobby window's dimensions.
    internal static int? ReadWindowMode(string path) {
        if (String.IsNullOrWhiteSpace(path)) return null;
        try {
            using (var file=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
            using (var reader=new StreamReader(file)) {
                if (file.Length>1024*1024) return null;
                int? mode=null;
                string line;
                while ((line=reader.ReadLine())!=null) {
                    int eq=line.IndexOf('=');
                    if (eq<0 || !String.Equals(line.Substring(0,eq).Trim(),"WindowMode",StringComparison.OrdinalIgnoreCase)) continue;
                    string value=line.Substring(eq+1).Split(';','#')[0].Trim();
                    if (mode.HasValue || value.Length!=1 || value[0]<'0' || value[0]>'2') return null;
                    mode=value[0]-'0';
                }
                return mode;
            }
        } catch (IOException) { } catch (UnauthorizedAccessException) { }
        return null;
    }
    async void RefreshWindowMode(bool manual=false) {
        var now=DateTime.UtcNow;
        if (checkingWindowMode || now<nextWindowModeCheck) return;
        checkingWindowMode=true;
        if(manual) {
            skin.HomeAction("WindowMode").Content="检测中";
            skin.HomeAction("WindowMode").IsEnabled=false;
        }
        nextWindowModeCheck=now.AddSeconds(3);
        bool locate=now>=nextConfigLookup;
        if (locate) nextConfigLookup=now.AddSeconds(60);
        string path=gameConfig;
        int? mode=null;
        try {
            mode=await Task.Run(delegate {
                if (locate) path=LeagueAutoStart.DisplayConfig();
                return ReadWindowMode(path);
            });
            gameConfig=path;
        } catch (Exception) { gameConfig=null; }
        finally { checkingWindowMode=false; }
        if (!closing && !IsDisposed) {
            skin.WindowModeStatus(mode);
            if(manual) {
                var button=skin.HomeAction("WindowMode");
                button.Content="重新检测";
                button.IsEnabled=true;
                skin.WindowRechecked();
            }
        }
    }
    internal static int GamePhaseIndex(string state, bool fresh, bool client, bool game) {
        if (game) return fresh && (state=="in_game" || state=="death") ? 4 : 3;
        if (!client) return 0;
        if (fresh && state=="champ_select") return 2;
        if (fresh && (state=="loading" || state=="waiting")) return 3;
        return 1;
    }
    static readonly string[] TrayLabels={"英雄联盟客户端未打开","客户端已打开，未进入对局","英雄选择中","加载中","对局中"};
    internal static string ConnectionLabel(string state, bool fresh, bool client, bool game) {
        return TrayLabels[GamePhaseIndex(state,fresh,client,game)];
    }
    internal static bool BlocksDataUpdate(string state, bool fresh, bool game) {
        return game || (fresh && (state=="champ_select" || state=="loading" || state=="waiting"
                                  || state=="in_game" || state=="death"));
    }
    System.Collections.Generic.Dictionary<string,string> heroLabels;
    string HeroLabel(string raw) {
        if(String.IsNullOrWhiteSpace(raw))return null;
        if(heroLabels==null) {
            heroLabels=new System.Collections.Generic.Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
            try {
                var file=Path.Combine(Program.Bundle,@"mvp\data\champion-names.json");
                foreach(var pair in new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<System.Collections.Generic.Dictionary<string,HeroName>>(File.ReadAllText(file,Encoding.UTF8))){
                    heroLabels[pair.Key]=pair.Value.zh;
                    heroLabels[pair.Value.id.ToString()]=pair.Value.zh;
                }
            }catch(Exception error){Program.Log("hero labels: "+error.Message);}
        }
        string zh;return heroLabels.TryGetValue(raw,out zh)?zh:raw;
    }
    sealed class HeroName { public string zh {get;set;} public int id {get;set;} }
    // Called from the UI timer. Only the last JSON line matters, and several
    // ticks can see the same heartbeat. Avoid decoding the whole tail to UTF-16.
    readonly byte[] stateTail=new byte[16384];
    readonly byte[] lastStateLine=new byte[16384];
    readonly DataContractJsonSerializer stateReader=new DataContractJsonSerializer(typeof(GameState));
    int lastStateLength;
    GameState lastState;
    internal GameState ReadLatestState(string path) {
        int end=0;
        using (var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete,1)) {
            long length=stream.Length;
            int count=(int)Math.Min(length,stateTail.Length);
            stream.Position=length-count;
            while(end<count) {
                int n=stream.Read(stateTail,end,count-end);
                if(n==0) return null; // File rotated or truncated during this tick.
                end+=n;
            }
        }
        while(end>0 && (stateTail[end-1]==10 || stateTail[end-1]==13 || stateTail[end-1]==32 || stateTail[end-1]==9)) --end;
        if(end==0 || stateTail[end-1]!='}') return null;
        int start=end;
        while(start>0 && stateTail[start-1]!=10) --start;
        if(end-start>=3 && stateTail[start]==0xef && stateTail[start+1]==0xbb && stateTail[start+2]==0xbf) start+=3;
        int size=end-start;
        if(lastState!=null && size==lastStateLength) {
            int i=0;
            while(i<size && stateTail[start+i]==lastStateLine[i]) ++i;
            if(i==size) return lastState;
        }
        using(var memory=new MemoryStream(stateTail,start,size,false)) {
            var state=(GameState)stateReader.ReadObject(memory);
            Buffer.BlockCopy(stateTail,start,lastStateLine,0,size);
            lastStateLength=size;
            lastState=state;
            return state;
        }
    }
    // A pid rollover may outlive the old final line. Do not acknowledge that
    // same live/launch sample as evidence for a second process. A newer
    // event arriving in the same tick is accepted immediately.
    double observedGameWall=Double.NegativeInfinity, retiredGameWall=Double.NegativeInfinity;
    void RetireGameEvidence() {
        if (gamePid!=0) retiredGameWall=Math.Max(retiredGameWall,observedGameWall);
        observedGameWall=Double.NegativeInfinity;
    }
    const double DisplayEvidenceSeconds=12.0; // overlay_policy.DisplayPolicy.STATE_TTL
    void UpdateGameState(double now) {
        RefreshProcessPresence(now);
        if (!running || screen!="ready") return;
        GameState state=null;
        try { state=ReadLatestState(Path.Combine(Program.Output,"states.jsonl")); }
        catch(IOException) { } catch(UnauthorizedAccessException) { } catch(SerializationException) { } catch(XmlException) { }
        // The event file is append-only across restarts. Exclude the previous run.
        bool fresh=state!=null && now>=state.wall && now-state.wall<15
            && state.wall>=(startedAt-new DateTime(1970,1,1)).TotalSeconds;
        string raw=fresh ? state.state : null;
        dataUpdateBlocked=BlocksDataUpdate(raw,fresh,gamePresent);
        // Retain the original 15-second update fence above. Only UI evidence
        // and the match latch depend on the observed game process.
        if (now<observedGameWall || now<retiredGameWall) {
            // The local clock moved backward. A future watermark cannot
            // prove ownership of a new event. 'fresh' already excludes future rows.
            observedGameWall=retiredGameWall=Double.NegativeInfinity;
        }
        if (fresh && (raw=="loading" || raw=="waiting" || raw=="in_game" || raw=="death")) {
            if (state.wall<=retiredGameWall) raw=null;
            else if (gamePresent) observedGameWall=Math.Max(observedGameWall,state.wall);
        }
        bool lobby=fresh && state.lobbyConfirmed && raw=="offline";
        bool live=raw=="in_game" || raw=="death";
        bool loading=raw=="loading" || raw=="waiting";
        // A brief loss of data is not a second loading screen in the same match.
        if (!gamePresent || lobby || raw=="loading") matchConfirmed=false;
        else if (live) matchConfirmed=true;
        int phase=GamePhaseIndex(matchConfirmed ? "in_game" : raw,fresh || matchConfirmed,clientPresent,gamePresent && !lobby);
        currentTitle=TrayLabels[phase];
        // A process alone cannot confirm the game mode. Do not retain a stale green light.
        bool matching=phase==2 && raw=="champ_select" || phase==3 && loading || phase==4 && live;
        bool evidence=fresh && matching && now-state.wall<=DisplayEvidenceSeconds;
        string mode=evidence?state.gameMode:null;
        bool awaiting=phase>=2 && (!evidence || (raw=="waiting" && String.IsNullOrWhiteSpace(mode)));
        bool room=lobby && phase==1 && now-state.wall<=DisplayEvidenceSeconds;
        if(room && (state.lobbyPhase=="Matchmaking" || state.lobbyPhase=="ReadyCheck"))
            currentTitle=state.lobbyPhase=="Matchmaking"?"匹配中":"等待确认";
        if(skin!=null)skin.Phase(phase,mode,environment!=null && environment.ready,awaiting,
            room?state.lobbyPhase:null,room?state.partySize:null,room?state.lobbyMode:null);
        bool showHero=evidence && !lobby && ((live && gamePresent) || (loading && (clientPresent || gamePresent))
                                || (raw=="champ_select" && clientPresent && !gamePresent));
        if(skin!=null) {
            int id=0;
            if(showHero && mode=="KIWI" && state.heroId!=null)Int32.TryParse(state.heroId.ToString(),out id);
            skin.HeroSummary(showHero?HeroLabel(state.hero):null,id);
        }
        UpdateCaption();
    }
    static int WaitForDataUpdate(Process process) {
        // OwnedJob returns a process found by PID. Keep its handle open before it exits
        // so .NET Framework can still obtain the exit code after WaitForExit.
        if (process.Handle==IntPtr.Zero) throw new Win32Exception();
        if (!process.WaitForExit(100000)) {
            try { process.Kill(); } catch(InvalidOperationException) { }
            throw new TimeoutException("数据检查超时");
        }
        return process.ExitCode;
    }
    internal static DataUpdateStatus ReadSyncStatus(int exitCode, Func<DataUpdateStatus> read) {
        // A second instance owns the lock. Its last success is not our result.
        if (exitCode == 75) return null;
        if (exitCode == 0 || exitCode == 1) {
            var status = read();
            if (status != null && (exitCode == 0 || status.state == "kept-previous")) return status;
        }
        throw new IOException("未取得本次数据检查结果");
    }
    // Only reuse a successful check from this process. Never trust an old file at startup.
    DataUpdateStatus lastAutoData;
    string lastDataStamp;
    static string DataStamp(DataUpdateStatus status) {
        if(status==null || (status.state!="current" && status.state!="updated") ||
           status.error!=null || status.channel!="github-v2" || String.IsNullOrEmpty(status.gameBuild) ||
           !String.IsNullOrEmpty(Environment.GetEnvironmentVariable("LOL_STATISTICS_FEED")))return null;
        try {
            string folder=Path.Combine(Program.Profile,"data-updates-v2");
            try { File.GetAttributes(Path.Combine(folder,"pending.json")); return null; }
            catch(FileNotFoundException) { }
            var stamp=new StringBuilder();
            foreach(string name in new[]{"status.json","active.json","previous.json"}) {
                string path=Path.Combine(folder,name);
                long ticks=File.GetLastWriteTimeUtc(path).Ticks;
                if(name=="status.json" && ticks<=DateTime.FromFileTimeUtc(0).Ticks)return null;
                stamp.Append(ticks).Append('/');
            }
            return stamp.ToString();
        } catch(Exception) { return null; }
    }
    static bool DataStillFresh(DataUpdateStatus status,string stamp,double now) {
        if(status==null || stamp==null || !(status.nextCheck>now && status.nextCheck<=now+3600))return false;
        try {
            string cfg=LeagueAutoStart.DisplayConfig();
            if(!File.Exists(cfg))return false;
            string game=Path.Combine(Path.GetDirectoryName(Path.GetDirectoryName(cfg)),"League of Legends.exe");
            var v=FileVersionInfo.GetVersionInfo(game);
            string build=String.Join(".",v.FileMajorPart,v.FileMinorPart,v.FileBuildPart,v.FilePrivatePart);
            return build!="0.0.0.0" && build==status.gameBuild && stamp==DataStamp(status);
        } catch(Exception) { return false; } // Unknown installation or inaccessible files: run the normal check.
    }
    bool manualDataQueued;
    async void MaybeUpdateData(bool manual=false) {
        if (removing || UninstallVisible) return;
        if(manualDataQueued) {
            if(gamePresent || (running && (screen!="ready" || dataUpdateBlocked)))return;
            manual=true;
        }
        var utc=DateTime.UtcNow;
        bool clockReset=nextDataCheck>utc.AddMinutes(15);
        if(busy||updatingData||pendingRelease!=null||upgradeDownload!=null||UpgradeHandoff.Pending||(!manual && !clockReset && utc<nextDataCheck))return;
        nextDataCheck=DateTime.UtcNow.AddMinutes(1);
        if(gamePresent || (running && (screen!="ready" || dataUpdateBlocked)))return;
        manualDataQueued=false;
        updatingData=true;
        if(manual && skin!=null)skin.DataNotice("正在检查胜率数据…",true);
        bool received=false;
        var prior=manual||clockReset?null:lastAutoData;
        lastAutoData=null; // Failure, lock contention and aborted runs must retry through the normal path.
        try {
            var result=await Task.Run(delegate {
                if(DataStillFresh(prior,lastDataStamp,(DateTime.UtcNow-new DateTime(1970,1,1)).TotalSeconds))return prior;
                using(var process=job.Start(Program.PythonCommand("data_update.py",manual?"--force":""))) {
                    int exitCode=WaitForDataUpdate(process);
                    var current=ReadSyncStatus(exitCode, () => Program.ReadJson<DataUpdateStatus>(
                        Path.Combine(Program.Profile,@"data-updates-v2\status.json")));
                    lastDataStamp=DataStamp(current);
                    return current;
                }
            });
            if(closing||IsDisposed)return;
            if(result==null) {
                nextDataCheck=DateTime.UtcNow.AddMinutes(1);
                Program.Log("data update: sync already running");
                if(manual && skin!=null)skin.DataNotice("已有同步任务，稍后自动复查。");
                return;
            }
            double now=(DateTime.UtcNow-new DateTime(1970,1,1)).TotalSeconds;
            nextDataCheck=DateTime.UtcNow.AddSeconds(result.state=="pending-idle"||result.state=="deferred-game"?60:Math.Max(60,Math.Min(900,result.nextCheck-now)));
            lastAutoData=result;
            if(Object.ReferenceEquals(prior,result))return;
            RefreshDataLabel(result);
            received=true;
            if (skin!=null) skin.RefreshBook();
            if(result.error!=null)Program.Log("data update kept previous: "+result.error);
        } catch(Exception error) {
            Program.Log("data update: "+error.Message);
            nextDataCheck=DateTime.UtcNow.AddMinutes(15);
            if(!received && !closing && !IsDisposed) RefreshDataView(null,error);
        } finally {
            updatingData=false;
            if(manual && !closing && skin!=null)skin.HomeAction("Data").IsEnabled=true;
        }
    }
    static string DataTime(string raw, string format = "yyyy-MM-dd HH:mm") {
        DateTimeOffset stamp;
        var invariant=System.Globalization.CultureInfo.InvariantCulture;
        return DateTimeOffset.TryParse(raw,invariant,System.Globalization.DateTimeStyles.None,out stamp)
            ? stamp.ToOffset(TimeSpan.FromHours(8)).ToString(format,invariant) : "待确认";
    }
    void RefreshDataLabel(DataUpdateStatus status) {
        RefreshDataView(status,null);
    }
    void RefreshDataView(DataUpdateStatus status,Exception checkError) {
        lastDataError=checkError;
        if (skin==null) return;
        try {
            var meta=Program.ReadJson<DataMetaRoot>(Path.Combine(Program.Bundle,@"mvp\data\winrate.json")).meta;
            if(status==null) {
                try {status=Program.ReadJson<DataUpdateStatus>(Path.Combine(Program.Profile,@"data-updates-v2\status.json"));}
                catch(Exception){}
            }
            DateTimeOffset installed,downloaded,checkedSnapshot;
            if(status!=null && status.installed!=null && DateTimeOffset.TryParse(status.installed.snapshotAt,out downloaded) &&
               (!DateTimeOffset.TryParse(meta.snapshotAt,out installed) || downloaded>=installed)) {
                // Update checks can refer to a staged release. Only borrow its sequence for the active snapshot.
                var active=status.installed;
                if(!active.sourceSeq.HasValue && downloaded==installed && active.patch==meta.patch)
                    active.sourceSeq=meta.sourceSeq;
                if(!active.sourceSeq.HasValue && DateTimeOffset.TryParse(status.snapshotAt,out checkedSnapshot) && checkedSnapshot==downloaded)
                    active.sourceSeq=status.sourceSeq;
                meta=active;
            } else status=null; // A status belonging to an older snapshot cannot describe this one.
            string state=status==null?"":status.state;
            bool failed=checkError!=null || state=="kept-previous" || state=="error";
            bool pending=!failed && state=="pending-idle";
            bool deferred=!failed && state=="deferred-game";
            var coverage=status==null?null:status.statisticsCoverage;
            bool waiting=coverage!=null && coverage.status=="waiting-for-build";
            var window=status==null?null:status.regionalWindow;
            bool eventGap=window!=null && window.sampleGap;
            bool hasVersion=!String.IsNullOrWhiteSpace(meta.patch);
            string version=hasVersion?"国服 "+meta.patch:null;
            string batch=meta.sourceSeq>0?"第 "+meta.sourceSeq+" 期":"";
            // The active data can remain usable even if a later update check fails.
            string caption=hasVersion?"已载入":"待确认";
            string result=state=="current"?"数据包无变化":state=="updated"?LeagueSkin.PackageResult(status.change):
                pending?"已下载":deferred?"已暂缓":"尚未检查";
            var warnings=new List<string>();
            if(failed) {
                string error=(checkError==null && status!=null ? status.error : null)??"";
                bool timeout=checkError is TimeoutException || error.IndexOf("timed out",StringComparison.OrdinalIgnoreCase)>=0;
                result=timeout?"检查超时":"检查失败";
                string reason=timeout?"未在规定时间内收到结果。":
                    error.StartsWith("network: TLS",StringComparison.Ordinal)?"未能建立安全连接。":
                    error.StartsWith("network: API cooldown",StringComparison.Ordinal)?"GitHub 备用接口仍在限流。":
                    error.StartsWith("network: HTTP 429",StringComparison.Ordinal)?"GitHub 请求次数已达上限。":
                    error.StartsWith("network: HTTP 403",StringComparison.Ordinal)?"GitHub 暂时拒绝了数据请求。":
                    error.StartsWith("network:",StringComparison.Ordinal)?"未能从 GitHub 读取数据。":
                    error.Contains("latest.json") && error.Contains("No such file")?"未找到更新目录中的数据清单。":
                    error.Contains("older")?"更新源的数据早于当前数据。":
                    error.Contains("hash mismatch")?"新版数据未通过完整性检查。":"未能确认是否有新版。";
                warnings.Add(reason+(hasVersion?"当前数据仍可使用。":""));
            }
            if(pending) {
                string incoming=status.sourceSeq>0 && status.sourceSeq!=meta.sourceSeq?"第 "+status.sourceSeq+" 期":"新版数据";
                warnings.Add(incoming+"已下载，空闲时自动启用。");
            }
            if(deferred) warnings.Add("对局中暂停检查，空闲后自动继续。");
            if(waiting) warnings.Add("当前统计尚未收录本机游戏版本的对局。");
            if(eventGap) warnings.Add(window.active?"统计范围与当前活动时段不一致。":"样本尚未完全覆盖活动后的对局。");
            string schedule=failed?"每 15 分钟重试":pending?"空闲时启用":deferred?"空闲后检查":
                waiting||eventGap?"每 15 分钟":status==null?"空闲时检查":"每小时";
            string checkedTime=status==null||String.IsNullOrWhiteSpace(status.checkedAt)?"暂无记录":DataTime(status.checkedAt,"yyyy-MM-dd HH:mm:ss");
            if(checkError!=null)checkedTime=DataTime(DateTimeOffset.UtcNow.ToString("o"),"yyyy-MM-dd HH:mm:ss");
            string snapshot=DataTime(meta.snapshotAt);
            skin.DataStatus(version,caption,(batch.Length>0?batch+"  ·  ":"")+"胜率统计截至 "+snapshot+"（北京时间）",snapshot,batch);
            skin.DataResult(failed,pending,deferred);
            skin.DataOverview(batch,snapshot,checkedTime,result,schedule,String.Join(" ",warnings));

            if(meta.window!=null)
                skin.DataDetail("样本区间",DataTime(meta.window.start)+" 至 "+DataTime(meta.window.end_exclusive)+"（不含截止时刻）");
            skin.DataDetail("持有胜率","统计该英雄在结算时持有这枚符文的对局。高胜率组合按单枚符文排序，整套玩法没有单独统计胜率。");
            skin.DataDetail("选卡提示","卡名确认后，标出命中的套路核心。至少两张有可比数据时，还会标出显示胜率唯一最高的卡。并列时只提示核心。");
            if(meta.balanceScope=="version-cumulative-mixed-builds")
                skin.DataDetail("统计范围","合并了同一版本多次更新后的对局。");
            var rules=status==null?null:status.headlinerRules;
            skin.DataDetail("本机版本",rules!=null?rules.gameBuild:coverage!=null?coverage.gameBuild:null);
            if(rules!=null)
                skin.DataDetail("赛季之星",rules.status=="reviewed"?rules.headlinerCount+" 种规则已核对":"规则待核对");
            skin.DataDetail("样本版本",coverage==null||coverage.sampleBuilds==null||coverage.sampleBuilds.Length==0?
                "待确认":String.Join("、",coverage.sampleBuilds));
            if(window!=null) {
                string sample=window.sampleScope=="before"?"活动前样本":window.sampleScope=="mixed"?"跨活动时段的样本":
                    window.sampleScope=="during"?"活动时间内样本":window.sampleScope=="after"?"活动结束后样本":"活动覆盖待核";
                skin.DataDetail("国服活动",window.title+" · "+sample+"\n"+DataTime(window.start)+" 至 "+DataTime(window.endExclusive)+"（不含截止时刻）");
            }
        } catch(Exception error) {
            skin.DataStatus(null,"读取失败","无法读取胜率数据，请检查数据文件。");
            skin.DataOverview("","—","—","—","—","无法读取胜率数据，请检查数据文件。");
            Program.Log("data label: "+error.Message);
        }
    }
    void StopOwnedHelpers() {
        lock (helperGate) {
        try {
            if (supervisor != null && !supervisor.HasExited) {
                File.WriteAllText(Path.Combine(Program.Output, "STOP"), ""); supervisor.WaitForExit(5000);
            }
        } catch (Exception error) { Program.Log("stop: " + error.Message); }
        finally {
            // Covers a supervisor crash leaving descendants alive, too.
            job.Terminate();
            if (supervisor != null) { supervisor.Dispose(); supervisor = null; }
        }
        }
    }
    void HideToTray() {
        if (closing || preview) return;
        Hide(); ShowInTaskbar = false; tray.Text = "周大海斗助手 · " + currentTitle;
    }
    internal void RestoreWindow() {
        if (closing) return;
        
        EnsureSurface();
        ShowInTaskbar = true; Show(); WindowState = FormWindowState.Normal;
        FitCurrentScreen();
        // A disconnected monitor may leave the title bar out of reach.
        Rectangle work = Screen.FromRectangle(Bounds).WorkingArea;
        if (!work.IntersectsWith(new Rectangle(Left, Top, Width, 32)))
            Location = new Point(work.Left + Math.Max(0, (work.Width - Width) / 2),
                                 work.Top + Math.Max(0, (work.Height - Height) / 2));
        Native.ShowWindow(Handle, 9); Native.SetForegroundWindow(Handle); Activate();
    }
    async Task TogglePause() {
        if (removing || busy || closing || UpgradeHandoff.Pending || upgradeDownload!=null || (!ActiveOrWaiting && !paused)) return;
        if (paused) { await CheckAndStart(false); return; }
        busy = true; standby = false; running = false;
        SetScreen("stopping");
        await Task.Run(delegate { StopOwnedHelpers(); });
        if (closing || IsDisposed) return;
        busy = false; paused = true; SetScreen("paused");
    }
    void ShowChoiceSettings(ShortcutSettings settings, bool error=false) {
        loadingChoiceSettings=true;
        try {
            skin.ChoiceLightStatus(settings,error);
        }
        finally { loadingChoiceSettings=false; }
    }
    void SaveChoiceSettings(object sender, System.Windows.RoutedEventArgs args) {
        if(loadingChoiceSettings) return;
        SavePreference(delegate(ShortcutSettings updated) {
            if(sender==skin.DraftRankFrame) updated.draftRankFrame=skin.DraftRankFrame.IsChecked==true;
            else if(sender==skin.DraftRankFrameWidth) updated.draftRankFrameWidth=(int)Math.Round(skin.DraftRankFrameWidth.Value);
            else if(sender==skin.PortraitOnCards) updated.portraitOnCards=skin.PortraitOnCards.IsChecked==true;
            else if(sender==skin.HoverBlueEdge) updated.hoverBlueEdge=skin.HoverBlueEdge.IsChecked==true;
            else if(sender==skin.RecommendationSound) updated.recommendationSound=skin.RecommendationSound.IsChecked==true;
        });
    }
    void SavePreference(Action<ShortcutSettings> change) {
        if(loadingChoiceSettings) return;
        string path=Path.Combine(Program.Profile,"settings.json");
        try {
            var updated=ShortcutSettings.Load(path);
            change(updated);
            updated.Save(path);
            ShowChoiceSettings(updated);
        } catch(Exception error) {
            Program.Log("choice settings: "+error.Message);
            ShowChoiceSettings(ReadShortcutSettings(),true);
        }
    }
    static ShortcutSettings ReadShortcutSettings() {
        try {
            return ShortcutSettings.Load(Path.Combine(Program.Profile, "settings.json"));
        } catch (Exception err) { Program.Log("settings read: " + err.Message); return new ShortcutSettings(); }
    }
    void SetUpCardLayouts() {
        try {
            var index=Program.ReadJson<CardLayoutIndex>(Path.Combine(Program.Bundle,@"mvp\data\card-presets.json"));
            string cardLayoutKey=index.defaultId;
            string saved=Path.Combine(Program.Profile,"card-layout-v2.txt");
            bool legacy=!File.Exists(saved);
            if(legacy)saved=Path.Combine(Program.Profile,"card-layout.txt");
            if(File.Exists(saved) && new FileInfo(saved).Length<=80) {
                string value=File.ReadAllText(saved).Trim();
                if(!(legacy && value=="original") && Array.Exists(index.layouts,item=>item.id==value))cardLayoutKey=value;
            }
            skin.CardLayouts.Configure(index,cardLayoutKey);
            skin.NavCardLayouts.Click+=delegate {
                skin.CardLayouts.Open();
            };
            skin.CardLayouts.Save.Click+=delegate { SaveCardLayout(); };
        } catch(Exception error) {
            Program.Log("card layouts: "+error.Message);
            skin.NavCardLayouts.IsEnabled=false;
        }
    }
    void SaveCardLayout() {
        var key=skin.CardLayouts.SelectedKey;
        if(key==null)return;
        string path=Path.Combine(Program.Profile,"card-layout-v2.txt"), temporary=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        try {
            File.WriteAllText(temporary,key,new UTF8Encoding(false));
            if(File.Exists(path))File.Replace(temporary,path,null); else File.Move(temporary,path);
            skin.CardLayouts.MarkSaved(key);
            skin.RefreshLayoutExample();
        } catch(Exception error) {
            Program.Log("card layout settings: "+error.Message);
            skin.CardLayouts.Message("保存失败，请重试。",true);
        } finally {
            try { File.Delete(temporary); } catch(IOException) {}
        }
    }
    async void OnClosing(object sender, FormClosingEventArgs e) {
        if (allowClose || preview) return;
        if (confirmingUpgrade || removing) { e.Cancel=true; return; }
        if (!exitRequested && e.CloseReason == CloseReason.UserClosing) { e.Cancel = true; HideToTray(); return; }
        e.Cancel = true;
        if (closing) return;
        var preparing=preparingUpgrade;
        // Manual replacement may have had no quiet start, with League already open.
        // Use the existing exit notice only after a healthy run and clean shutdown.
        bool retireOnExit=clientExitRequested && !clientPresent && !gamePresent && !dataUpdateBlocked
            && running && stable>=2 && screen=="ready" && !busy && !autoLaunchBusy && !linkRepair
            && preparing==null && upgradeDownload==null && !UpgradeHandoff.Pending && UpgradeHandoff.Outgoing==null;
        if (upgradeDownload!=null && UpgradeHandoff.Outgoing==null) upgradeDownload.Cancel();
        closing = true; standby = running = false; pulse.Stop(); SetScreen("stopping");
        StartupNotification.HideRelease();
        if (clientExitRequested) {
            Hide();
            StartupNotification.Notify(this, true, leagueAutoLaunch);
        }
        var notice=Task.Delay(clientExitRequested ? StartupNotification.DisplayMs : 0);
        await Task.Run(delegate { StopOwnedHelpers(); });
        if (retireOnExit) {
            // A data worker can have stopped while its UI continuation is still pending.
            while (updatingData && !notice.IsCompleted)
                await Task.WhenAny(notice,Task.Delay(80));
            if (!updatingData && !notice.IsCompleted)
                await Task.Run(delegate { ManagedRetirement.Sweep(delegate {
                    return !notice.IsCompleted && !UpgradeHandoff.InProgress && DefinitelyOffline();
                }); });
        }
        await notice;
        if (preparing!=null && !preparing.IsCompleted)
            await Task.WhenAny(preparing,Task.Delay(3500));
        allowClose = true; tray.Visible = false; Close();
    }
    void UpdatePerfSubscription() {
        if(preview || closing || IsDisposed || Disposing) return;
        if(skin==null) return;
        if((Visible && skin.CurrentPage=="performance") || skin.PerfContinue.IsChecked==true) {
            perfTimer.Start();
            RefreshPerformance();
        } else {
            perfTimer.Stop();
            if(perfWorker!=null) {
                perfJob.Terminate();
                perfWorker.Dispose();
                perfWorker=null;
            }
            displayedPerfWall=-1;
            nextPerfStart=DateTime.MinValue;
        }
    }
    void RefreshPerformance() {
        if(preview || closing || IsDisposed || Disposing) return;
        bool show=Visible && skin.CurrentPage=="performance";
        if(perfWorker!=null && perfWorker.HasExited) { perfWorker.Dispose(); perfWorker=null; }
        if(!show && perfWorker!=null) return;
        var path=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            @"LOLHextechAssistant\performance\latest.json");
        PerformanceReport report=null;
        try { report=Program.ReadJson<PerformanceReport>(path); }
        catch(IOException) { }
        catch(SerializationException) { }
        catch(UnauthorizedAccessException) { }
        double now=(DateTime.UtcNow-new DateTime(1970,1,1)).TotalSeconds;
        if(report!=null && report.running && report.wall<=now+2 && now-report.wall<=Math.Max(15,report.intervalSeconds*2+2)
            && report.monitorPid>0 && Program.Alive(report.monitorPid)) {
            if(show && report.wall!=displayedPerfWall) {
                skin.ShowPerformance(report,null);
                displayedPerfWall=report.wall;
            }
            return;
        }
        string message="正在等待读数。首次采样显示内存，下一次采样显示 CPU。";
        if(perfWorker==null && DateTime.UtcNow>=nextPerfStart) {
            nextPerfStart=DateTime.UtcNow.AddSeconds(15);
            try {
                var cmd=Program.PythonCommand("assistant_monitor.py","player --assistant-exe "+Program.Quote(Assembly.GetExecutingAssembly().Location));
                perfWorker=perfJob.Start(cmd);
            } catch(Exception e) {
                message="采集器启动失败，正在重试。";
                Program.Log("performance monitor: "+e.Message);
            }
        }
        if(show) { displayedPerfWall=-1; skin.ShowPerformance(null,message); }
    }
    protected override void Dispose(bool disposing) {
        if (disposing) {
            perfTimer.Dispose(); perfJob.Dispose(); if(perfWorker!=null) perfWorker.Dispose();
            playbookReader.Dispose();
            job.Dispose(); pulse.Dispose(); tray.Visible = false;
            if (tray.ContextMenuStrip != null) tray.ContextMenuStrip.Dispose();
            if (trayMenu!=null) trayMenu.Dispose();
            tray.Dispose();
        }
        base.Dispose(disposing);
    }
}

internal sealed class OwnedJob : IDisposable {
    IntPtr handle;
    readonly object gate = new object(); bool disposed;
    void Ensure() {
        if (disposed) throw new ObjectDisposedException("OwnedJob");
        if (handle != IntPtr.Zero) return;
        handle = Native.CreateJobObject(IntPtr.Zero, null);
        if (handle == IntPtr.Zero) throw new Win32Exception();
        var limits = new Native.JobLimits(); limits.BasicLimitInformation.LimitFlags = 0x2000;
        if (!Native.SetInformationJobObject(handle, 9, ref limits, (uint)Marshal.SizeOf(limits))) throw new Win32Exception();
    }
    internal Process Start(ProcessStartInfo start) {
        lock (gate) {
            Ensure(); var startup = new Native.Startup(); startup.cb = Marshal.SizeOf(startup);
            var values = new SortedDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (string key in start.EnvironmentVariables.Keys) values[key] = start.EnvironmentVariables[key];
            var environment = new StringBuilder();
            foreach (var item in values) environment.Append(item.Key).Append('=').Append(item.Value).Append('\0');
            environment.Append('\0');
            IntPtr block = Marshal.StringToHGlobalUni(environment.ToString()); Native.ProcessInfo process;
            try {
                // Assign suspended, before Python can spawn descendants.
                if (!Native.CreateProcess(start.FileName, new StringBuilder(Program.Quote(start.FileName) + " " + start.Arguments), IntPtr.Zero, IntPtr.Zero, false,
                    0x08000000 | 0x00000004 | 0x00000400, block, start.WorkingDirectory, ref startup, out process)) throw new Win32Exception();
            } finally { Marshal.FreeHGlobal(block); }
            try {
                if (!Native.AssignProcessToJobObject(handle, process.process)) { Native.TerminateProcess(process.process, 1); throw new Win32Exception(); }
                if (Native.ResumeThread(process.thread) == UInt32.MaxValue) { Native.TerminateProcess(process.process, 1); throw new Win32Exception(); }
                return Process.GetProcessById((int)process.pid);
            } finally { Native.CloseHandle(process.thread); Native.CloseHandle(process.process); }
        }
    }
    internal void Terminate() { lock (gate) { if (handle != IntPtr.Zero) { Native.CloseHandle(handle); handle = IntPtr.Zero; } } }
    public void Dispose() { lock (gate) { disposed = true; Terminate(); } }
}
internal sealed class ShortcutSettings {
    internal bool portraitOnCards, hoverBlueEdge;
    internal bool draftRankEnabled=true, draftRankFrame, draftTeamOnRows;
    internal int draftRankFrameWidth=2;
    internal bool recommendationSound=true;
    internal bool team=true, routes=true, loading=true, tab=true, shop=true;
    internal string effect="full";
    internal int volume=100;
    static bool DefaultOn(XmlElement node) { return node==null || node.GetAttribute("type")!="boolean" || node.InnerText!="false"; }
    // The .NET JSON reader exposes a typed XML tree. Edit only our own keys so
    // unrelated JSON values, including nested values, retain their types.
    readonly XmlDocument document = new XmlDocument();
    // JsonReaderWriterFactory can accept truncated input. Do not rewrite a
    // partial document over the user's original settings.
    static readonly System.Text.RegularExpressions.Regex Scalar = new System.Text.RegularExpressions.Regex(
        @"\G(?:""(?>[^""\\\x00-\x1F]+|\\(?:[""\\/bfnrt]|u[0-9a-fA-F]{4}))*""|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|true|false|null)");
    static void Require(bool ok) {
        if (!ok) throw new SerializationException("设置文件格式有误，已保留原文件。");
    }
    static char Peek(string text, ref int pos) {
        while (pos<text.Length && " \t\r\n".IndexOf(text[pos])>=0) pos++;
        return pos<text.Length ? text[pos] : '\0';
    }
    static void CheckValue(string text, ref int pos, int depth) {
        Require(depth<=128);
        char first=Peek(text,ref pos);
        if (first!='{' && first!='[') {
            var token=Scalar.Match(text,pos);
            Require(token.Success);
            pos+=token.Length;
            return;
        }
        char end=first=='{' ? '}' : ']';
        pos++;
        if (Peek(text,ref pos)==end) { pos++; return; }
        for (;;) {
            if (first=='{') {
                Require(Peek(text,ref pos)=='"');
                CheckValue(text,ref pos,depth+1);
                Require(Peek(text,ref pos)==':');
                pos++;
            }
            CheckValue(text,ref pos,depth+1);
            char separator=Peek(text,ref pos);
            pos++;
            if (separator==end) return;
            Require(separator==',');
        }
    }
    static void CheckKeys(XmlElement element) {
        var keys=element.GetAttribute("type")=="object" ? new System.Collections.Generic.HashSet<string>(StringComparer.Ordinal) : null;
        foreach (XmlNode node in element.ChildNodes) {
            var child=node as XmlElement;
            if (child==null) continue;
            Require(keys==null || keys.Add(child.HasAttribute("item") ? child.GetAttribute("item") : child.LocalName));
            CheckKeys(child);
        }
    }
    internal static ShortcutSettings Load(string path) {
        var settings = new ShortcutSettings();
        if (!File.Exists(path)) return settings;
        byte[] json = File.ReadAllBytes(path);
        int offset=json.Length>=3 && json[0]==0xef && json[1]==0xbb && json[2]==0xbf ? 3 : 0;
        string text=new UTF8Encoding(false,true).GetString(json,offset,json.Length-offset);
        int pos=0;
        CheckValue(text,ref pos,0);
        Peek(text,ref pos);
        Require(pos==text.Length);
        settings.document.PreserveWhitespace=true;
        using (var reader = JsonReaderWriterFactory.CreateJsonReader(json,offset,json.Length-offset,XmlDictionaryReaderQuotas.Max))
            settings.document.Load(reader);
        var root = settings.document.DocumentElement;
        if (root == null || root.GetAttribute("type") != "object") throw new SerializationException("设置文件格式有误。");
        CheckKeys(root);
        settings.portraitOnCards=ExplicitlyEnabled(root["champion_portrait_on_cards"]);
        settings.hoverBlueEdge=ExplicitlyEnabled(root["card_hover_blue_edge"]);
        settings.draftRankEnabled=DefaultOn(root["draft_rank_enabled"]);
        settings.draftRankFrame=ExplicitlyEnabled(root["draft_rank_frame"]);
        var width=root["draft_rank_frame_width"];
        int pixels;
        if(width!=null && width.GetAttribute("type")=="number" && Int32.TryParse(width.InnerText,out pixels) && pixels>=1 && pixels<=5)
            settings.draftRankFrameWidth=pixels;
        settings.team=DefaultOn(root["draft_team_enabled"]);
        settings.draftTeamOnRows=ExplicitlyEnabled(root["draft_team_on_rows"]);
        settings.routes=DefaultOn(root["draft_routes_enabled"]);
        settings.loading=DefaultOn(root["loading_stats_enabled"]);
        settings.tab=DefaultOn(root["tab_strip_enabled"]);
        settings.shop=DefaultOn(root["shop_panel_enabled"]);
        var effect=root["choice_effect_mode"];
        if(effect!=null && effect.GetAttribute("type")=="string" && (effect.InnerText=="off" || effect.InnerText=="static")) settings.effect=effect.InnerText;
        var volume=root["recommendation_volume"];
        int v;
        if(volume!=null && volume.GetAttribute("type")=="number" && Int32.TryParse(volume.InnerText,out v) && v>=0 && v<=100) settings.volume=v;
        var sound=root["recommendation_sound"];
        settings.recommendationSound=sound==null || sound.GetAttribute("type")!="boolean" || sound.InnerText!="false";
        return settings;
    }
    static bool ExplicitlyEnabled(XmlElement node) {
        return node!=null && node.GetAttribute("type")=="boolean" && node.InnerText=="true";
    }
    void SetValue(string name, string type, string value) {
        var root = document.DocumentElement;
        var node = root[name] ?? (XmlElement)root.AppendChild(document.CreateElement(name));
        if (node.HasAttribute("type")) {
            Require(node.GetAttribute("type")==type);
            int number;
            if (name=="draft_rank_frame_width") Require(Int32.TryParse(node.InnerText,out number) && number>=1 && number<=5);
            if (name=="recommendation_volume") Require(Int32.TryParse(node.InnerText,out number) && number>=0 && number<=100);
            if (name=="choice_effect_mode") Require(node.InnerText=="full" || node.InnerText=="off" || node.InnerText=="static");
        }
        node.SetAttribute("type", type);
        node.InnerText = value;
    }
    internal void Save(string path) {
        if (document.DocumentElement == null) {
            document.LoadXml("<root type='object'/>");
            SetValue("language", "string", "zh-CN");
        }
        var root = document.DocumentElement;
        foreach (string retired in new [] {"playbookPickPlacement", "playbookTabPlacement", "game_badge_position"})
            if (root[retired] != null) root.RemoveChild(root[retired]);
        SetValue("champion_portrait_on_cards", "boolean", portraitOnCards ? "true" : "false");
        SetValue("card_hover_blue_edge", "boolean", hoverBlueEdge ? "true" : "false");
        SetValue("draft_rank_enabled","boolean",draftRankEnabled?"true":"false");
        SetValue("draft_rank_frame", "boolean", draftRankFrame ? "true" : "false");
        SetValue("draft_rank_frame_width", "number", draftRankFrameWidth.ToString(System.Globalization.CultureInfo.InvariantCulture));
        SetValue("draft_team_enabled","boolean",team?"true":"false");
        SetValue("draft_team_on_rows","boolean",draftTeamOnRows?"true":"false");
        SetValue("draft_routes_enabled","boolean",routes?"true":"false");
        SetValue("loading_stats_enabled","boolean",loading?"true":"false");
        SetValue("tab_strip_enabled","boolean",tab?"true":"false");
        SetValue("shop_panel_enabled","boolean",shop?"true":"false");
        SetValue("choice_effect_mode","string",effect);
        SetValue("recommendation_volume","number",volume.ToString(System.Globalization.CultureInfo.InvariantCulture));
        SetValue("recommendation_sound", "boolean", recommendationSound ? "true" : "false");
        WriteDocument(path);
    }
    void WriteDocument(string path) {
        string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try {
            using (var file = new FileStream(temp, FileMode.CreateNew, FileAccess.Write))
            using (var writer = JsonReaderWriterFactory.CreateJsonWriter(file))
                document.WriteTo(writer);
            if (File.Exists(path)) File.Replace(temp, path, null); else File.Move(temp, path);
        } finally { if (File.Exists(temp)) File.Delete(temp); }
    }
}
internal static class Native {
    [DllImport("shcore.dll")] internal static extern int GetDpiForMonitor(IntPtr monitor,int type,out uint x,out uint y);
    [DllImport("user32.dll")] internal static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] internal static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] internal static extern bool SetProcessDPIAware();
    [DllImport("dwmapi.dll")] internal static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);
    [DllImport("user32.dll")] internal static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] internal static extern bool ReleaseCapture();
    [DllImport("user32.dll")] internal static extern IntPtr SendMessage(IntPtr hwnd, int message, IntPtr wparam, IntPtr lparam);
    [DllImport("user32.dll")] internal static extern bool ShowWindow(IntPtr hwnd, int command);
    [StructLayout(LayoutKind.Sequential)] internal struct Startup {
        internal int cb; internal IntPtr reserved, desktop, title;
        internal uint x, y, xSize, ySize, xChars, yChars, fill, flags;
        internal ushort showWindow, reserved2; internal IntPtr reserved3, stdin, stdout, stderr;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct ProcessInfo { internal IntPtr process, thread; internal uint pid, tid; }
    [StructLayout(LayoutKind.Sequential)] internal struct BasicLimits {
        internal long PerProcessUserTimeLimit, PerJobUserTimeLimit; internal uint LimitFlags;
        internal UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize; internal uint ActiveProcessLimit;
        internal UIntPtr Affinity; internal uint PriorityClass, SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct IoCounters { internal ulong read, write, other, readBytes, writeBytes, otherBytes; }
    [StructLayout(LayoutKind.Sequential)] internal struct JobLimits {
        internal BasicLimits BasicLimitInformation; internal IoCounters IoInfo;
        internal UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
    }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] internal static extern IntPtr CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32.dll", SetLastError = true)] internal static extern bool SetInformationJobObject(IntPtr job, int kind, ref JobLimits limits, uint size);
    [DllImport("kernel32.dll", SetLastError = true)] internal static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] internal static extern bool CreateProcess(string app, StringBuilder command, IntPtr processAttributes, IntPtr threadAttributes, bool inheritHandles, uint flags, IntPtr environment, string directory, ref Startup startup, out ProcessInfo process);
    [DllImport("kernel32.dll")] internal static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll")] internal static extern bool TerminateProcess(IntPtr process, uint code);
    [DllImport("kernel32.dll")] internal static extern bool CloseHandle(IntPtr handle);
}

// Optional key-only fallback after a manual retry or a legacy update handoff.
// Normal elevated launches never need a second request.
internal static partial class LeagueAutoStart {
    internal static Process StartPlaybookReader(string nonce) {
        if (!IsManagedDesktop) return null;
        if (!File.Exists(Helper)) throw new FileNotFoundException("未找到按键检测程序");
        Guid parsed;
        if (!Guid.TryParseExact(nonce,"N",out parsed) || nonce!=parsed.ToString("N")) return null;
        CheckAppFolder(Path.GetDirectoryName(Path.GetDirectoryName(AppDir)));
        CheckAppFolder(Path.GetDirectoryName(AppDir));
        CheckAppFolder(AppDir);
        CheckAppFolder(Helper);
        using (var file=File.Open(Helper,FileMode.Open,FileAccess.Read,FileShare.Read))
        using (var original=EmbeddedLink()) {
            if (original==null || original.Length!=file.Length || Hash(file)!=Hash(original))
                throw new InvalidDataException("玩法键组件校验失败");
            var command=new ProcessStartInfo(Helper,"--playbook "+GetCurrentProcessId()+" "+nonce) {
                WorkingDirectory=AppDir,UseShellExecute=true,Verb="runas"
            };
            return Process.Start(command);
        }
    }
}

internal sealed class PlaybookReader : IDisposable {
    const string Variable="HAIDOU_PLAYBOOK_SESSION";
    internal enum Access { Checking, Pending, Desktop, Reader, Standard, Cancelled, Failed, ConsentFailed }
    readonly object readerLock=new object();
    volatile Access access;
    Process activeReader;
    bool disposed;
    internal Access Status {
        get {
            lock (readerLock) {
                if (activeReader!=null) {
                    try { if (!activeReader.WaitForExit(0)) return Access.Reader; }
                    catch (Exception) {
                        unconfirmed=activeReader; activeReader=null; access=Access.Failed;
                        return access;
                    }
                    activeReader.Dispose(); activeReader=null; access=Access.Failed;
                }
                return access;
            }
        }
    }
    [DllImport("advapi32.dll",SetLastError=true)]
    static extern bool GetTokenInformation(IntPtr token,int kind,out int value,int size,out int used);
    // Only a filtered administrator can consent as this same user. Credentials
    // for a different account would create a reader outside our user session.
    internal static bool CanRequest(bool alreadyHigh, bool read, int kind) {
        return !alreadyHigh && read && kind==3; // TokenElevationTypeLimited
    }
    System.IO.MemoryMappedFiles.MemoryMappedFile map;
    EventWaitHandle wake;
    string nonce;
    bool attempted;
    internal void Prepare() {
        if (attempted) return;
        attempted=true;
        access=Access.Standard;
        try {
            if (!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("LOL_PROBE"))) return;
            using (var me=System.Security.Principal.WindowsIdentity.GetCurrent()) {
                bool high=new System.Security.Principal.WindowsPrincipal(me).IsInRole(System.Security.Principal.WindowsBuiltInRole.Administrator);
                if (high) {
                    access=Access.Desktop;
                    Program.Log("玩法键：助手已是管理员，使用本进程");
                    return;
                }
                if (!LeagueAutoStart.IsManagedDesktop) return;
                int kind,used;
                bool read=GetTokenInformation(me.Token,18,out kind,4,out used);
                if (!CanRequest(false,read && used==4,kind)) {
                    Program.Log("玩法键：没有可用的同账户提升权限，使用普通输入");
                    return;
                }
            }
            string id=Guid.NewGuid().ToString("N"),name=@"Local\HaiDou.Playbook."+id;
            map=System.IO.MemoryMappedFiles.MemoryMappedFile.CreateNew(name,16,System.IO.MemoryMappedFiles.MemoryMappedFileAccess.ReadWrite);
            bool own;
            wake=new EventWaitHandle(false,EventResetMode.AutoReset,name+".wake",out own);
            if (!own) throw new IOException("玩法键会话冲突");
            nonce=id;
            // After a declined or failed desktop request never prompt again
            // for a separate helper. Keep the explicit hotkey-only retry.
            if (DesktopAccess.Outcome!=DesktopAccess.Consent.None) {
                started=true;
                access=DesktopAccess.Outcome==DesktopAccess.Consent.Cancelled ? Access.Cancelled : Access.ConsentFailed;
                return;
            }
            // Update and rollback inherit the desktop token, but not the prior
            // process's consent result. Leave any further request to the user.
            if (UpgradeHandoff.Pending || Program.RolledBack) {
                started=true;
                access=Access.Standard;
                return;
            }
            access=Access.Checking;
        } catch (Exception e) { access=Access.Failed; Dispose(); Program.Log("玩法键会话不可用："+e.Message); }
    }
    internal void Attach(ProcessStartInfo start) {
        start.EnvironmentVariables.Remove(Variable);
        if(nonce!=null) start.EnvironmentVariables[Variable]=nonce;
    }
    bool started;
    // Reuse the one session already attached to the game observer. Never launch
    // another reader while an old child is unconfirmed or a request is pending.
    Process unconfirmed;
    internal bool CanRetry {
        get {
            lock(readerLock) {
                if(disposed || nonce==null || activeReader!=null)return false;
                bool deferred=started && access==Access.Standard;
                if(!deferred && access!=Access.Cancelled && access!=Access.Failed && access!=Access.ConsentFailed)return false;
                if(unconfirmed!=null) {
                    try { if(!unconfirmed.WaitForExit(0))return false; }
                    catch(Exception){ return false; }
                    unconfirmed.Dispose(); unconfirmed=null;
                }
                return true;
            }
        }
    }
    internal void Retry() {
        lock(readerLock) {
            if(!CanRetry)return;
            started=false;
            Start();
        }
    }
    internal void Start() {
        // One automatic request per desktop lifetime, including resume and
        // concurrent startup checks. Only an explicit Retry may re-arm it.
        string id;
        lock (readerLock) {
            if (disposed || started || nonce==null) return;
            started=true;
            id=nonce;
            access=Access.Pending;
        }
        // Neither launching the UAC prompt nor receiving a PID proves readiness.
        Task.Run(delegate {
            Process reader=null;
            try {
                lock(readerLock) { if(disposed)return; }
                bool fresh;
                using (var ready=new EventWaitHandle(false,EventResetMode.ManualReset,
                        @"Local\HaiDou.Playbook."+id+".wake.ready",out fresh)) {
                    if (!fresh) throw new IOException("玩法键确认通道冲突");
                    lock(readerLock) { if(disposed)return; }
                    reader=LeagueAutoStart.StartPlaybookReader(id);
                    if (reader==null) throw new IOException("未能启动按键检测程序");
                    var timer=Stopwatch.StartNew();
                    while (!ready.WaitOne(100)) {
                        lock(readerLock) { if(disposed)return; }
                        if (reader.WaitForExit(0) || timer.ElapsedMilliseconds>=10000)
                            throw new IOException("组件未确认就绪");
                    }
                    if (reader.WaitForExit(0)) throw new IOException("组件已退出");
                    lock (readerLock) {
                        if (disposed) return;
                        Program.Log("玩法键：管理员组件已就绪 pid="+reader.Id);
                        activeReader=reader;
                        reader=null;
                        access=Access.Reader;
                    }
                }
            } catch(Exception e) {
                var win=e as Win32Exception;
                bool cancelled=win!=null && win.NativeErrorCode==1223;
                lock(readerLock) {
                    if(disposed)return;
                    unconfirmed=reader; reader=null;
                    access=cancelled?Access.Cancelled:Access.Failed;
                }
                Program.Log(cancelled?"玩法键：用户取消授权，本次使用普通输入":"玩法键：启动失败 "+e.Message);
            } finally { if(reader!=null)reader.Dispose(); }
        });
    }
    public void Dispose() {
        lock (readerLock) {
            disposed=true;
            if (unconfirmed!=null) {unconfirmed.Dispose(); unconfirmed=null;}
            if (activeReader!=null) { activeReader.Dispose(); activeReader=null; }
        }
        if (wake!=null) { wake.Dispose(); wake=null; }
        if (map!=null) { map.Dispose(); map=null; }
        nonce=null;
    }
}
