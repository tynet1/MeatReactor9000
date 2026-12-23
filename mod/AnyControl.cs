// The general part of ControlSwitch: finds every key switch, lever, push button and tablet button, and gives each an id.
//
//   "LIST controls"        all switches, levers and push buttons, with their states
//   "LIST tablet"          the buttons on the tablet page that is open now
//   "KEY/<id> on|off"      a key switch, by its Accion value
//   "LEVER/<id> on|off"    a power lever, by its Sector value
//   "BUTTON/<id> press"    a push button, by its object name
//   "TABLET/<id> press"    a button on the open tablet page
//
// If several controls share a name, their ids end in "@<object path>". Take ids from a list, don't make them up.
// A press can't be checked in general, so its outcome is "clicked": read the plant to see what it did.
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using UnityEngine;

namespace ControlSwitch
{
    public partial class Runner
    {
        private const float PressWatchSeconds = 1.5f;

        // Refused by the general ids. The value says why.
        private static readonly Dictionary<string, string> Refused = new Dictionary<string, string>
        {
            { "SYNC_BREAKER_CERRAR", "use BREAKER_<n> close, which waits for a safe moment" },
            { "SYNC_BREAKER_ABRIR", "use BREAKER_<n> open" },
            { "SYNC_RAIZE_RPM", "use RPM_<n> raise, which has a speed limit" },
            { "SYNC_LOWER_RPM", "use RPM_<n> lower" },
            { "PROGRESOS_GUARDADOS", "loading saves is left to the player" },
            { "PROGRESOS_GUARDADOS_MODO_SAVE", "saving is left to the player, so that no save is overwritten" },
            { "MODO_COOPERATIVO", "multiplayer is left to the player" },
        };
        // Refused wherever one of these is part of the object path or of a parent's class name.
        private static readonly string[] RefusedPlaces = { "AccesoTesting", "Autocontrol", "TabletAppProgreso" };

        // Classes whose member names are written to members.txt, to find out how the remaining kinds of control work.
        private static readonly string[] MembersToLog =
        {
            "Selector", "Regulador", "PalancaMecanica", "AccionarValvula", "TecladoNumerico", "TecladoNumericoNumeros",
            "AgarrarObjeto", "DepositoObjetoAgarrable", "TriggerPosFusible", "TriggerPosRepuestoEnResistor", "CargarFluido",
            "CajaPanelInterruptores", "PuertasConAnimacion", "CompuertaCombustible", "Elevador", "controlTrenElectrico", "controlCrane",
            "NOT_Lonely.NL_RemoteButton", "Resistor", "CAsistente", "CargadorAO", "Automatizaciones", "JugadorLocal",
            "Tablet", "TabletPanelAplicacion", "TabletHomeTarjeta", "Status", "PulsadorBoton", "InterruptorTecla", "InterruptorPalanca",
        };

        private class Found
        {
            public string Id, Name, Refusal, Label;
            public MonoBehaviour Control;
            public FieldInfo State;
        }

        private static bool IsGeneral(string control)
        {
            return control.StartsWith("KEY/", StringComparison.Ordinal) || control.StartsWith("LEVER/", StringComparison.Ordinal)
                || control.StartsWith("BUTTON/", StringComparison.Ordinal) || control.StartsWith("TABLET/", StringComparison.Ordinal);
        }

        // Finds the control and fills in the attempt. Returns the reason if it refuses.
        private static string FindGeneral(Attempt a, out string typeName)
        {
            string kind = a.Control.Substring(0, a.Control.IndexOf('/'));
            a.IsPress = kind == "BUTTON" || kind == "TABLET";
            typeName = kind == "KEY" ? "InterruptorTecla" : kind == "LEVER" ? "InterruptorPalanca" : kind == "BUTTON" ? "PulsadorBoton" : UiButton;
            if (a.IsPress ? a.Wanted != "press" : a.Wanted != "on" && a.Wanted != "off") return "the state must be " + (a.IsPress ? "press" : "on or off");

            Found found = null;
            foreach (Found f in kind == "TABLET" ? TabletButtons() : Controls(kind))
            {
                if (f.Id != a.Control) continue;
                if (found != null) return "more than one control has this id";
                found = f;
            }
            if (found == null) return "no control has this id" + (kind == "TABLET" ? " on the open tablet page" : "");
            if (found.Refusal != null) return found.Refusal;
            if (!found.Control.isActiveAndEnabled) return "the control is not active";
            if (kind == "TABLET" && !true.Equals(Get(found.Control, "m_Interactable"))) return "the button is not clickable";
            if (!a.IsPress && found.State == null) return "cannot read the state";
            a.Button = a.Holder = found.Control;
            a.State = found.State;
            return null;
        }

