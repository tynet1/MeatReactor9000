// ControlSwitch: operates the game's controls, one click per request.
//
// Request: BepInEx\ControlSwitch\request.txt holding "<control> <state>". Write it under another name and rename
// it, so that a half-written file is never read. The named controls are listed in Runner.
// Answer: one JSON file per request in BepInEx\ControlSwitch\results.
//
// Closing a breaker is special: the request waits up to 30 seconds for the sync pointer to pass the top slowly, with
// everything else in order (see SyncProblem and SyncGate), and clicks at that moment or not at all.
//
// "START_OPERATIONS request" presses the tablet's Start operations button. It is refused unless the communications
// screen is open and no request has been sent.
//
// "PANEL_<sector> on" switches on a control room panel's power lever; switching off is not possible here.
// "RPM_<n> raise" and "RPM_<n> lower" press a generator's speed trim button once, only while its breaker is open.
//
// The only thing this plugin does to the game is one call of the control's own click method per request, in Click.
// It writes no game fields and patches nothing. Other state is read from fields only.
//
// AnyControl.cs has the general ids for every switch, lever, push button and tablet button. ControlServer.cs takes the
// same requests over HTTP.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using BepInEx;
using BepInEx.Logging;
using UnityEngine;
using UObject = UnityEngine.Object;

namespace ControlSwitch
{
    [BepInPlugin("local.controlswitch", "ControlSwitch", Version)]
    public class Plugin : BaseUnityPlugin
    {
        internal const string Version = "0.18.1";
        private ControlServer server;

        private void Awake()
        {
            string dir = Path.Combine(Paths.BepInExRootPath, "ControlSwitch");
            Directory.CreateDirectory(Path.Combine(dir, "results"));
            Runner.Log = Logger;
            Runner.Dir = dir;

            var go = new GameObject("ControlSwitchRunner");
            go.hideFlags = HideFlags.HideAndDontSave;
            DontDestroyOnLoad(go);
            go.AddComponent<Runner>();

            Logger.LogInfo("Waiting for " + Path.Combine(dir, "request.txt"));
            StartServer();
        }

        private void StartServer()
        {
            bool enabled = Config.Bind("Server", "Enabled", true, "Take requests over HTTP as well as from request.txt.").Value;
            string address = Config.Bind("Server", "Address", "127.0.0.1", "127.0.0.1 is this PC only. Add this PC's own address on a network you trust, after a comma, to be reachable there.").Value.Trim();
            int port = Config.Bind("Server", "Port", 8787, "").Value;
            var token = Config.Bind("Server", "Token", "", "Callers send this in an X-Token header. Leave it empty to have one made. Keep it secret.");
            string blocked = Config.Bind("Controls", "Blocked", "", "Refuse ids that contain any of these, separated by commas. For example: loan, Emergency_shutdown").Value;
            Runner.Blocked = Array.ConvertAll(blocked.Split(','), part => part.Trim());
            if (!enabled) return;
            try
            {
                if (token.Value.Trim().Length == 0) token.Value = ControlServer.NewToken(); // BepInEx saves it
                server = new ControlServer(address, port, token.Value.Trim(), Version, delegate (string line) { Logger.LogWarning(line); });
                int count = server.Start();
                Runner.Server = server;
                Logger.LogInfo("Server: listening on " + count + " address(es), port " + port);
            }
            catch (Exception e) { Logger.LogError("Server: not started: " + e.GetType().Name + ": " + e.Message); }
        }
    }

    public partial class Runner : MonoBehaviour
    {
        // Key switches, by their Accion value: "on" or "off".
        private static readonly HashSet<string> Switches = new HashSet<string>
        {
            "REF_INICIAR_CIRCULACION_01", "REF_INICIAR_CIRCULACION_02", "REF_INICIAR_CIRCULACION_03",
            "CON_INICIAR_CIRCULACION_01", "CON_INICIAR_CIRCULACION_02", "CON_INICIAR_CIRCULACION_03",
            "PRE_CALENTADORES", "PRESURIZADOR_TERMOSTATO",
            "SUMINISTRO_EXTERNO_EN_DISTRIBUCION", // external power, on the electrical supply panel
        };
        // Generator breakers: "open" or "close". The value is the turbine's Id.
        private static readonly Dictionary<string, int> Breakers = new Dictionary<string, int>
        {
            { "BREAKER_1", 0 }, { "BREAKER_2", 1 }, { "BREAKER_3", 2 },
        };
        // Power levers of the control room panels, by their Sector value: only "on".
        private static readonly Dictionary<string, string> Levers = new Dictionary<string, string>
        {
            { "PANEL_REFRIGERANTE", "REFRIGERANTE" }, { "PANEL_PRESURIZADOR", "PRESURIZADOR" }, { "PANEL_NUCLEO", "NUCLEO" },
            { "PANEL_CONDENSADOR", "CONDENSADOR" }, { "PANEL_EVAPORADOR", "EVAPORADOR" }, { "PANEL_GENERADOR", "GENERADOR" },
            { "PANEL_COMBUSTIBLE", "COMBUSTIBLE" }, { "PANEL_BARRASCONTROL", "BARRASCONTROL" },
        };
        // Generator speed trim: "raise" or "lower", one press. The value is the turbine's Id.
        private static readonly Dictionary<string, int> Trims = new Dictionary<string, int>
        {
            { "RPM_1", 0 }, { "RPM_2", 1 }, { "RPM_3", 2 },
        };
        private const float TrimRaiseLimit = 3070f;
        private const string ExternalPower = "SUMINISTRO_EXTERNO_EN_DISTRIBUCION";

