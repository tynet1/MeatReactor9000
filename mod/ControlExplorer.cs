// ControlExplorer: a read-only field dumper for BepInEx 5.
//
// Read-only rule: game state is read only with FieldInfo.GetValue. This file must not call game methods or
// property getters, invoke events or delegates, set game values, patch anything, or use the network.
// Virtual calls on game objects (ToString, Equals, GetHashCode, IEnumerable) count as game methods too.
//
// To request a scan, write the pattern to another file name and rename it to request.txt, so that a
// half-written file is never read.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using BepInEx;
using BepInEx.Logging;
using UnityEngine;
using UnityEngine.Events;
using UObject = UnityEngine.Object;

namespace ControlExplorer
{
    [BepInPlugin("local.controlexplorer", "ControlExplorer", "0.1.0")]
    public class Plugin : BaseUnityPlugin
    {
        private void Awake()
        {
            string dir = Path.Combine(Paths.BepInExRootPath, "ControlExplorer");
            Directory.CreateDirectory(dir);
            Runner.Log = Logger;
            Runner.Dir = dir;

            // A separate object, because some games destroy the one BepInEx uses.
            var go = new GameObject("ControlExplorerRunner");
            go.hideFlags = HideFlags.HideAndDontSave;
            DontDestroyOnLoad(go);
            go.AddComponent<Runner>();

            Logger.LogInfo("Waiting for " + Path.Combine(dir, "request.txt") + " (Unity " + Application.unityVersion + ")");
        }
    }

    public class Runner : MonoBehaviour
    {
        internal static ManualLogSource Log;
        internal static string Dir;

        private const double FrameBudgetMs = 4.0;
        private readonly Stopwatch frame = new Stopwatch();
        private float nextPoll;
        private Scan scan;
        private IEnumerator steps;

        private void Update()
        {
            try
            {
                if (steps != null) { Step(); return; }
                float now = Time.realtimeSinceStartup; // real time, so it also works while paused
                if (now < nextPoll) return;
                nextPoll = now + 1f;
                Poll();
            }
            catch (Exception e)
            {
                Log.LogError("Scan failed: " + e);
                EndScan();
            }
        }

        private void OnDestroy() { EndScan(); }

        private void EndScan()
        {
            steps = null;
            if (scan != null) scan.Close();
            scan = null;
        }

        private void Step()
        {
            frame.Reset();
            frame.Start();
            while (frame.Elapsed.TotalMilliseconds < FrameBudgetMs)
            {
                if (steps.MoveNext()) continue;
                Log.LogInfo(scan.Summary);
                EndScan();
                return;
            }
        }

        private void Poll()
        {
            string request = Path.Combine(Dir, "request.txt");
            if (!File.Exists(request)) return;

            string pattern;
            try
            {
                pattern = File.ReadAllText(request).Trim();
                File.Delete(request);
            }
            catch (IOException) { return; } // still being written: try again in a second

            Regex regex;
            try
            {
                regex = new Regex(pattern, RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, TimeSpan.FromMilliseconds(200));
            }
            catch (ArgumentException e)
            {
                Log.LogError("Invalid pattern \"" + pattern + "\": " + e.Message);
                return;
            }

            Log.LogInfo("Scanning for \"" + pattern + "\"");
            scan = new Scan(regex, Dir, this);
            steps = scan.Run();
        }
    }

    internal class Scan
    {
        private const int MaxDepth = 3;
        private const int MaxItems = 20;
        private const int MaxRowsPerField = 2000;
        private const int MaxText = 1000;
        private const BindingFlags Declared =
            BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly;
        private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        private readonly Regex regex;
        private readonly string dir;
        private readonly MonoBehaviour self;
        private readonly Dictionary<Type, FieldInfo[]> componentFields = new Dictionary<Type, FieldInfo[]>();
        private readonly Dictionary<Type, FieldInfo[]> plainFields = new Dictionary<Type, FieldInfo[]>();
        private readonly List<object> ancestors = new List<object>();
        private StreamWriter writer;
        private string prefix; // object, id and component columns of the current component
        private int rows;
        private int components;

        internal string Summary = "";

        internal Scan(Regex regex, string dir, MonoBehaviour self)
        {
            this.regex = regex;
            this.dir = dir;
            this.self = self;
        }

        internal void Close()
        {
            if (writer == null) return;
            StreamWriter w = writer;
            writer = null;
            try { w.Dispose(); } catch (IOException) { }
        }

