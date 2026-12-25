// ClaudeChat: a text chat with Claude inside the game.
//
// The chat key (F8) opens and closes the window, Enter sends, Page Up and Page Down scroll. An answer that comes while
// the window is closed is shown on screen for a while.
//
// This plugin only draws a window and passes text to chat_helper.py through files (see ChatMailbox.cs). It reads and
// changes nothing in the game, doesn't know about ControlSwitch, and never acts on what an answer says.
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using UnityEngine;

namespace ClaudeChat
{
    [BepInPlugin("local.claudechat", "ClaudeChat", "0.1.0")]
    public class Plugin : BaseUnityPlugin
    {
        private void Awake()
        {
            string dir = Path.Combine(Paths.BepInExRootPath, "ClaudeChat");
            Window.Log = Logger;
            Window.Key = Config.Bind("Chat", "Key", KeyCode.F8, "Opens and closes the chat.").Value;
            Window.PopupSeconds = Config.Bind("Chat", "PopupSeconds", 20f, "How long an answer stays on screen when the chat is closed. 0 is never.").Value;
            Window.TextSize = Mathf.Clamp(Config.Bind("Chat", "TextSize", 18, "For a screen 1080 lines high. It grows with the screen.").Value, 10, 40);
            Window.Mail = new ChatMailbox(dir);

            var go = new GameObject("ClaudeChatWindow");
            go.hideFlags = HideFlags.HideAndDontSave;
            DontDestroyOnLoad(go);
            go.AddComponent<Window>();

            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
                if (a.GetName().Name == "Unity.InputSystem") Logger.LogWarning("The game has Unity's newer input system: check that typing doesn't move the player");
            Logger.LogInfo("Press " + Window.Key + " to chat. Waiting for chat_helper.py in " + dir);
        }
    }

    [DefaultExecutionOrder(-32000)]
    public class Window : MonoBehaviour
    {
        internal static ManualLogSource Log;
        internal static ChatMailbox Mail;
        internal static KeyCode Key;
        internal static float PopupSeconds;
        internal static int TextSize;

        private const string Field = "ClaudeChatText";
        private const int MaxLines = 100;
        private const int MaxText = 1000;
        private const float AnswerSeconds = 150f; // longer than the helper's own limit
        private const float Width = 560f;

        private enum From { Player, Claude, Note }
        private class Line { public From From; public string Text; }

        private readonly List<Line> lines = new List<Line>();
        private bool open, helperAlive, toBottom;
        private string text = "";
        private Vector2 scroll;
        private float nextLook, askedAt, popupUntil;
        private GUIStyle box, field, small;
        private readonly GUIStyle[] styles = new GUIStyle[3];
        private Texture2D dark;

        private void FixedUpdate() { KeepKeysFromGame(); }

        private void Update()
        {
            KeepKeysFromGame();
            float now = Time.realtimeSinceStartup; // so that it also works while the game is paused
            if (now < nextLook) return;
            nextLook = now + 0.25f;
            try { Look(now); }
            catch (Exception e)
            {
                Log.LogError("Stopped looking for answers: " + e);
                nextLook = float.MaxValue;
                Add(From.Note, "The chat stopped working. Restart the game to use it again.");
            }
        }

        // Unity already keeps keys from its older input calls while a text field has the focus. This also covers held keys and the mouse.
        private void KeepKeysFromGame() { if (open) Input.ResetInputAxes(); }

        private void Look(float now)
        {
            helperAlive = Mail.HelperAlive;
            if (Mail.Waiting == null) return;
            bool isError;
            string answer = Mail.TakeAnswer(out isError);
            if (answer != null)
            {
                Add(isError ? From.Note : From.Claude, answer);
                popupUntil = now + PopupSeconds;
            }
            else if (now - askedAt > AnswerSeconds)
            {
                Mail.GiveUp();
                Add(From.Note, "No answer came. Is the chat helper still running?");
                popupUntil = now + PopupSeconds;
            }
        }

        private void Add(From from, string what)
        {
            lines.Add(new Line { From = from, Text = what });
            if (lines.Count > MaxLines) lines.RemoveAt(0);
            toBottom = true;
        }

        private void Send()
        {
            string question = text.Trim();
            if (question.Length == 0 || Mail.Waiting != null) return; // the text stays, to send later
            if (!helperAlive) { Add(From.Note, "The chat helper isn't running. Start start-chat.cmd, then press Enter again."); return; }
            try { Mail.Ask(question); }
            catch (Exception e)
            {
                Log.LogError("Not sent: " + e);
                Add(From.Note, "That could not be sent: " + e.Message);
                return;
            }
            askedAt = Time.realtimeSinceStartup;
            text = "";
            if (question == "/new") lines.Clear(); else Add(From.Player, question);
        }

