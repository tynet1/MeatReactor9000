// AutopilotPanel: a window in the game to switch the autopilot on and off, set its targets and see what it does.
//
// F7 opens and closes it. Up and Down pick a line, Left and Right turn its value, Enter sends it, Delete gives a line's
// controls back to you. While the window is closed and the autopilot runs, one line at the top of the screen shows it.
//
// This plugin only draws and passes choices to autopanel.py through files (see PanelState.cs). It reads and changes
// nothing in the game and starts no programs.
using System;
using System.IO;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using UnityEngine;

namespace AutopilotPanel
{
    [BepInPlugin("local.autopilotpanel", "AutopilotPanel", "0.1.0")]
    public class Plugin : BaseUnityPlugin
    {
        private void Awake()
        {
            string dir = Path.Combine(Paths.BepInExRootPath, "AutopilotPanel");
            Window.Log = Logger;
            Window.Key = Config.Bind("Panel", "Key", KeyCode.F7, "Opens and closes the panel.").Value;
            Window.ShowLine = Config.Bind("Panel", "StatusLine", true, "Shows one line at the top while the autopilot runs and the panel is closed.").Value;
            Window.TextSize = Mathf.Clamp(Config.Bind("Panel", "TextSize", 18, "For a screen 1080 lines high. It grows with the screen.").Value, 10, 30);
            Window.State = new PanelState(dir);

            var go = new GameObject("AutopilotPanelWindow");
            go.hideFlags = HideFlags.HideAndDontSave;
            DontDestroyOnLoad(go);
            go.AddComponent<Window>();
            Logger.LogInfo("Press " + Window.Key + " for the autopilot. Waiting for autopanel.py in " + dir);
        }
    }

    [DefaultExecutionOrder(-32000)]
    public class Window : MonoBehaviour
    {
        internal static ManualLogSource Log;
        internal static PanelState State;
        internal static KeyCode Key;
        internal static bool ShowLine;
        internal static int TextSize;

        private const float Width = 760f;
        private bool open, broken;
        private float nextLook;
        private GUIStyle box, picked, normal, dim, warm;
        private Texture2D dark, light;

        private void FixedUpdate() { KeepKeysFromGame(); }

        private void Update()
        {
            KeepKeysFromGame();
            float now = Time.realtimeSinceStartup; // so that it also works while the game is paused
            if (broken || now < nextLook) return;
            nextLook = now + 0.5f;
            Try(State.Look);
        }

        // The arrow keys and Enter must not reach the game while the panel is open.
        private void KeepKeysFromGame() { if (open) Input.ResetInputAxes(); }

        private void Try(Action what)
        {
            try { what(); }
            catch (Exception e)
            {
                Log.LogError("The panel stopped: " + e);
                broken = true;
            }
        }

        private void OnGUI()
        {
            Event e = Event.current;
            if (e.type == EventType.KeyDown && e.keyCode == Key && Key != KeyCode.None) { open = !open; e.Use(); return; }
            bool line = !open && ShowLine && !broken && State.HelperAlive && State.Mode != "off" && State.Mode != "";
            if (!open && !line) return;
            if (dark == null || box == null) MakeStyles();
            if (open && !broken && e.type == EventType.KeyDown) Keys(e);

            float scale = Mathf.Max(0.5f, Screen.height / 1080f);
            Matrix4x4 oldMatrix = GUI.matrix;
            int oldDepth = GUI.depth;
            GUI.matrix = Matrix4x4.Scale(new Vector3(scale, scale, 1f));
            GUI.depth = -999; // in front, but behind the chat
            float middle = Screen.width / scale / 2f;
            if (open) Draw(new Rect(middle - Width / 2f, 90f, Width, 0f));
            else DrawLine(middle);
            GUI.matrix = oldMatrix;
            GUI.depth = oldDepth;
        }

        private void Keys(Event e)
        {
            switch (e.keyCode)
            {
                case KeyCode.UpArrow: Try(() => State.Move(-1)); break;
                case KeyCode.DownArrow: Try(() => State.Move(1)); break;
                case KeyCode.LeftArrow: Try(() => State.Turn(-1)); break;
                case KeyCode.RightArrow: Try(() => State.Turn(1)); break;
                case KeyCode.Return: case KeyCode.KeypadEnter: Try(State.Enter); break;
                case KeyCode.Delete: Try(State.GiveBack); break;
                default: return;
            }
            e.Use();
        }