        // Each yield is a point where the runner may wait for the next frame.
        internal IEnumerator Run()
        {
            var clock = Stopwatch.StartNew();
            int n = 1;
            string final;
            do { final = Path.Combine(dir, "scan-" + (n++).ToString("000", Inv) + ".tsv"); } while (File.Exists(final));
            string partial = final + ".partial";

            writer = new StreamWriter(partial, false, new UTF8Encoding(false));
            writer.NewLine = "\n";
            writer.WriteLine("object\tid\tcomponent\tfield\ttype\tvalue");

            UObject[] all = Resources.FindObjectsOfTypeAll(typeof(MonoBehaviour));
            yield return null;

            foreach (UObject o in all)
            {
                var c = o as MonoBehaviour;
                FieldInfo[] fields = Begin(c);
                yield return null;
                if (fields == null) continue;
                components++;
                foreach (FieldInfo f in fields)
                {
                    if (c == null) { Row("@destroyed", "", "destroyed during the scan"); break; }
                    rows = 0;
                    ancestors.Clear();
                    ancestors.Add(c);
                    Field(c, f, FieldLabel(fields, f), 1);
                    yield return null;
                }
            }

            Close();
            File.Move(partial, final);
            Summary = "Wrote " + final + ": " + components + " components of " + all.Length + " checked, "
                + clock.Elapsed.TotalSeconds.ToString("0.0", Inv) + " s";
        }

        // Returns the fields to write if the component matches, otherwise null.
        private FieldInfo[] Begin(MonoBehaviour c)
        {
            if (c == null || ReferenceEquals(c, self)) return null;
            Type t = c.GetType();
            string path;
            try
            {
                if (!c.gameObject.scene.IsValid()) return null; // prefabs and other assets
                path = PathOf(c.transform);
                if (!regex.IsMatch(path + "/" + t.FullName)) return null;
            }
            catch (RegexMatchTimeoutException)
            {
                Runner.Log.LogWarning("Pattern took too long on one object, skipped it");
                return null;
            }

            rows = 0;
            prefix = Clean(path) + "\t" + c.GetInstanceID().ToString(Inv) + "\t" + Clean(t.FullName) + "\t";
            Row("@activeInHierarchy", "bool", c.gameObject.activeInHierarchy ? "True" : "False");
            Row("@enabled", "bool", c.enabled ? "True" : "False");
            try { return ComponentFields(t); }
            catch (Exception e)
            {
                Row("@fields", "", "(error: " + e.GetType().Name + ": " + e.Message + ")");
                return new FieldInfo[0];
            }
        }

        private void Field(object owner, FieldInfo f, string label, int depth)
        {
            try
            {
                if (f.FieldType.IsPointer) { Row(label, f.FieldType.Name, "(pointer)"); return; }
                Value(f.GetValue(owner), f.FieldType, label, depth);
            }
            catch (Exception e)
            {
                Row(label, "", "(error: " + e.GetType().Name + ": " + e.Message + ")");
            }
        }

        private void Value(object v, Type declared, string label, int depth)
        {
            if (rows > MaxRowsPerField) return;
            if (ReferenceEquals(v, null)) { Row(label, TypeName(declared), "(null)"); return; }

            Type t = v.GetType();
            string typeName = TypeName(t);

            string simple = Simple(v, t);
            if (simple != null) { Row(label, typeName, simple); return; }

            var unity = v as UObject;
            if (!ReferenceEquals(unity, null)) { Row(label, typeName, Describe(unity)); return; }

            var del = v as Delegate;
            if (del != null) { Row(label, typeName, Describe(del)); return; }

            var unityEvent = v as UnityEventBase;
            if (unityEvent != null) { UnityEventRows(unityEvent, typeName, label); return; }

            var array = v as Array;
            bool isList = t.IsGenericType && t.GetGenericTypeDefinition() == typeof(List<>);
            if (array != null || isList)
            {
                if (array != null && array.Rank != 1) { Row(label, typeName, "length=" + array.Length.ToString(Inv)); return; }
                // Only real arrays and List<T> get here, so these are library calls.
                var list = (IList)v;
                int count = list.Count;
                Row(label, typeName, "count=" + count.ToString(Inv));
                if (count == 0 || !Enter(v, label, typeName, depth)) return;
                Type item = array != null ? t.GetElementType() : t.GetGenericArguments()[0];
                for (int i = 0; i < count && i < MaxItems; i++)
                {
                    string itemLabel = label + "[" + i.ToString(Inv) + "]";
                    try { Value(list[i], item, itemLabel, depth + 1); }
                    catch (Exception e) { Row(itemLabel, "", "(error: " + e.GetType().Name + ": " + e.Message + ")"); }
                }
                if (count > MaxItems) Row(label + "[...]", "", "(" + (count - MaxItems).ToString(Inv) + " more)");
                Leave();
                return;
            }

            if (t.IsGenericType && t.GetGenericTypeDefinition() == typeof(Dictionary<,>))
            {
                Row(label, typeName, "count=" + ((ICollection)v).Count.ToString(Inv));
                return;
            }

            if (!t.IsValueType && IsLibrary(t)) { Row(label, typeName, "(library object)"); return; }

            if (!Enter(v, label, typeName, depth)) { return; }
            Row(label, typeName, "{...}");
            FieldInfo[] fields = PlainFields(t);
            foreach (FieldInfo f in fields) Field(v, f, label + "." + FieldLabel(fields, f), depth + 1);
            Leave();
        }

