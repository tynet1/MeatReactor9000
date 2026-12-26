// What the autopilot panel shows and which choice is picked. It exchanges files with autopanel.py in one folder (described there).
// It uses no Unity calls and knows nothing about the game, so it can be tested on its own.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace AutopilotPanel
{
    public class Row
    {
        public string Key, Label, Now, Target;
        public string[] Choices;
        public int Start; // the choice that is in force
        public int Pick;  // the one the player has turned to
        public bool Changed { get { return Pick != Start; } }
        public string Picked { get { return Choices.Length == 0 ? "" : Choices[Pick]; } }
    }

    public class PanelState
    {
        private const double AliveSeconds = 6;
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
        private readonly string dir;
        private DateTime read;
        private int sent;

        public string Mode { get; private set; }
        public string Head { get; private set; }
        public string Said { get; private set; }
        public bool HelperAlive { get; private set; }
        public bool Asking { get; private set; } // the autopilot gets the plant only after a second Enter
        public int Selected { get; private set; }
        public readonly List<Row> Rows = new List<Row>();
        public readonly List<string> Notes = new List<string>();

        public PanelState(string dir)
        {
            this.dir = dir;
            Mode = Head = Said = "";
            Directory.CreateDirectory(dir);
            foreach (string file in Directory.GetFiles(dir, "command-*")) TryDelete(file); // from an earlier session of the game
        }

        public Row Current { get { return Selected < Rows.Count ? Rows[Selected] : null; } }

        // Takes the latest file. Call it a few times a second.
        public void Look()
        {
            string file = Path.Combine(dir, "panel.txt");
            DateTime written = File.GetLastWriteTimeUtc(file); // the year 1601 if there is none
            HelperAlive = Math.Abs((DateTime.UtcNow - written).TotalSeconds) < AliveSeconds;
            if (!HelperAlive) { Rows.Clear(); Notes.Clear(); Mode = Said = ""; Asking = false; Selected = 0; read = DateTime.MinValue; return; }
            if (written == read) return;
            string[] lines;
            try
            {
                // The helper must be able to replace it meanwhile.
                using (var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var reader = new StreamReader(stream, Utf8)) lines = reader.ReadToEnd().Split('\n');
            }
            catch (IOException) { return; }
            catch (UnauthorizedAccessException) { return; }
            read = written;
            Take(lines);
        }

        public void Take(string[] lines)
        {
            var old = new List<Row>(Rows);
            string selected = Current == null ? null : Current.Key, mode = Mode;
            Rows.Clear();
            Notes.Clear();
            Said = "";
            foreach (string raw in lines)
            {
                string line = raw.TrimEnd('\r');
                int at = line.IndexOf('=');
                if (at < 0) continue;
                string value = line.Substring(at + 1);
                switch (line.Substring(0, at))
                {
                    case "mode": Mode = value; break;
                    case "head": Head = value; break;
                    case "said": Said = value; break;
                    case "note": Notes.Add(value); break;
                    case "row": AddRow(value, old); break;
                }
            }
            Selected = Math.Max(0, Rows.FindIndex(r => r.Key == selected));
            if (Mode != mode) Asking = false;
        }

        private void AddRow(string text, List<Row> old)
        {
            string[] p = text.Split('|');
            int start;
            if (p.Length != 6 || !int.TryParse(p[5], out start)) return;
            var row = new Row { Key = p[0], Label = p[1], Now = p[2], Target = p[3], Choices = p[4].Length == 0 ? new string[0] : p[4].Split(',') };
            row.Start = row.Pick = Math.Max(0, Math.Min(start, row.Choices.Length - 1));
            Row before = old.Find(r => r.Key == row.Key);
            if (before != null && before.Changed) // what the player is turning to stays, if it still exists
            {
                int same = Array.IndexOf(row.Choices, before.Picked);
                if (same >= 0) row.Pick = same;
            }
            Rows.Add(row);
        }

        public void Move(int by)
        {
            Asking = false;
            if (Rows.Count > 0) Selected = (Selected + by + Rows.Count) % Rows.Count;
        }

        public void Turn(int by)
        {
            Asking = false;
            Row r = Current;
            if (r != null && r.Choices.Length > 0) r.Pick = Math.Max(0, Math.Min(r.Pick + by, r.Choices.Length - 1));
        }

        public void Enter()
        {
            Row r = Current;
            if (r == null || r.Choices.Length == 0) return;
            if (r.Picked == "fly" && !Asking) { Asking = true; return; }
            Asking = false;
            Send(r.Key + " " + r.Picked);
            r.Start = r.Pick;
        }

        // Gives the controls of the selected row back to the player.
        public void GiveBack()
        {
            Asking = false;
            Row r = Current;
            if (r != null && r.Key != "run") { Send(r.Key + " off"); r.Pick = r.Start; }
        }

        private void Send(string line)
        {
            string id = DateTime.UtcNow.Ticks.ToString() + "-" + (sent++ % 1000).ToString("000");
            string part = Path.Combine(dir, id + ".tmp");
            File.WriteAllText(part, line, Utf8);
            File.Move(part, Path.Combine(dir, "command-" + id + ".txt"));
        }

        private static void TryDelete(string file)
        {
            try { File.Delete(file); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }
}