        private static string GeneralState(MonoBehaviour c, FieldInfo state)
        {
            if (c == null) return "gone"; // a tablet page that was replaced
            object v = state == null ? null : state.GetValue(c);
            if (v is bool) return (bool)v ? "on" : "off";
            if (v == null) return "unknown";
            return v.GetType().IsEnum ? EnumName(v) : v is int || v is float ? Convert.ToString(v, System.Globalization.CultureInfo.InvariantCulture) : "unknown";
        }

        private static List<Found> Controls(string kind)
        {
            string typeName = kind == "KEY" ? "InterruptorTecla" : kind == "LEVER" ? "InterruptorPalanca" : "PulsadorBoton";
            var all = new List<Found>();
            foreach (MonoBehaviour c in Live(typeName))
            {
                string name = kind == "KEY" ? EnumName(Get(c, "Accion")) : kind == "LEVER" ? EnumName(Get(c, "Sector")) : c.gameObject.name;
                var f = new Found { Control = c, Name = ControlNames.Token(name) };
                f.State = kind == "KEY" ? BoolField(c, "_estadoTecla") : kind == "LEVER" ? BoolField(c, "_estado") : FindField(c.GetType(), "Estado");
                f.Refusal = RefusalFor(f);
                all.Add(f);
            }
            SetIds(all, kind);
            return all;
        }

        // Only buttons that are showing now, below a component whose class name starts with "Tablet".
        private static List<Found> TabletButtons()
        {
            var all = new List<Found>();
            string pageRefusal = OpenPageRefusal();
            foreach (MonoBehaviour c in Live(UiButton))
            {
                if (!c.isActiveAndEnabled) continue;
                bool onTablet = false;
                string name = null;
                for (Transform t = c.transform; t != null; t = t.parent)
                    foreach (MonoBehaviour owner in t.GetComponents<MonoBehaviour>())
                    {
                        if (owner == null) continue;
                        string type = owner.GetType().Name;
                        if (type.StartsWith("Tablet", StringComparison.Ordinal)) onTablet = true;
                        if (type == "TabletHomeTarjeta" && t == c.transform) name = EnumName(Get(owner, "Destino"));
                        if (name == null) name = FieldHolding(owner, c);
                    }
                if (!onTablet) continue;
                var f = new Found { Control = c, Label = Label(c.transform) };
                f.Name = ControlNames.Token(name ?? (f.Label.Length > 0 ? f.Label : c.gameObject.name));
                f.Refusal = RefusalFor(f) ?? pageRefusal;
                all.Add(f);
            }
            SetIds(all, "TABLET");
            return all;
        }

        // The buttons of an open page are not below their app's component, so the open page itself is checked too.
        private static string OpenPageRefusal()
        {
            string page = null;
            foreach (MonoBehaviour c in Live("Tablet")) page = Convert.ToString(Get(c, "<SeccionActiva>k__BackingField"));
            if (string.IsNullOrEmpty(page)) return "cannot tell which tablet page is open";
            string why;
            return Refused.TryGetValue(page, out why) ? why : null;
        }

        // "Class.field" if a field of the owner is this very button.
        private static string FieldHolding(MonoBehaviour owner, MonoBehaviour button)
        {
            if (owner.GetType().Namespace != null) return null; // the game's own classes have none
            for (Type t = owner.GetType(); t != null && t != typeof(MonoBehaviour); t = t.BaseType)
                foreach (FieldInfo f in t.GetFields(Declared))
                    if (!f.IsStatic && f.FieldType.FullName == UiButton && ReferenceEquals(f.GetValue(owner), button)) return owner.GetType().Name + "." + f.Name;
            return null;
        }