        // Closing out of sync could wreck a generator, so these limits are deliberately strict.
        private const float SyncSpeed = 3060f;
        private const float SyncSpeedTolerance = 1f;
        private const float SyncWaitSeconds = 30f;
        private const float AfterCloseSeconds = 10f;

        // The request to start operations, on the tablet. The button has its English label as its name, with a line break in it.
        private const string StartOperations = "START_OPERATIONS";
        private const string UiButton = "UnityEngine.UI.Button";

        private const float WatchSeconds = 5f;
        private const float HoldSeconds = 1f; // success once the state has held this long
        private const BindingFlags Declared = BindingFlags.Instance | BindingFlags.Static
            | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly;

        internal static ManualLogSource Log;
        internal static string Dir;
        internal static ControlServer Server;

        private readonly Dictionary<string, MethodInfo> clicks = new Dictionary<string, MethodInfo>();
        private bool started;
        private bool typesChecked;
        private float nextPoll;
        private float nextTypeCheck;
        private float nextSyncRead;
        private float nextSyncSearch;
        private readonly Dictionary<MonoBehaviour, string> syncReadings = new Dictionary<MonoBehaviour, string>();
        private readonly List<MonoBehaviour> statusLights = new List<MonoBehaviour>();
        private int resultNumber;
        private int syncLines;
        private const int MaxSyncLines = 1000; // a moving pointer changes every second

        private Attempt attempt;

        private class Attempt
        {
            public string Request = "", Control = "", Wanted = "", Before = "", After = "";
            public MonoBehaviour Holder; // the component whose field holds the state
            public FieldInfo State;
            public PendingRequest Caller; // null for a request file
            public bool IsBreaker, IsRequest, IsLever, IsTrim, IsGeneral, IsPress;
            public float SpeedBefore;
            public readonly Queue<Step> Steps = new Queue<Step>(); // for the general ids
            public float NextStep;
            public Walk Walk; // only for GO
            public int Changes;
            public float Start, LastChange;

            // Only for closing a breaker.
            public bool IsClose, Waiting;
            public MonoBehaviour Button;
            public MethodInfo Click;
            public SyncGate Gate;
            public string Blocked = "the pointer never reached the top"; // why the last pass of the top was not used
            public string Sync; // JSON: the readings when it clicked or gave up
            public readonly List<string> AfterClose = new List<string>(); // JSON: one reading a second
        }

        private void Update()
        {
            float now = Time.realtimeSinceStartup; // real time, so it also works while paused
            if (modDialog != null && !modDialog.isActiveAndEnabled) modDialog = null; // closed: if the player opens it again, it is theirs
            try
            {
                if (attempt != null)
                {
                    if (attempt.Waiting) WaitForSync(now); else Watch(now);
                }
                else
                {
                    if (!started) { started = true; DiscardOldRequest(); }
                    if (!typesChecked && now >= nextTypeCheck) { nextTypeCheck = now + 1f; CheckTypes(); }
                    if (now >= nextPoll) { nextPoll = now + 0.25f; Poll(now); }
                }
            }
            catch (Exception e)
            {
                Log.LogError("Stopped: " + e);
                Attempt a = attempt;
                attempt = null;
                if (a != null) Finish(a, "error", e.GetType().Name + ": " + e.Message);
            }

            if ((attempt != null && !attempt.IsClose) || now < nextSyncRead) return;
            nextSyncRead = now + 1f;
            try { LogSync(now); }
            catch (Exception e)
            {
                Log.LogError("Sync readings stopped: " + e);
                nextSyncRead = float.MaxValue;
            }
        }

        private static string RequestFile { get { return Path.Combine(Dir, "request.txt"); } }

        // A file left over from an earlier session must not act on this one.
        private static void DiscardOldRequest()
        {
            if (!File.Exists(RequestFile)) return;
            File.Delete(RequestFile);
            Log.LogWarning("Discarded a request that was there before the game started");
        }

        private void Poll(float now)
        {
            PendingRequest caller = Server == null ? null : Server.Next();
            string text;
            if (caller != null) text = caller.Text;
            else
            {
                if (!File.Exists(RequestFile)) return;
                try
                {
                    text = File.ReadAllText(RequestFile).Trim();
                    File.Delete(RequestFile); // before acting, so that a request can never run twice
                }
                catch (IOException) { return; }
            }

            var a = new Attempt { Request = text, Caller = caller };
            string refusal;
            try { refusal = Begin(a, now); }
            catch (Exception e)
            {
                attempt = null;
                Log.LogError("Request failed: " + e);
                Finish(a, "error", e.GetType().Name + ": " + e.Message);
                return;
            }
            if (refusal != null) Finish(a, "refused", refusal);
        }