        // Depth limit and cycle guard. Compares by reference, never with Equals.
        private bool Enter(object v, string label, string typeName, int depth)
        {
            if (depth > MaxDepth) { Row(label + ".@limit", typeName, "(depth limit)"); return false; }
            if (!v.GetType().IsValueType)
                foreach (object a in ancestors)
                    if (ReferenceEquals(a, v)) { Row(label + ".@limit", typeName, "(cycle)"); return false; }
            ancestors.Add(v);
            return true;
        }

        private void Leave() { ancestors.RemoveAt(ancestors.Count - 1); }

        // Text of primitives, enums, strings and a few library structs, otherwise null.
        private static string Simple(object v, Type t)
        {
            if (v is string) return (string)v;
            if (t.IsEnum) return Enum.Format(t, v, "G");
            if (v is float) return ((float)v).ToString("R", Inv);
            if (v is double) return ((double)v).ToString("R", Inv);
            if (v is decimal) return ((decimal)v).ToString(Inv);
            if (v is DateTime) return ((DateTime)v).ToString("o", Inv);
            if (v is TimeSpan) return ((TimeSpan)v).ToString("c", Inv);
            if (v is IntPtr) return ((IntPtr)v).ToInt64().ToString(Inv);
            if (v is UIntPtr) return ((UIntPtr)v).ToUInt64().ToString(Inv);
            if (t.IsPrimitive) return Convert.ToString(v, Inv);
            return null;
        }

        private static string Describe(UObject o)
        {
            if (ReferenceEquals(o, null)) return "(null)";
            string id = " [" + o.GetType().FullName + " #" + o.GetInstanceID().ToString(Inv) + "]";
            if (o == null) return "(none or destroyed)" + id;
            var go = o as GameObject;
            if (go != null) return PathOf(go.transform) + id;
            var c = o as Component;
            if (c != null) return PathOf(c.transform) + id;
            return o.name + id;
        }

        private static string Describe(Delegate d)
        {
            var sb = new StringBuilder();
            foreach (Delegate one in d.GetInvocationList())
            {
                if (sb.Length > 0) sb.Append("; ");
                MethodInfo m = one.Method;
                sb.Append(m.DeclaringType == null ? "?" : m.DeclaringType.FullName).Append('.').Append(m.Name);
                var target = one.Target as UObject;
                if (!ReferenceEquals(target, null)) sb.Append(" on ").Append(Describe(target));
            }
            return sb.ToString();
        }

        // Reads UnityEvent's private lists. Nothing here invokes the event.
        private void UnityEventRows(UnityEventBase e, string typeName, string label)
        {
            var persistent = Read(Read(e, "m_PersistentCalls"), "m_Calls") as IList;
            var runtime = Read(Read(e, "m_Calls"), "m_RuntimeCalls") as IList;
            int p = persistent == null ? 0 : persistent.Count;
            int r = runtime == null ? 0 : runtime.Count;
            Row(label, typeName, "persistent=" + p.ToString(Inv) + " runtime=" + r.ToString(Inv));

            for (int i = 0; i < p && i < MaxItems; i++)
            {
                object call = persistent[i];
                object args = Read(call, "m_Arguments");
                Row(label + ".persistent[" + i.ToString(Inv) + "]", "listener",
                    Describe(Read(call, "m_Target") as UObject) + " -> " + Text(Read(call, "m_MethodName"))
                    + " (mode " + Text(Read(call, "m_Mode")) + ", " + Text(Read(call, "m_CallState"))
                    + ", int " + Text(Read(args, "m_IntArgument")) + ", float " + Text(Read(args, "m_FloatArgument"))
                    + ", bool " + Text(Read(args, "m_BoolArgument")) + ", string \"" + Text(Read(args, "m_StringArgument")) + "\")");
            }
            for (int i = 0; i < r && i < MaxItems; i++)
            {
                var d = Read(runtime[i], "Delegate") as Delegate;
                Row(label + ".runtime[" + i.ToString(Inv) + "]", "listener", d == null ? "(unknown)" : Describe(d));
            }
        }