        private static string Label(Transform t)
        {
            var sb = new StringBuilder();
            foreach (MonoBehaviour c in t.GetComponentsInChildren<MonoBehaviour>(false))
            {
                if (c == null) continue;
                string text = Get(c, "m_text") as string ?? Get(c, "m_Text") as string;
                if (string.IsNullOrEmpty(text)) continue;
                if (sb.Length > 0) sb.Append(' ');
                sb.Append(text);
                if (sb.Length > 200) break;
            }
            return ControlNames.Tidy(sb.ToString());
        }

        private static string RefusalFor(Found f)
        {
            string why;
            if (Refused.TryGetValue(f.Name, out why)) return why;
            for (Transform t = f.Control.transform; t != null; t = t.parent)
            {
                foreach (string place in RefusedPlaces)
                {
                    if (t.name.IndexOf(place, StringComparison.OrdinalIgnoreCase) >= 0) return "this place is off limits";
                    foreach (MonoBehaviour c in t.GetComponents<MonoBehaviour>())
                        if (c != null && c.GetType().Name.IndexOf(place, StringComparison.OrdinalIgnoreCase) >= 0) return "this place is off limits";
                }
            }
            return null;
        }

        // The plain name where it is the only one, otherwise with the object path.
        private static void SetIds(List<Found> all, string kind)
        {
            var count = new Dictionary<string, int>();
            foreach (Found f in all)
            {
                int n;
                count.TryGetValue(f.Name, out n);
                count[f.Name] = n + 1;
            }
            foreach (Found f in all) f.Id = kind + "/" + f.Name + (count[f.Name] == 1 ? "" : "@" + ControlNames.Token(ExactPath(f.Control.transform)));
        }

        // Siblings with the same name get their number, counted in the order of the hierarchy.
        private static string ExactPath(Transform t)
        {
            var sb = new StringBuilder();
            for (; t != null; t = t.parent)
            {
                string part = t.name;
                if (t.parent != null)
                {
                    int same = 0, mine = 0;
                    for (int i = 0; i < t.parent.childCount; i++)
                    {
                        Transform s = t.parent.GetChild(i);
                        if (s.name != t.name) continue;
                        if (s == t) mine = same;
                        same++;
                    }
                    if (same > 1) part += "[" + mine + "]";
                }
                sb.Insert(0, sb.Length == 0 ? part : part + "/");
            }
            return sb.ToString();
        }

        // Null if there is no such list.
        private static string ListJson(string what)
        {
            var all = new List<Found>();
            if (what == "tablet") all = TabletButtons();
            else if (what == "controls") foreach (string kind in new[] { "KEY", "LEVER", "BUTTON" }) all.AddRange(Controls(kind));
            else return null;
            all.Sort((x, y) => string.CompareOrdinal(x.Id, y.Id));
            var sb = new StringBuilder("{\"list\":").Append(Json(what)).Append(",\"outcome\":\"success\",\"controls\":[");
            for (int i = 0; i < all.Count; i++)
            {
                Found f = all[i];
                sb.Append(i == 0 ? "\n" : ",\n").Append("{\"id\":").Append(Json(f.Id));
                if (what == "tablet") sb.Append(",\"label\":").Append(Json(f.Label)).Append(",\"clickable\":").Append(true.Equals(Get(f.Control, "m_Interactable")) ? "true" : "false");
                else sb.Append(",\"state\":").Append(Json(GeneralState(f.Control, f.State))).Append(",\"active\":").Append(f.Control.isActiveAndEnabled ? "true" : "false");
                if (true.Equals(Get(f.Control, "TieneProtector"))) sb.Append(",\"cover\":true");
                if (f.Refusal != null) sb.Append(",\"refused\":").Append(Json(f.Refusal));
                sb.Append('}');
            }
            return sb.Append("\n]}\n").ToString();
        }
    }
}