        // Checks everything, then clicks once or, to close a breaker, starts waiting. Returns the reason if it refuses.
        private string Begin(Attempt a, float now)
        {
            string[] parts = a.Request.Split(new[] { ' ', '\t', '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length != 2) return "expected \"<control> <state>\"";
            a.Control = parts[0];
            a.Wanted = parts[1];
            if (a.Control == "LIST")
            {
                string list = a.Wanted.StartsWith("type:", StringComparison.Ordinal) ? TypeJson(a.Wanted.Substring(5)) : ListJson(a.Wanted);
                if (list == null) return "the list must be controls, tablet, things, backpack, player, dialog or type:<class name>";
                Deliver(a, list, DateTime.UtcNow);
                return null;
            }
            a.IsGeneral = IsGeneral(a.Control);
            int turbine;
            a.IsBreaker = Breakers.TryGetValue(a.Control, out turbine);
            a.IsRequest = a.Control == StartOperations;
            string sector;
            a.IsLever = Levers.TryGetValue(a.Control, out sector);
            if (!a.IsBreaker) a.IsTrim = Trims.TryGetValue(a.Control, out turbine);
            if (!a.IsBreaker && !a.IsRequest && !a.IsLever && !a.IsTrim && !a.IsGeneral && !Switches.Contains(a.Control)) return "this control is not on the allowed list";
            string[] states = a.IsRequest ? new[] { "request" } : a.IsLever ? new[] { "on" } : a.IsTrim ? new[] { "raise", "lower" }
                : a.IsBreaker ? new[] { "open", "close" } : new[] { "on", "off" };
            if (!a.IsGeneral && Array.IndexOf(states, a.Wanted) < 0) return "the state must be " + string.Join(" or ", states);
            a.IsClose = a.IsBreaker && a.Wanted == "close";

            string typeName = a.IsRequest ? UiButton : a.IsLever ? "InterruptorPalanca" : a.IsBreaker || a.IsTrim ? "PulsadorBoton" : "InterruptorTecla";
            string problem;
            MethodInfo click = null;
            MonoBehaviour button = null;
            if (a.IsGeneral)
            {
                problem = FindGeneral(a);
                if (problem != null) return problem;
                button = a.Button;
            }
            else
            {
                if (!clicks.TryGetValue(typeName, out click)) return "no usable click method on " + typeName;
                problem = a.IsRequest ? FindRequest(a, out button) : a.IsLever ? FindLever(a, sector, out button)
                    : a.IsBreaker ? FindGeneratorButton(a, turbine, a.Wanted == "open" ? "SYNC_BREAKER_ABRIR" : "SYNC_BREAKER_CERRAR", out button)
                    : a.IsTrim ? FindGeneratorButton(a, turbine, a.Wanted == "raise" ? "SYNC_RAIZE_RPM" : "SYNC_LOWER_RPM", out button)
                    : FindSwitch(a, out button);
                if (problem != null) return problem;
                if (button.GetType() != click.DeclaringType) return "the control is not the type that was checked at startup";
            }

            a.Before = a.After = ReadState(a);
            if (a.IsRequest && a.Before != "none") return "a request was already sent, or the state is not known: " + a.Before;
            if (a.IsTrim)
            {
                a.SpeedBefore = TurbineNumber(a.Holder, "_lastRPM");
                if (!true.Equals(Get(a.Holder, "_breakerAbierto"))) return "the breaker is not open";
                if (float.IsNaN(a.SpeedBefore)) return "cannot read the turbine speed";
                if (a.Wanted == "raise" && a.SpeedBefore > TrimRaiseLimit) return "the speed is " + a.Before + ", above " + Num(TrimRaiseLimit);
            }
            if (a.Before == a.Wanted && !a.IsPress)
            {
                Finish(a, "no_change", "already " + a.Before);
                return null;
            }

            a.Button = button;
            a.Click = click;
            if (a.IsClose)
            {
                a.Sync = SyncReading(a.Holder);
                problem = SyncProblem(a.Holder);
                if (problem != null) return problem;
                a.Gate = new SyncGate();
                a.Start = now;
                a.Waiting = true;
                attempt = a;
                Log.LogInfo("Waiting up to " + Num(SyncWaitSeconds) + " s to " + a.Request + ": " + a.Sync);
                return null;
            }
            attempt = a;
            Click(a, now);
            return null;
        }

        // The one place that acts on the game.
        private void Click(Attempt a, float now)
        {
            a.Start = a.LastChange = now;
            Log.LogInfo("Trying " + a.Request + ": now " + a.Before + ", timeScale " + Num(Time.timeScale) + ". " + (a.IsGeneral ? "Steps: " + a.Steps.Count : "Calling " + a.Click + " once"));
            Call(a, now);
        }

        private void Call(Attempt a, float now)
        {
            if (a.Walk != null) return; // it starts on the next frame
            try
            {
                if (!a.IsGeneral) a.Click.Invoke(a.Button, null);
                else
                {
                    Step step = a.Steps.Dequeue();
                    a.NextStep = now + step.Pause;
                    a.Start = now;
                    MonoBehaviour before = OpenDialog();
                    string title = DialogTitle(before);
                    step.Method.Invoke(step.Part ?? step.On, step.Args);
                    // Only a window that this very call opened counts, not one the player opens a moment later.
                    MonoBehaviour dialog = OpenDialog();
                    if (dialog != null && (dialog != before || DialogTitle(dialog) != title))
                    {
                        modDialog = dialog;
                        modDialogTitle = DialogTitle(dialog);
                    }
                }
            }
            catch (TargetInvocationException e)
            {
                attempt = null;
                a.After = ReadState(a);
                Log.LogError("The game's method threw: " + e.InnerException);
                Finish(a, "error", "the game's method threw " + e.InnerException.GetType().Name);
            }
        }

        // Runs every frame until it clicks or gives up.
        private void WaitForSync(float now)
        {
            Attempt a = attempt;
            string stop = null;
            if (a.Holder == null || a.Button == null || !a.Button.isActiveAndEnabled) stop = "the breaker controls went away while waiting";
            else if (ReadState(a) != a.Before) stop = "somebody else closed the breaker while waiting";
            if (stop == null)
            {
                object pointer = Get(a.Holder, "_puntero");
                if (!(pointer is int)) stop = "cannot read the sync pointer";
                else
                {
                    a.Gate.Observe((int)pointer, now, Time.time);
                    string problem = SyncProblem(a.Holder);
                    if ((int)pointer == 0)
                    {
                        if (problem == null && a.Gate.IsSlowAtTop(now, Time.time))
                        {
                            a.Sync = SyncReading(a.Holder);
                            a.Waiting = false;
                            Log.LogInfo("In sync after " + Num(now - a.Start) + " s: " + a.Sync);
                            Click(a, now);
                            return;
                        }
                        a.Blocked = "the pointer reached the top, but " + (problem ?? "it had not been seen moving slowly enough for long enough");
                    }
                    if (now - a.Start >= SyncWaitSeconds)
                        stop = "no safe moment in " + Num(SyncWaitSeconds) + " s: " + a.Blocked + (problem != null ? "; at the end, " + problem : "");
                }
            }
            if (stop == null) return;

            attempt = null;
            if (a.Holder != null) { a.After = ReadState(a); a.Sync = SyncReading(a.Holder); }
            else a.After = "unknown";
            Finish(a, "not_clicked", stop);
        }

        // Everything except the pointer. Returns what is wrong, or null.
        private static string SyncProblem(MonoBehaviour c)
        {
            if (!true.Equals(Get(c, "_breakerAbierto"))) return "the breaker is not open";
            if (!true.Equals(Get(c, "<IsEncendido>k__BackingField"))) return "the synchroscope is off";
            if (!IsGreen(c, "LuzGen")) return "the GEN light is not green";
            if (!IsGreen(c, "LuzBus")) return "the GRID light is not green";
            float speed = TurbineNumber(c, "_lastRPM");
            if (!(Math.Abs(speed - SyncSpeed) <= SyncSpeedTolerance)) // also true for NaN
                return "the turbine speed is " + Num(speed) + ", not within " + Num(SyncSpeedTolerance) + " of " + Num(SyncSpeed);
            return null;
        }

        private static bool IsGreen(MonoBehaviour synchroscope, string light)
        {
            var green = Get(synchroscope, "MatLuzSync") as Material;
            return green != null && MaterialName(Get(synchroscope, light)) == green.name;
        }

        private static float TurbineNumber(MonoBehaviour synchroscope, string field)
        {
            object turbine = Get(synchroscope, "Turbina");
            object v = ReferenceEquals(turbine, null) ? null : Get(turbine, field);
            return v is float ? (float)v : float.NaN;
        }

        private static string SyncReading(MonoBehaviour c)
        {
            return "{\"breaker\":" + Json(true.Equals(Get(c, "_breakerAbierto")) ? "open" : "close")
                + ",\"speed\":" + JsonNum(TurbineNumber(c, "_lastRPM")) + ",\"pointer\":" + (Get(c, "_puntero") ?? "null")
                + ",\"condition\":" + JsonNum(TurbineNumber(c, "Integridad"))
                + ",\"gen_light\":" + Json(MaterialName(Get(c, "LuzGen"))) + ",\"grid_light\":" + Json(MaterialName(Get(c, "LuzBus")))
                + ",\"sync_light\":" + Json(MaterialName(Get(c, "LuzSync"))) + "}";
        }

        private static string FindSwitch(Attempt a, out MonoBehaviour button)
        {
            button = null;
            int count = 0;
            foreach (MonoBehaviour c in Live("InterruptorTecla"))
            {
                if (!c.isActiveAndEnabled || EnumName(Get(c, "Accion")) != a.Control) continue;
                button = c;
                count++;
            }
            if (count != 1) return "found " + count + " active switches, expected 1";
            a.Holder = button;
            a.State = BoolField(button, "_estadoTecla");
            return a.State == null ? "cannot read the switch state" : null;
        }

        private static string FindLever(Attempt a, string sector, out MonoBehaviour button)
        {
            button = null;
            int count = 0;
            foreach (MonoBehaviour c in Live("InterruptorPalanca"))
            {
                if (!c.isActiveAndEnabled || EnumName(Get(c, "Sector")) != sector || EnumName(Get(c, "EnergiaDe")) != "SALA_CONTROL") continue;
                button = c;
                count++;
            }
            if (count != 1) return "found " + count + " active levers, expected 1";
            a.Holder = button;
            a.State = BoolField(button, "_estado");
            return a.State == null ? "cannot read the lever state" : null;
        }

        // The synchroscope of the right turbine holds the breaker state, and its buttons point back to it.
        private static string FindGeneratorButton(Attempt a, int turbine, string name, out MonoBehaviour button)
        {
            button = null;
            int scopes = 0;
            foreach (MonoBehaviour c in Live("Synchronoscope"))
            {
                if (TurbineId(c) != turbine) continue;
                a.Holder = c;
                scopes++;
            }
            if (scopes != 1) return "found " + scopes + " synchroscopes for this generator, expected 1";
            a.State = BoolField(a.Holder, "_breakerAbierto");
            if (a.State == null) return "cannot read the breaker state";

            int count = 0;
            foreach (MonoBehaviour c in Live("PulsadorBoton"))
            {
                if (!c.isActiveAndEnabled || c.gameObject.name != name) continue;
                if (Get(c, "ObjetoAsociado") as GameObject != a.Holder.gameObject) continue;
                button = c;
                count++;
            }
            return count != 1 ? "found " + count + " active buttons, expected 1 (is this generator selected on the panel?)" : null;
        }

        // The communications screen must be open, with exactly one active Start operations button on it.
        private static string FindRequest(Attempt a, out MonoBehaviour button)
        {
            button = null;
            int count = 0;
            foreach (MonoBehaviour c in Live("controlComunicaciones")) { a.Holder = c; count++; }
            if (count != 1) return "found " + count + " communications systems, expected 1";
            int screens = 0;
            foreach (MonoBehaviour c in Live("TabletComunicaciones")) if (c.isActiveAndEnabled) screens++;
            if (screens != 1) return "the tablet's communications screen is not open";

            count = 0;
            foreach (MonoBehaviour c in Live(UiButton))
            {
                if (!c.isActiveAndEnabled || PlainName(c.gameObject.name) != "start operations") continue;
                Transform parent = c.transform.parent;
                if (parent == null || PlainName(parent.name) != "solicitudes" || parent.parent == null || PlainName(parent.parent.name) != "centro de comunicaciones") continue;
                button = c;
                count++;
            }
            if (count != 1) return "found " + count + " Start operations buttons, expected 1 (is the communications screen open, in English?)";
            return true.Equals(Get(button, "m_Interactable")) ? null : "the Start operations button is not clickable";
        }

        private static string PlainName(string name) { return ControlNames.Plain(name); }

        // none: never sent. pending: waiting for an answer. approved: operations start at a known time.
        private static string RequestState(MonoBehaviour c)
        {
            string current = EnumName(Get(c, "<Actual>k__BackingField"));
            bool hasStart = !ReferenceEquals(Get(c, "<InicioOperaciones>k__BackingField"), null);
            if (current == "INICIO_DE_OPERACION") return "approved";
            var requests = Get(c, "_solicitudes") as System.Collections.IList; // a plain List
            if (requests == null) return "unknown";
            if (requests.Count > 0) return "pending";
            return current == "PARADA_MANTENIMIENTO" && !hasStart ? "none" : "other: " + current;
        }

        private void Watch(float now)
        {
            Attempt a = attempt;
            if (a.Holder == null && !a.IsPress) // Unity's test: destroyed, for example by loading a save
            {
                attempt = null;
                a.After = "unknown";
                Finish(a, "unknown", "the control was destroyed during the attempt");
                return;
            }

            if (a.Walk != null)
            {
                PendingRequest stop = Server == null ? null : Server.TakeIfNext("PLAYER/stop press");
                if (stop != null)
                {
                    a.Walk.Stopped = true;
                    stop.Answer("{\"request\":\"PLAYER/stop press\",\"outcome\":\"success\"}\n");
                }
                KeepWalking(a, now);
                return;
            }
            if (a.Steps.Count > 0)
            {
                if (now < a.NextStep) return;
                if (a.Steps.Peek().Wait != null && now - a.NextStep < StepWaitSeconds && a.Steps.Peek().Wait()) return;
                if (a.Steps.Peek().On == null || !a.Steps.Peek().On.isActiveAndEnabled)
                {
                    attempt = null;
                    a.After = ReadState(a);
                    Finish(a, "failed", "the control went away with " + a.Steps.Count + " steps left");
                    return;
                }
                Call(a, now);
                return; // the state is judged after the last step
            }
            if (a.IsPress && now - a.Start >= PressWatchSeconds)
            {
                attempt = null;
                a.After = ReadState(a);
                MonoBehaviour dialog = OpenDialog();
                Kind kind = KindOf(a.Control);
                bool known = a.Before != "unknown" && a.After != "unknown";
                if (kind != null && kind.Name == "KNOB" && known && a.Before == a.After) Finish(a, "no_change", "the dial did not move");
                else if (kind != null && kind.List == "things") Finish(a, "clicked", (known && a.Before == a.After ? "its state did not change" : "see its state") + "; the player holds " + Held());
                else Finish(a, "clicked", dialog != null ? "a confirmation window is open: see LIST dialog" : "read the plant to see what it did");
                return;
            }
            if (a.IsPress) return;
            string state = ReadState(a);
            if (state != a.After)
            {
                a.Changes++;
                a.After = state;
                a.LastChange = now;
                Log.LogInfo(Num(now - a.Start) + " s: now " + state);
            }
            bool ok = a.IsRequest ? state == "pending" || state == "approved" : a.IsTrim ? TrimMoved(a) : state == a.Wanted && (a.Changes == 1 || a.IsGeneral);
            if (a.IsTrim && ok) a.LastChange = a.Start - HoldSeconds; // the next press need not wait
            if (a.IsClose && (ok || a.AfterClose.Count > 0)) // closed at least once: record for 10 seconds, whatever happens
            {
                float t = now - a.Start;
                if (t >= a.AfterClose.Count) a.AfterClose.Add("{\"seconds\":" + Num(t) + ",\"reading\":" + SyncReading(a.Holder) + "}");
                if (t < AfterCloseSeconds) return;
            }
            else
            if (!(ok && now - a.LastChange >= HoldSeconds) && now - a.Start < WatchSeconds) return;

            attempt = null;
            Finish(a, ok ? "success" : "failed", "changed " + a.Changes + " times in " + Num(now - a.Start) + " s");
        }

        private static bool TrimMoved(Attempt a)
        {
            float moved = TurbineNumber(a.Holder, "_lastRPM") - a.SpeedBefore;
            return a.Wanted == "raise" ? moved >= 0.5f : moved <= -0.5f;
        }

        private static string ReadState(Attempt a)
        {
            if (a.IsGeneral) return a.Walk != null ? Place(a.Holder.transform) : a.Control.StartsWith("DIALOG/", StringComparison.Ordinal) ? (OpenDialog() == null ? "closed" : "open") : GeneralState(a.Holder, a.State);
            if (a.IsTrim) return Num(TurbineNumber(a.Holder, "_lastRPM"));
            if (a.IsRequest) return RequestState(a.Holder);
            bool v = (bool)a.State.GetValue(a.Holder);
            return a.IsBreaker ? (v ? "open" : "close") : (v ? "on" : "off");
        }

        // Logs the outcome and writes the result file for the caller.
        private void Finish(Attempt a, string outcome, string detail)
        {
            string line = "Result: " + outcome + " for \"" + a.Request + "\" (" + a.Before + " -> " + a.After + ", " + detail + ")";
            if (outcome == "success" || outcome == "no_change" || outcome == "clicked") Log.LogInfo(line);
            else Log.LogWarning(line);

            DateTime time = DateTime.UtcNow;
            string json = "{\"time\":" + Json(time.ToString("o", CultureInfo.InvariantCulture))
                + ",\"request\":" + Json(a.Request) + ",\"control\":" + Json(a.Control) + ",\"requested\":" + Json(a.Wanted)
                + ",\"before\":" + Json(a.Before) + ",\"after\":" + Json(a.After) + ",\"outcome\":" + Json(outcome)
                + ",\"detail\":" + Json(detail) + ",\"timeScale\":" + Num(Time.timeScale)
                + (a.Control == ExternalPower ? ",\"supply_light\":" + Json(SupplyLight()) : "")
                + (a.Sync == null ? "" : ",\"sync\":" + a.Sync)
                + (a.AfterClose.Count == 0 ? "" : ",\"after_close\":[" + string.Join(",", a.AfterClose.ToArray()) + "]") + "}\n";
            Deliver(a, json, time);
        }

        // Every answer is also kept as a file.
        private void Deliver(Attempt a, string json, DateTime time)
        {
            if (a.Caller != null) a.Caller.Answer(json);
            string file = Path.Combine(Path.Combine(Dir, "results"),
                time.ToString("yyyyMMdd-HHmmss", CultureInfo.InvariantCulture) + "-" + (++resultNumber).ToString("000", CultureInfo.InvariantCulture) + ".json");
            try
            {
                File.WriteAllText(file + ".partial", json, new UTF8Encoding(false));
                File.Move(file + ".partial", file);
            }
            catch (Exception e) { Log.LogError("Could not write the result file: " + e.Message); }
        }

        // The external power light on the supply panel as red/green/blue: 0/1/0 is green.
        private static string SupplyLight()
        {
            string found = "?";
            foreach (MonoBehaviour c in Live("LucesDeEstado"))
            {
                if (c.gameObject.name != "LUZ_SUM_EXTERNO_ENERGIA") continue;
                if (found != "?") return "?"; // more than one
                found = LightColor(c);
            }
            return found;
        }

        // Logs what the sync indicators show whenever they change, to compare with what the player sees.
        private void LogSync(float now)
        {
            bool missing = syncReadings.Count == 0;
            foreach (MonoBehaviour c in syncReadings.Keys) if (c == null) missing = true;
            if (missing)
            {
                if (now < nextSyncSearch) return;
                nextSyncSearch = now + 10f;
                syncReadings.Clear();
                statusLights.Clear();
                foreach (MonoBehaviour c in Live("Synchronoscope")) syncReadings[c] = "";
                foreach (MonoBehaviour c in Live("LucesDeEstado")) if (c.gameObject.name.StartsWith("TE_", StringComparison.Ordinal)) statusLights.Add(c);
            }
            foreach (MonoBehaviour c in new List<MonoBehaviour>(syncReadings.Keys))
            {
                int id = TurbineId(c);
                string s = "breaker " + (true.Equals(Get(c, "_breakerAbierto")) ? "open" : "closed")
                    + ", synchroscope " + (true.Equals(Get(c, "<IsEncendido>k__BackingField")) ? "on" : "off")
                    + ", sync light " + MaterialName(Get(c, "LuzSync")) + ", bus light " + MaterialName(Get(c, "LuzBus"))
                    + ", gen light " + MaterialName(Get(c, "LuzGen"))
                    + ", pointer " + Get(c, "_puntero") + ", ring " + RingLights(c)
                    + ", speeds gen " + Get(c, "_velocidadGen") + " bus " + Get(c, "_velocidadBus") + " sync " + Get(c, "_velSync")
                    + ", stable RPM " + LightColor("TE_" + id + "_RPM_ESTABLE") + ", minimum torque " + LightColor("TE_" + id + "_TORQUE_MINIMO");
                if (syncReadings[c] == s || syncLines >= MaxSyncLines) continue;
                syncReadings[c] = s;
                Log.LogInfo("Generator " + (id + 1) + ": " + s);
                if (++syncLines == MaxSyncLines) Log.LogInfo("Sync readings: enough logged for this session");
            }
        }

        // Numbers of the ring lights that are not switched off, and which light is highest on the panel.
        private static string RingLights(MonoBehaviour synchroscope)
        {
            var ring = Get(synchroscope, "Luces") as System.Collections.IList; // a plain array or List of renderers
            if (ring == null) return "?";
            var offMaterial = Get(synchroscope, "MatLuzApagada") as Material;
            var sb = new StringBuilder("lit");
            int top = -1;
            float topY = float.MinValue;
            for (int i = 0; i < ring.Count; i++)
            {
                var r = ring[i] as Renderer;
                if (r == null) continue;
                if (r.transform.position.y > topY) { topY = r.transform.position.y; top = i; }
                if (r.enabled && r.sharedMaterial != offMaterial) sb.Append(' ').Append(i).Append('=').Append(MaterialName(r));
            }
            return sb.Append(" (top is ").Append(top).Append(')').ToString();
        }

        private static string MaterialName(object renderer)
        {
            var r = renderer as Renderer;
            return r == null || r.sharedMaterial == null ? "?" : r.sharedMaterial.name;
        }

        private string LightColor(string name)
        {
            foreach (MonoBehaviour c in statusLights)
            {
                if (c != null && c.gameObject.name == name) return LightColor(c);
            }
            return "?";
        }

        private static string LightColor(MonoBehaviour c)
        {
            object light = Get(c, "<Luz>k__BackingField");
            object color = light == null ? null : Get(light, "_colorLuzActual");
            if (!(color is Color)) return "?";
            var k = (Color)color;
            return Num(k.r) + "/" + Num(k.g) + "/" + Num(k.b);
        }

        private static int TurbineId(MonoBehaviour synchroscope)
        {
            object turbine = Get(synchroscope, "Turbina");
            object id = ReferenceEquals(turbine, null) ? null : Get(turbine, "Id");
            return id is int ? (int)id : -1;
        }

        private static List<MonoBehaviour> Live(string typeName)
        {
            var found = new List<MonoBehaviour>();
            foreach (UObject o in Resources.FindObjectsOfTypeAll(typeof(MonoBehaviour)))
            {
                var c = o as MonoBehaviour;
                if (c != null && c.GetType().FullName == typeName && c.gameObject.scene.IsValid()) found.Add(c);
            }
            return found;
        }

        private static object Get(object owner, string name)
        {
            FieldInfo f = FindField(owner.GetType(), name);
            return f == null ? null : f.GetValue(owner);
        }

        private static FieldInfo BoolField(object owner, string name)
        {
            FieldInfo f = FindField(owner.GetType(), name);
            return f != null && f.FieldType == typeof(bool) && !f.IsStatic ? f : null;
        }

        private static FieldInfo FindField(Type type, string name)
        {
            for (Type t = type; t != null; t = t.BaseType)
            {
                FieldInfo f = t.GetField(name, Declared);
                if (f != null) return f;
            }
            return null;
        }

        private static string EnumName(object v)
        {
            return v != null && v.GetType().IsEnum ? Enum.Format(v.GetType(), v, "G") : null;
        }

        private static string Num(float v) { return v.ToString("0.##", CultureInfo.InvariantCulture); }

        private static string JsonNum(float v) { return float.IsNaN(v) || float.IsInfinity(v) ? "null" : Num(v); }

        private static string Json(string s)
        {
            var sb = new StringBuilder("\"");
            foreach (char c in s)
            {
                if (c == '"' || c == '\\') sb.Append('\\').Append(c);
                else if (c < ' ') sb.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                else sb.Append(c);
            }
            return sb.Append('"').ToString();
        }

        private void CheckTypes()
        {
            Assembly game = null;
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
                if (a.GetType("InterruptorTecla", false) != null) { game = a; break; }
            if (game == null) return; // not loaded yet: look again in a second
            typesChecked = true;
            CheckClick(game, "InterruptorTecla", "Clic");
            CheckClick(game, "PulsadorBoton", "Clic");
            CheckClick(game, "InterruptorPalanca", "Clic");
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
                if (a.GetType(UiButton, false) != null) { CheckClick(a, UiButton, "Press"); break; } // Press ignores disabled buttons
            try { LogMembers(game); }
            catch (Exception e) { Log.LogError("Could not write members.txt: " + e.Message); }
        }

        // Accepts the method only if there is exactly one, and it is an ordinary void method without parameters.
        private void CheckClick(Assembly game, string typeName, string methodName)
        {
            Type type = game.GetType(typeName, false);
            MethodInfo found = null;
            int count = 0;
            if (type != null)
                foreach (MethodInfo m in type.GetMethods(Declared))
                    if (m.Name == methodName) { found = m; count++; }
            if (count == 1 && !found.IsStatic && !found.IsGenericMethod && found.ReturnType == typeof(void) && found.GetParameters().Length == 0)
            {
                clicks[typeName] = found;
                Log.LogInfo(typeName + ": click method is ready, " + found);
            }
            else Log.LogWarning(typeName + ": no single \"Void " + methodName + "()\" (found " + count + "), its controls are refused");
        }

        // Names and signatures only: no method bodies are read.
        private static void LogMembers(Assembly game)
        {
            var sb = new StringBuilder();
            foreach (string name in MembersToLog)
            {
                Type type = game.GetType(name, false);
                foreach (Assembly other in AppDomain.CurrentDomain.GetAssemblies()) if (type == null) type = other.GetType(name, false);
                sb.Append(name).Append(type == null ? ": not found\n" : " : " + type.BaseType + "\n");
                if (type != null) AppendMembers(sb, type);
            }
            File.WriteAllText(Path.Combine(Dir, "members.txt"), sb.ToString(), new UTF8Encoding(false));
            Log.LogInfo("Wrote members.txt");
        }

        // The same for one class, with its nested classes, on request.
        private static string TypeJson(string name)
        {
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type type = a.GetType(name, false);
                if (type == null) continue;
                var sb = new StringBuilder(type + " : " + type.BaseType + "\n");
                AppendMembers(sb, type);
                return "{\"list\":\"type\",\"outcome\":\"success\",\"members\":" + Json(sb.ToString()) + "}\n";
            }
            return "{\"list\":\"type\",\"outcome\":\"failed\",\"detail\":\"no such class\"}\n";
        }

        private static void AppendMembers(StringBuilder sb, Type type)
        {
            foreach (Type n in type.GetNestedTypes(Declared)) if (!n.IsEnum) sb.Append("  Nested ").Append(n.FullName).Append('\n');
            foreach (Type e in type.GetNestedTypes(Declared)) if (e.IsEnum) sb.Append("  Enum ").Append(e.Name).Append(": ").Append(string.Join(", ", Enum.GetNames(e))).Append('\n');
            foreach (MemberInfo m in type.GetMembers(Declared))
            {
                if (!(m is FieldInfo) && !(m is MethodBase)) continue;
                try
                {
                    sb.Append("  ").Append(m.MemberType).Append(": ").Append(m);
                    var method = m as MethodBase;
                    if (method != null) foreach (ParameterInfo q in method.GetParameters()) sb.Append(" | ").Append(q.Name);
                    sb.Append('\n');
                }
                catch (Exception e) { sb.Append("  ").Append(m.Name).Append(" (").Append(e.GetType().Name).Append(")\n"); }
            }
        }
    }