        private static string Text(object v)
        {
            return ReferenceEquals(v, null) ? "" : Simple(v, v.GetType()) ?? "";
        }

        private static object Read(object owner, string name)
        {
            if (ReferenceEquals(owner, null)) return null;
            for (Type t = owner.GetType(); t != null; t = t.BaseType)
            {
                FieldInfo f = t.GetField(name, Declared);
                if (f != null) return f.GetValue(owner);
            }
            return null;
        }

        // Everything below Unity's core classes, so UI components such as Button keep their own fields.
        private FieldInfo[] ComponentFields(Type type)
        {
            FieldInfo[] result;
            if (componentFields.TryGetValue(type, out result)) return result;
            var found = new List<FieldInfo>();
            Assembly core = typeof(MonoBehaviour).Assembly;
            for (Type t = type; t != null && t.Assembly != core; t = t.BaseType) found.AddRange(t.GetFields(Declared));
            return componentFields[type] = found.ToArray();
        }

        private FieldInfo[] PlainFields(Type type)
        {
            FieldInfo[] result;
            if (plainFields.TryGetValue(type, out result)) return result;
            var found = new List<FieldInfo>();
            if (type.IsValueType) found.AddRange(type.GetFields(Declared));
            else for (Type t = type; t != null && !IsLibrary(t); t = t.BaseType) found.AddRange(t.GetFields(Declared));
            return plainFields[type] = found.ToArray();
        }

        // Adds the declaring class when a base class has a private field of the same name.
        private static string FieldLabel(FieldInfo[] fields, FieldInfo f)
        {
            foreach (FieldInfo other in fields)
            {
                if (ReferenceEquals(other, f)) return f.Name;
                if (other.Name == f.Name) return f.DeclaringType.Name + "::" + f.Name;
            }
            return f.Name;
        }

        private static bool IsLibrary(Type t)
        {
            string a = t.Assembly.GetName().Name;
            if (a == "UnityEngine.UI") return false; // follow EventTrigger entries and similar wiring
            return a == "mscorlib" || a == "netstandard" || a == "System" || a.StartsWith("System.", StringComparison.Ordinal)
                || a.StartsWith("UnityEngine", StringComparison.Ordinal) || a.StartsWith("Unity.", StringComparison.Ordinal)
                || a.StartsWith("Mono.", StringComparison.Ordinal) || a.StartsWith("Microsoft.", StringComparison.Ordinal);
        }

        private static string PathOf(Transform t)
        {
            string path = t.name;
            string scene = t.gameObject.scene.name;
            for (Transform p = t.parent; p != null; p = p.parent) path = p.name + "/" + path;
            return scene + "/" + path;
        }

        private static string TypeName(Type t)
        {
            if (t.IsArray) return TypeName(t.GetElementType()) + "[" + new string(',', t.GetArrayRank() - 1) + "]";
            if (!t.IsGenericType) return t.FullName ?? t.Name;
            var sb = new StringBuilder((t.GetGenericTypeDefinition().FullName ?? t.Name)).Append('<');
            Type[] args = t.GetGenericArguments();
            for (int i = 0; i < args.Length; i++) sb.Append(i == 0 ? "" : ",").Append(TypeName(args[i]));
            return sb.Append('>').ToString();
        }

        private void Row(string field, string type, string value)
        {
            if (++rows > MaxRowsPerField)
            {
                if (rows == MaxRowsPerField + 1) writer.WriteLine(prefix + Clean(field) + "\t\t(row limit reached)");
                return;
            }
            writer.WriteLine(prefix + Clean(field) + "\t" + Clean(type) + "\t" + Clean(value));
        }

        private static string Clean(string s)
        {
            if (s == null) return "(null)";
            var sb = new StringBuilder(Math.Min(s.Length, MaxText) + 24);
            for (int i = 0; i < s.Length && i < MaxText; i++)
            {
                char c = s[i];
                sb.Append(char.IsControl(c) || c == '\u2028' || c == '\u2029' ? ' ' : c);
            }
            if (s.Length > MaxText) sb.Append("... (length ").Append(s.Length.ToString(Inv)).Append(')');
            return sb.ToString();
        }
    }
}