        private void DrawLine(float middle)
        {
            string text = "Autopilot: " + State.Head;
            float width = Mathf.Min(normal.CalcSize(new GUIContent(text)).x + 24f, 1200f);
            var r = new Rect(middle - width / 2f, 6f, width, TextSize + 14f);
            GUI.Box(r, GUIContent.none, box);
            GUI.Label(new Rect(r.x + 12f, r.y + 2f, r.width - 24f, r.height), text, State.Mode == "flying" ? normal : warm);
        }

        private void Draw(Rect r)
        {
            float step = TextSize + 12f, x = r.x + 16f, width = r.width - 32f;
            bool alive = State.HelperAlive && !broken;
            string head = broken ? "The panel stopped working. Restart the game to use it again" : alive ? State.Head : "The helper isn't running. Start start-autopilot.cmd";
            float headHeight = warm.CalcHeight(new GUIContent(head), width);
            r.height = 120f + headHeight + step * State.Rows.Count + (TextSize + 8f) * (State.Notes.Count + 1);
            GUI.Box(r, GUIContent.none, box);

            float y = r.y + 10f;
            GUI.Label(new Rect(x, y, width, 24f), "Autopilot", dim);
            y += 26f;
            GUI.Label(new Rect(x, y, width, headHeight), head, alive && State.Mode == "flying" ? normal : warm);
            y += headHeight + 10f;
            float[] at = { 0f, 170f, 400f, 580f };
            if (State.Rows.Count > 1)
            {
                string[] titles = { "", "now", "target", "change to" };
                for (int i = 0; i < 4; i++) GUI.Label(new Rect(x + at[i], y, 200f, 24f), titles[i], dim);
            }
            y += 24f;
            for (int n = 0; n < State.Rows.Count; n++, y += step)
            {
                Row row = State.Rows[n];
                bool here = n == State.Selected;
                if (here) GUI.Box(new Rect(x - 8f, y, width + 16f, step), GUIContent.none, picked);
                GUI.Label(new Rect(x + at[0], y + 2f, 170f, step), row.Label, normal);
                GUI.Label(new Rect(x + at[1], y + 2f, 230f, step), row.Now, normal);
                GUI.Label(new Rect(x + at[2], y + 2f, 180f, step), row.Target, normal);
                if (row.Choices.Length > 0 && (here || row.Changed))
                    GUI.Label(new Rect(x + at[3], y + 2f, width - at[3], step), "< " + row.Picked + " >", row.Changed || row.Key == "run" ? warm : dim);
            }
            y += 8f;
            string said = State.Asking ? "Give the autopilot your plant? Enter again to fly, any arrow to cancel" : State.Said;
            GUI.Label(new Rect(x, y, width, TextSize + 8f), said, warm);
            y += TextSize + 10f;
            foreach (string note in State.Notes)
            {
                GUI.Label(new Rect(x, y, width, TextSize + 8f), note, dim);
                y += TextSize + 8f;
            }
            GUI.Label(new Rect(x, r.yMax - 26f, width, 24f), "Up/Down line   Left/Right change   Enter send   Delete: yours   " + Key + " close", dim);
        }

        private void MakeStyles()
        {
            dark = Plain(new Color(0.05f, 0.06f, 0.08f, 0.92f));
            light = Plain(new Color(0.2f, 0.32f, 0.42f, 0.9f));
            box = new GUIStyle(GUI.skin.box);
            box.normal.background = dark;
            picked = new GUIStyle(GUI.skin.box);
            picked.normal.background = light;
            normal = Text(TextSize, Color.white);
            warm = Text(TextSize, new Color(1f, 0.75f, 0.4f));
            dim = Text(15, new Color(0.7f, 0.7f, 0.7f));
        }

        private static GUIStyle Text(int size, Color color)
        {
            var s = new GUIStyle(GUI.skin.label) { fontSize = size, wordWrap = true, richText = false };
            s.normal.textColor = color;
            return s;
        }

        private static Texture2D Plain(Color color)
        {
            var t = new Texture2D(1, 1) { hideFlags = HideFlags.HideAndDontSave };
            t.SetPixel(0, 0, color);
            t.Apply();
            return t;
        }
    }
}