    // Uses no Unity calls, so it can be tested on its own.
    public static class ControlNames
    {
        // One line, with control characters and runs of spaces as one space.
        public static string Tidy(string text)
        {
            return string.Join(" ", (text ?? "").Split(null as char[], StringSplitOptions.RemoveEmptyEntries));
        }

        // Without <b>, <color=...> and other formatting tags.
        public static string NoTags(string text)
        {
            var sb = new StringBuilder();
            string s = text ?? "";
            for (int i = 0; i < s.Length; i++)
            {
                int end = s[i] == '<' && i + 1 < s.Length && (char.IsLetter(s[i + 1]) || s[i + 1] == '/' || s[i + 1] == '#') ? s.IndexOf('>', i) : -1;
                if (end > 0) i = end; else sb.Append(s[i]);
            }
            return sb.ToString();
        }

        // What a card is called, without the live values around it: its first bold text, otherwise the first of its texts.
        public static string Title(string raw)
        {
            string s = raw ?? "";
            int start = s.IndexOf("<b>", StringComparison.OrdinalIgnoreCase);
            int end = start < 0 ? -1 : s.IndexOf("</b>", start, StringComparison.OrdinalIgnoreCase);
            string title = end > start ? Tidy(NoTags(s.Substring(start + 3, end - start - 3))) : "";
            if (title.Length > 0) return title;
            foreach (string line in s.Split('\f')) // a line break can be inside a title, as in Start operations
            {
                title = Tidy(NoTags(line));
                if (title.Length > 0) return title;
            }
            return "";
        }

