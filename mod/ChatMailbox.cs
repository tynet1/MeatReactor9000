// The file side of ClaudeChat: hands questions to chat_helper.py and picks up its answers, in one folder.
// It uses no Unity calls and knows nothing about the game, so it can be tested on its own.
//
//   question-<id>.txt   the player's text, UTF-8. Written under another name and renamed, so it is never read half-written
//   answer-<id>.txt     the first line is "ok" or "error", the rest is the text to show
//   helper-alive        the helper rewrites this every second
using System;
using System.IO;
using System.Text;

namespace ClaudeChat
{
    public class ChatMailbox
    {
        private const double AliveSeconds = 6;
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
        private readonly string dir;

        public string Waiting { get; private set; } // the id of the question without an answer yet, or null

        public ChatMailbox(string dir)
        {
            this.dir = dir;
            Directory.CreateDirectory(dir);
            foreach (string pattern in new[] { "question-*", "answer-*" }) // from an earlier session of the game
                foreach (string file in Directory.GetFiles(dir, pattern)) TryDelete(file);
        }

        public bool HelperAlive
        {
            // A missing file gives the year 1601.
            get { return Math.Abs((DateTime.UtcNow - File.GetLastWriteTimeUtc(Path.Combine(dir, "helper-alive"))).TotalSeconds) < AliveSeconds; }
        }

        public void Ask(string text)
        {
            if (Waiting != null) throw new InvalidOperationException("the last question has no answer yet");
            string id = DateTime.UtcNow.Ticks.ToString();
            string part = Path.Combine(dir, id + ".tmp");
            File.WriteAllText(part, text, Utf8);
            File.Move(part, QuestionFile(id));
            Waiting = id;
        }

        // Null while there is no answer.
        public string TakeAnswer(out bool isError)
        {
            isError = false;
            if (Waiting == null) return null;
            string file = Path.Combine(dir, "answer-" + Waiting + ".txt");
            if (!File.Exists(file)) return null;
            string all;
            try { all = File.ReadAllText(file, Utf8); }
            catch (IOException) { return null; } // tried again at the next look
            TryDelete(file);
            Waiting = null;
            int end = all.IndexOf('\n');
            isError = end < 0 || all.Substring(0, end).Trim() != "ok";
            return (end < 0 ? all : all.Substring(end + 1)).Trim();
        }

        public void GiveUp()
        {
            if (Waiting != null) TryDelete(QuestionFile(Waiting));
            Waiting = null;
        }

        private string QuestionFile(string id) { return Path.Combine(dir, "question-" + id + ".txt"); }

        private static void TryDelete(string file)
        {
            try { File.Delete(file); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }
}
