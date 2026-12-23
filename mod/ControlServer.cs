// The network side of ControlSwitch: a small HTTP server that queues requests for the game's own thread and returns the answers.
// It uses no Unity calls and never touches the game itself, so it can be tested on its own.
//
//   GET  /health              is the plugin alive (no token needed)
//   POST /request             the body is "<control> <state>", the same text as request.txt; the answer is the result as JSON
//
// Every /request must carry the token from the plugin's settings file in an X-Token header.
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

namespace ControlSwitch
{
    public class PendingRequest
    {
        public readonly string Text;
        private readonly ManualResetEvent done = new ManualResetEvent(false);
        private string answer;
        private int state; // 0 waiting, 1 taken by the game, 2 given up

        public PendingRequest(string text) { Text = text; }

        // The game thread takes a request, unless the caller has already been told that it was not carried out.
        public bool Take() { return Interlocked.CompareExchange(ref state, 1, 0) == 0; }

        public void Answer(string json) { answer = json; done.Set(); }

        // Null if nothing came in time. taken says whether the game may still carry it out.
        public string Wait(int pickUpMs, int finishMs, out bool taken)
        {
            taken = true;
            if (done.WaitOne(pickUpMs)) return answer;
            if (Interlocked.CompareExchange(ref state, 2, 0) == 0) { taken = false; return null; }
            return done.WaitOne(finishMs) ? answer : null;
        }
    }

    public class ControlServer
    {
        private const int MaxBody = 2000;
        private const int MaxQueue = 20;

        private readonly List<HttpListener> listeners = new List<HttpListener>(); // one per address, so that one that is missing doesn't stop the others
        private readonly Queue<PendingRequest> queue = new Queue<PendingRequest>();
        private readonly byte[] token;
        private readonly string version;
        private readonly Action<string> log;
        private readonly int pickUpMs, finishMs;

        public ControlServer(string addresses, int port, string token, string version, Action<string> log, int pickUpMs = 5000, int finishMs = 200000)
        {
            if (string.IsNullOrEmpty(token) || token.Length < 16) throw new ArgumentException("the token must have at least 16 characters");
            this.token = Encoding.UTF8.GetBytes(token);
            this.version = version;
            this.log = log;
            this.pickUpMs = pickUpMs;
            this.finishMs = finishMs;
            foreach (string address in addresses.Split(','))
            {
                if (address.Trim().Length == 0) continue;
                var listener = new HttpListener();
                listener.Prefixes.Add("http://" + address.Trim() + ":" + port + "/");
                listeners.Add(listener);
            }
        }

        public static string NewToken()
        {
            var bytes = new byte[24];
            using (var random = RandomNumberGenerator.Create()) random.GetBytes(bytes);
            var sb = new StringBuilder();
            foreach (byte b in bytes) sb.Append(b.ToString("x2"));
            return sb.ToString();
        }

        // Returns how many addresses it listens on.
        public int Start()
        {
            int started = 0;
            foreach (HttpListener one in listeners)
            {
                HttpListener listener = one;
                try { listener.Start(); }
                catch (Exception e) { log("Server: cannot listen on address " + (listeners.IndexOf(one) + 1) + " in the settings: " + e.Message); continue; }
                started++;
                new Thread(delegate () { Listen(listener); }) { IsBackground = true, Name = "ControlSwitch server" }.Start();
            }
            return started;
        }

        public void Stop()
        {
            foreach (HttpListener listener in listeners) try { listener.Close(); } catch (ObjectDisposedException) { }
        }

        // Called on the game's thread. Null when there is nothing to do.
        public PendingRequest Next()
        {
            lock (queue)
            {
                while (queue.Count > 0)
                {
                    PendingRequest p = queue.Dequeue();
                    if (p.Take()) return p;
                }
                return null;
            }
        }

        // Takes the first waiting request only if it is this one, so that a long request can be stopped.
        public PendingRequest TakeIfNext(string text)
        {
            lock (queue)
            {
                if (queue.Count == 0 || queue.Peek().Text != text) return null;
                PendingRequest p = queue.Dequeue();
                return p.Take() ? p : null;
            }
        }

        private void Listen(HttpListener listener)
        {
            while (listener.IsListening)
            {
                HttpListenerContext context;
                try { context = listener.GetContext(); }
                catch (Exception) { if (!listener.IsListening) return; Thread.Sleep(100); continue; }
                ThreadPool.QueueUserWorkItem(delegate { Handle(context); });
            }
        }

        private void Handle(HttpListenerContext c)
        {
            try
            {
                int status;
                string json = Respond(c.Request, out status);
                byte[] body = Encoding.UTF8.GetBytes(json);
                c.Response.StatusCode = status;
                c.Response.ContentType = "application/json; charset=utf-8";
                c.Response.ContentLength64 = body.Length;
                c.Response.OutputStream.Write(body, 0, body.Length);
                c.Response.Close();
            }
            catch (Exception e)
            {
                log("Server: " + e.GetType().Name + ": " + e.Message);
                try { c.Response.Abort(); } catch (Exception) { }
            }
        }

        private string Respond(HttpListenerRequest r, out int status)
        {
            string path = r.Url.AbsolutePath;
            if (path == "/health" && r.HttpMethod == "GET") { status = 200; return "{\"plugin\":\"ControlSwitch\",\"version\":\"" + version + "\"}"; }
            if (path != "/request") { status = 404; return Error("no such address"); }
            if (r.HttpMethod != "POST") { status = 405; return Error("use POST"); }
            if (!Matches(r.Headers["X-Token"])) { status = 401; return Error("missing or wrong X-Token"); }
            if (r.ContentLength64 < 0 || r.ContentLength64 > MaxBody) { status = 413; return Error("the body must have a length of at most " + MaxBody); }

            string text;
            using (var reader = new StreamReader(r.InputStream, new UTF8Encoding(false))) text = reader.ReadToEnd().Trim();
            var p = new PendingRequest(text);
            lock (queue)
            {
                if (queue.Count >= MaxQueue) { status = 503; return Error("too many requests are waiting"); }
                queue.Enqueue(p);
            }
            bool taken;
            string answer = p.Wait(pickUpMs * Math.Max(1, Waiting()), finishMs, out taken);
            if (answer != null) { status = 200; return answer; }
            status = 504;
            return Error(taken ? "no answer in time: the request may have been carried out" : "the game did not pick this up, and it will not be carried out");
        }

        private int Waiting() { lock (queue) return queue.Count; }

        // Takes the same time wherever the first difference is.
        private bool Matches(string given)
        {
            if (given == null) return false;
            byte[] g = Encoding.UTF8.GetBytes(given);
            int different = g.Length ^ token.Length;
            for (int i = 0; i < token.Length; i++) different |= token[i] ^ (g.Length == 0 ? 0 : g[i % g.Length]);
            return different == 0;
        }

        private static string Error(string text) { return "{\"error\":\"" + text + "\"}"; }
    }
}