        // The same without spaces, so that it can be part of an id.
        public static string Token(string text)
        {
            string s = Tidy(text).Replace(' ', '_');
            return s.Length == 0 ? "unnamed" : s;
        }

        // Lower case, with line breaks, other control characters and runs of spaces as one space, and invisible characters left out.
        public static string Plain(string name)
        {
            var sb = new StringBuilder();
            foreach (char c in name ?? "")
            {
                if (char.GetUnicodeCategory(c) == UnicodeCategory.Format) continue;
                if (!char.IsControl(c) && !char.IsWhiteSpace(c)) sb.Append(char.ToLowerInvariant(c));
                else if (sb.Length > 0 && sb[sb.Length - 1] != ' ') sb.Append(' ');
            }
            return sb.ToString().Trim();
        }
    }

    // Judges the sync pointer: 24 positions, 0 is the top. Uses no Unity calls, so it can be tested on its own.
    // Each interval is the shorter of real time and game time, so neither pausing nor time acceleration hides a fast pointer.
    public class SyncGate
    {
        public const float MinStepSeconds = 0.85f; // "about one light per second", with room for frame timing
        public const int StepsNeeded = 3;
        public const float StillSeconds = 3f;

        private int last = -1, direction, slowSteps;
        private bool stepSeen; // the time before the first step is only partly observed, so it is not counted
        private float lastReal, lastGame;

        public void Observe(int pointer, float real, float game)
        {
            if (pointer == last) return;
            if (last >= 0)
            {
                int d = ((pointer - last) % 24 + 24) % 24;
                d = d == 1 ? 1 : d == 23 ? -1 : 0; // 0: jumped
                bool slow = stepSeen && d != 0 && d == direction && Since(real, game) >= MinStepSeconds;
                slowSteps = slow ? slowSteps + 1 : 0;
                direction = d;
                stepSeen = true;
            }
            last = pointer;
            lastReal = real;
            lastGame = game;
        }

        public bool IsSlowAtTop(float real, float game)
        {
            return last == 0 && (slowSteps >= StepsNeeded || Since(real, game) >= StillSeconds);
        }

        private float Since(float real, float game) { return Math.Min(real - lastReal, game - lastGame); }
    }
}