        private void OnGUI()
        {
            Event e = Event.current;
            if (e.type == EventType.KeyDown && e.keyCode == Key && Key != KeyCode.None)
            {
                open = !open;
                toBottom = true;
                popupUntil = 0;
                if (!open) GUIUtility.keyboardControl = 0;
                e.Use();
                return;
            }
            bool popup = !open && lines.Count > 0 && Time.realtimeSinceStartup < popupUntil;
            if (!open && !popup) return;

            if (dark == null || box == null) MakeStyles();
            float scale = Mathf.Max(0.5f, Screen.height / 1080f);
            Matrix4x4 oldMatrix = GUI.matrix;
            int oldDepth = GUI.depth;
            GUI.matrix = Matrix4x4.Scale(new Vector3(scale, scale, 1f));
            GUI.depth = -1000; // in front
            float right = Screen.width / scale - Width - 20f;
            if (open) DrawChat(e, new Rect(right, 120f, Width, 800f));
            else DrawPopup(right);
            GUI.matrix = oldMatrix;
            GUI.depth = oldDepth;
        }

        private void DrawPopup(float x)
        {
            Line last = lines[lines.Count - 1];
            GUIStyle style = styles[(int)last.From];
            float height = Mathf.Min(style.CalcHeight(new GUIContent(last.Text), Width - 24f), 600f);
            GUI.Box(new Rect(x, 120f, Width, height + 44f), GUIContent.none, box);
            GUI.Label(new Rect(x + 12f, 128f, Width - 24f, height), last.Text, style);
            GUI.Label(new Rect(x + 12f, 132f + height, Width - 24f, 24f), Key + " opens the chat", small);
        }

        private void DrawChat(Event e, Rect r)
        {
            if (e.type == EventType.KeyDown)
            {
                if (e.keyCode == KeyCode.Return || e.keyCode == KeyCode.KeypadEnter) { Send(); e.Use(); }
                else if (e.keyCode == KeyCode.PageUp) { scroll.y -= 400f; e.Use(); }
                else if (e.keyCode == KeyCode.PageDown) { scroll.y += 400f; e.Use(); }
                else if (e.keyCode == KeyCode.Tab || e.character == '\t' || e.character == '\n') e.Use(); // Tab is the game's tablet
            }

            GUI.Box(r, GUIContent.none, box);
            string status = !helperAlive ? "Claude: the chat helper isn't running" : Mail.Waiting != null ? "Claude is thinking..." : "Claude: ready";
            GUI.Label(new Rect(r.x + 12f, r.y + 8f, r.width - 24f, 24f), status, small);

            var view = new Rect(r.x + 12f, r.y + 38f, r.width - 24f, r.height - 124f);
            float width = view.width - 20f;
            float total = 0f;
            foreach (Line line in lines) total += styles[(int)line.From].CalcHeight(new GUIContent(line.Text), width) + 10f;
            if (toBottom) scroll.y = total;
            if (e.type == EventType.Repaint) toBottom = false;
            scroll.y = Mathf.Clamp(scroll.y, 0f, Mathf.Max(0f, total - view.height));
            scroll = GUI.BeginScrollView(view, scroll, new Rect(0f, 0f, width, Mathf.Max(total, view.height)));
            float y = 0f;
            foreach (Line line in lines)
            {
                GUIStyle style = styles[(int)line.From];
                float height = style.CalcHeight(new GUIContent(line.Text), width);
                GUI.Label(new Rect(0f, y, width, height), line.Text, style);
                y += height + 10f;
            }
            GUI.EndScrollView();

            GUI.SetNextControlName(Field);
            text = GUI.TextField(new Rect(r.x + 12f, r.yMax - 78f, r.width - 24f, 38f), text, MaxText, field);
            GUI.Label(new Rect(r.x + 12f, r.yMax - 34f, r.width - 24f, 24f), "Enter sends, " + Key + " closes, Page Up/Down scrolls, /new starts over", small);
            if (GUI.GetNameOfFocusedControl() != Field) GUI.FocusControl(Field);
        }

        private void MakeStyles()
        {
            dark = new Texture2D(1, 1) { hideFlags = HideFlags.HideAndDontSave };
            dark.SetPixel(0, 0, new Color(0.05f, 0.06f, 0.08f, 0.92f));
            dark.Apply();
            box = new GUIStyle(GUI.skin.box);
            box.normal.background = dark;
            field = new GUIStyle(GUI.skin.textField) { fontSize = TextSize, alignment = TextAnchor.MiddleLeft };
            small = new GUIStyle(GUI.skin.label) { fontSize = 14, richText = false };
            small.normal.textColor = new Color(0.7f, 0.7f, 0.7f);
            Color[] colors = { new Color(0.55f, 0.8f, 1f), Color.white, new Color(1f, 0.75f, 0.4f) }; // in the order of From
            for (int i = 0; i < styles.Length; i++)
            {
                styles[i] = new GUIStyle(GUI.skin.label) { fontSize = TextSize, wordWrap = true, richText = false };
                styles[i].normal.textColor = colors[i];
            }
        }
    }
}
