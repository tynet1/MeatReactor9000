// The general part of ControlSwitch: finds every key switch, lever, push button and tablet button, and gives each an id.
//
//   "LIST controls"        all switches, levers and push buttons, with their states
//   "LIST tablet"          the buttons on the tablet page that is open now
//   "KEY/<id> on|off"      a key switch, by its Accion value
//   "LEVER/<id> on|off"    a power lever, by its Sector value
//   "BUTTON/<id> press"    a push button, by its object name
//   "TABLET/<id> press"    a button on the open tablet page
//   "TOGGLE/<id> on|off"   a check box on the open tablet page
//   "SELECTOR/<id> <n>"    a rotary selector: turns it one position at a time to position n
//   "HANDLE/<id> on|off"   a hand-operated lever, such as a valve or transformer
//   "KNOB/<id> <n>|up|down" a dial, turned to n or by 1
//   "KEYPAD/<id> <n>"      types a whole number on a keypad and presses its enter key
//   "FUSEBOX/<id> on|off"  the switch on an electrical panel box
//   "LIST text"            what the open tablet page says
//   "LIST backpack"        the buttons of the backpack screen while it is open, pressed with "BACKPACK/<id> press"
//   "LIST type:<class>"    names and signatures of a class, to find out how something works
//   "LIST things"          items, fuse and part slots, battery places, filler caps, doors and crane buttons
//   "ITEM/, FUSESLOT/, PARTSLOT/, PLACE/, DOOR/, HATCH/, CRANE/<id> press"  what a click on one of them does
//                          (HATCH: the doors of panel boxes and the resistor bank; FILL is listed but refused)
//   "GO/<any id> near"     walks to a control or thing: see Walking.cs
//   "LIST player"          what the player holds and carries, and where they stand
//   "PLAYER/tablet on|off", "PLAYER/backpack on|off", "PLAYER/drop press"
//   "PLAYER/stop press"    ends a walk that is under way (over HTTP only)
//   "PLAYER/speed NORMAL|FAST|FASTEST|FASTTIME|CONGELADO"   the game speed; CONGELADO freezes time and may cost points
//   "LIST dialog"          the confirmation window that is open now
//   "DIALOG/text <value>", "DIALOG/accept press", "DIALOG/cancel press", "DIALOG/plus press", "DIALOG/minus press"
//
// Everything is done with the method behind the player's own action. The one exception is a dial: its own step method did
// nothing in the game, so its SetValor is used.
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
        private const float StepSeconds = 0.3f; // between the steps of one request
        private const float KeypadMetres = 3f;
        private const float StepWaitSeconds = 8f;
        private const float KeySeconds = 1.5f; // between keys: the player's hand has to reach each one
        private const string UiToggle = "UnityEngine.UI.Toggle";
        private const string Dialog = "MensajeDeConfirmacion";

        internal static string[] Blocked = new string[0]; // from the settings: parts of ids to refuse
        private static MonoBehaviour modDialog; // the confirmation window that a request opened; only that one may be accepted
        private static string modDialogTitle; // the game could show another question in the same window

        private class Kind
        {
            public string Name, TypeName, Method, State, List;
            public Kind(string name, string typeName, string method, string state, string list = "controls")
            {
                Name = name; TypeName = typeName; Method = method; State = state; List = list;
            }
        }

        private static readonly Kind[] Kinds =
        {
            new Kind("KEY", "InterruptorTecla", "Clic", "_estadoTecla"),
            new Kind("LEVER", "InterruptorPalanca", "Clic", "_estado"),
            new Kind("BUTTON", "PulsadorBoton", "Clic", "<Estado>k__BackingField"),
            new Kind("SELECTOR", "Selector", null, "<Posicion>k__BackingField"),
            new Kind("HANDLE", "PalancaMecanica", "Clic", "<IsOn>k__BackingField"),
            new Kind("KNOB", "Regulador", null, null),
            new Kind("KEYPAD", "TecladoNumerico", null, "_valorIngresado"),
            new Kind("FUSEBOX", "CajaPanelInterruptores", "AlternarInterruptor", "_isInterruptorOn"),
            new Kind("TABLET", UiButton, "Press", null, "tablet"),
            new Kind("TOGGLE", UiToggle, "InternalToggle", "m_IsOn", "tablet"),
            new Kind("BACKPACK", UiButton, "Press", null, "backpack"),
            new Kind("ITEM", "AgarrarObjeto", "OnMouseDown", "Ubicacion", "things"),
            new Kind("FUSESLOT", "TriggerPosFusible", "OnMouseDown", null, "things"),
            new Kind("PARTSLOT", "TriggerPosRepuestoEnResistor", "OnMouseDown", null, "things"),
            new Kind("PLACE", "DepositoObjetoAgarrable", "OnMouseDown", null, "things"),
            new Kind("FILL", "CargarFluido", "OnMouseDown", "<IsCargando>k__BackingField", "things"),
            new Kind("DOOR", "PuertasConAnimacion", "Alternar", "Estado", "things"),
            new Kind("HATCH", "OnClicMouse", "OnMouseDown", null, "things"),
            new Kind("CRANE", "NOT_Lonely.NL_RemoteButton", "OnPressed", null, "things"),
        };

        // One call on one control.
        private class Step
        {
            public MonoBehaviour On;
            public object Part; // of that component, if the method belongs to one
            public MethodInfo Method;
            public object[] Args;
            public float Pause = StepSeconds; // before the next step
            public Func<bool> Wait; // not before this is false, for at most StepWaitSeconds
        }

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
            { "Start_operations", "use START_OPERATIONS request, which checks that none was sent before" },
            { "TabletObjetivosCanvas.BotonDificultad", "the difficulty is left to the player" },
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
            "Tablet", "TabletPanelAplicacion", "TabletHomeTarjeta", "Status", "MensajeDeConfirmacion", "MC_BotonPresionado", "OnClicMouse", "Bidon", "ObjetoInteractuable", "RepuestoResistor", "Fusible", "JugadorLocal+CMochila", "CAmbiente", "Interface", "PlayerMove", "PulsadorBoton", "InterruptorTecla", "InterruptorPalanca",
        };

        private class Found
        {
            public string Id, Name, Refusal, Label;
            public MonoBehaviour Control;
            public FieldInfo State;
        }

        private static Kind KindOf(string control)
        {
            int slash = control.IndexOf('/');
            foreach (Kind k in Kinds) if (slash > 0 && control.Substring(0, slash) == k.Name) return k;
            return null;
        }

        private static bool IsGeneral(string control) { return KindOf(control) != null || StartsWith(control, "DIALOG/") || StartsWith(control, "GO/") || StartsWith(control, "PLAYER/"); }

        private static bool StartsWith(string s, string start) { return s.StartsWith(start, StringComparison.Ordinal); }

        // Finds the control and fills in the attempt and its steps. Returns the reason if it refuses.
        private static string FindGeneral(Attempt a)
        {
            foreach (string part in Blocked)
                if (part.Length > 0 && a.Control.IndexOf(part, StringComparison.OrdinalIgnoreCase) >= 0) return "blocked in the settings file";
            if (StartsWith(a.Control, "DIALOG/")) return FindDialogStep(a);
            if (StartsWith(a.Control, "PLAYER/")) return PlayerSteps(a);
            Found found;
            Kind kind;
            if (StartsWith(a.Control, "GO/"))
            {
                if (a.Wanted != "near") return "the state must be near";
                return Find(a.Control.Substring("GO/".Length), out kind, out found) ?? StartWalk(a, found.Control);
            }
            string problem = Find(a.Control, out kind, out found);
            if (problem != null) return problem;
            return Steps(a, kind, found);
        }

        private static string Find(string id, out Kind kind, out Found found)
        {
            found = null;
            kind = KindOf(id);
            if (kind == null) return "no control has this id";
            foreach (Found f in kind.List == "tablet" ? OnTablet(kind) : kind.List == "backpack" ? InBackpack(kind) : Controls(kind))
            {
                if (f.Id != id) continue;
                if (found != null) return "more than one control has this id";
                found = f;
            }
            if (found == null) return "no control has this id" + (kind.List == "tablet" ? " on the open tablet page" : "");
            if (found.Refusal != null) return found.Refusal;
            return found.Control.isActiveAndEnabled ? null : "the control is not active";
        }

        private static string Steps(Attempt a, Kind kind, Found found)
        {
            MonoBehaviour c = found.Control;
            a.Button = a.Holder = c;
            a.State = found.State;

            switch (kind.Name)
            {
                case "TABLET":
                case "TOGGLE":
                case "BACKPACK":
                    if (!true.Equals(Get(c, "m_Interactable"))) return "the button is not clickable";
                    break;
                case "SELECTOR": return SelectorSteps(a, c);
                case "KEYPAD": return KeypadSteps(a, c);
                case "FUSEBOX": return "not usable yet: its state read off on every box while the plant was running, so \"on\" could cut the power";
                case "KNOB":
                    return KnobSteps(a, c);
                case "PARTSLOT":
                case "FUSESLOT":
                case "ITEM":
                    string danger = ShockDanger(kind, c);
                    if (danger != null) return danger;
                    break;
                case "FILL": return "not usable yet: the filler cap has no click method of its own";
                case "CRANE":
                    a.IsPress = true;
                    if (a.Wanted != "press") return "the state must be press";
                    if (!true.Equals(Get(c, "isInteractable"))) return "the button cannot be pressed now";
                    string trouble = AddStep(a, c, "OnPressed");
                    for (int i = 0; i < 30 && trouble == null; i++) // held for about half a second
                    {
                        trouble = AddStep(a, c, "OnHold");
                        foreach (Step held in a.Steps) held.Pause = 0f;
                    }
                    return trouble ?? AddStep(a, c, "OnRelease");
            }
            a.IsPress = kind.Name == "BUTTON" || kind.Name == "TABLET" || kind.Name == "BACKPACK" || kind.List == "things";
            if (a.IsPress ? a.Wanted != "press" : a.Wanted != "on" && a.Wanted != "off") return "the state must be " + (a.IsPress ? "press" : "on or off");
            if (!a.IsPress && (a.State == null || a.State.FieldType != typeof(bool))) return "cannot read the state";
            if (kind.Name == "HATCH")
            {
                string far = OutOfReach(c);
                if (far != null) return far;
                if (Get(c, "_lastClic") is int && (int)Get(c, "_lastClic") != 0) return SecondClick(a, c);
            }
            return AddStep(a, c, kind.Method);
        }

        // These doors ignore a second OnMouseDown that comes without a real mouse click, so a door could be opened but not
        // closed. This fires the same event that a click fires. The caller has checked the distance, as a click would.
        private static string SecondClick(Attempt a, MonoBehaviour c)
        {
            object clicked = Get(c, "OnClic");
            return clicked == null ? "this door has no click event" : AddPartStep(a, c, clicked, "Invoke");
        }

        private static string OutOfReach(MonoBehaviour c)
        {
            MonoBehaviour player = Player();
            object reach = Get(c, "Distancia");
            if (player == null || !(reach is float)) return "cannot tell whether the player can reach it";
            float away = Vector3.Distance(player.transform.position, c.transform.position);
            return away <= (float)reach ? null : "the player is " + Num(away) + " m away, and it can be reached from " + Num((float)reach) + " m";
        }

        // Touching a part of a live resistor bank kills the player, and fuses are likely to be the same.
        private static string ShockDanger(Kind kind, MonoBehaviour c)
        {
            if (kind.Name == "FUSESLOT") return "not usable yet: whether its circuit is live cannot be read, and a shock would kill the player";
            MonoBehaviour bank = null;
            if (kind.Name == "PARTSLOT") bank = Get(c, "Resistor") as MonoBehaviour;
            else
            {
                if (EnumName(Get(c, "Ubicacion")) != "RACK") return null; // not fitted anywhere
                string type = EnumName(Get(c, "Tipo"));
                if (type == "FUSIBLE") return "this fuse is fitted, and whether its circuit is live cannot be read";
                if (type != "REPUESTO_RESISTOR") return null;
                for (Transform t = c.transform; t != null && bank == null; t = t.parent)
                    foreach (MonoBehaviour owner in t.GetComponents<MonoBehaviour>())
                        if (owner != null && owner.GetType().FullName == "Resistor") bank = owner;
            }
            return bank != null && false.Equals(Get(bank, "_isConectado")) ? null : "the resistor bank is connected, or that cannot be read: a shock would kill the player";
        }

        private static string KnobSteps(Attempt a, MonoBehaviour c)
        {
            a.IsPress = true;
            var inv = System.Globalization.CultureInfo.InvariantCulture;
            float now, target;
            if (!float.TryParse(KnobValue(c), System.Globalization.NumberStyles.Float, inv, out now)) return "cannot read the dial";
            if (a.Wanted == "up" || a.Wanted == "down") target = now + (a.Wanted == "up" ? 1 : -1);
            else if (!float.TryParse(a.Wanted, System.Globalization.NumberStyles.Float, inv, out target) || float.IsNaN(target)) return "the state must be a number, up or down";
            object least = Get(c, "ValorMinimo"), most = Get(c, "ValorMaximo");
            if (!(least is float) || !(most is float)) return "cannot read the dial's range";
            if (target < (float)least || target > (float)most) return "the dial goes from " + Num((float)least) + " to " + Num((float)most);
            return AddStep(a, c, "SetValor", target, 1f, true); // AumentarPosicion did nothing in the game
        }

        private static MonoBehaviour Player()
        {
            List<MonoBehaviour> all = Live("JugadorLocal");
            all.RemoveAll(c => !c.isActiveAndEnabled);
            return all.Count == 1 ? all[0] : null;
        }

        private static string PlayerSteps(Attempt a)
        {
            MonoBehaviour player = Player();
            if (player == null) return "cannot find the player";
            a.Holder = a.Button = player;
            a.IsPress = true;
            if (a.Control == "PLAYER/tablet")
            {
                List<MonoBehaviour> tablets = Live("Tablet");
                if (tablets.Count != 1) return "found " + tablets.Count + " tablets, expected 1";
                if (a.Wanted != "on" && a.Wanted != "off") return "the state must be on or off";
                // Closing it sets the player free to move, which must not happen while something else holds them.
                if (tablets[0].isActiveAndEnabled == (a.Wanted == "on")) return "the tablet is already " + a.Wanted;
                if (a.Wanted == "off")
                {
                    // The back button of the home page: closing it any other way leaves the player locked.
                    Kind buttons;
                    Found back;
                    string problem = Find("TABLET/TabletHomeCanvas.Volver", out buttons, out back);
                    if (problem != null) return "the tablet's back button: " + problem;
                    if (Convert.ToString(Get(tablets[0], "<SeccionActiva>k__BackingField")) != "HOME")
                    {
                        problem = AddStep(a, back.Control, "Press");
                        if (problem != null) return problem;
                    }
                    return AddStep(a, back.Control, "Press");
                }
                object home = EnumValue(tablets[0], "Activar", 0, "HOME");
                return home == null ? "cannot find the tablet's home page" : AddStep(a, tablets[0], "Activar", home, player, false);
            }
            if (a.Control == "PLAYER/backpack")
            {
                object bag = Get(player, "Mochila");
                if (bag == null) return "cannot find the backpack";
                if (a.Wanted != "on" && a.Wanted != "off") return "the state must be on or off";
                var view = Get(bag, "_vistaCanvas") as MonoBehaviour;
                bool open = view != null && view.isActiveAndEnabled;
                if (open == (a.Wanted == "on")) return "the backpack is already " + a.Wanted;
                if (a.Wanted == "off")
                {
                    var close = Get(view, "Cerrar") as MonoBehaviour;
                    return close == null ? "the backpack has no close button" : AddStep(a, close, "Press");
                }
                // The same question the game asks when the player presses the key.
                List<MonoBehaviour> screens = Live("Interface");
                MethodInfo may = screens.Count == 1 ? screens[0].GetType().GetMethod("IsPuedeMostrarMochila", Declared, null, Type.EmptyTypes, null) : null;
                if (may == null || may.ReturnType != typeof(bool)) return "cannot tell whether the backpack may be opened now";
                if (!(bool)may.Invoke(screens[0], null)) return "the game does not allow opening the backpack now";
                return AddPartStep(a, player, bag, "Mostrar");
            }
            if (a.Control == "PLAYER/speed")
            {
                List<MonoBehaviour> engines = Live("CAmbiente");
                if (engines.Count != 1) return "found " + engines.Count + " engines, expected 1";
                object speed = EnumValue(engines[0], "SetVelocidad", 0, a.Wanted);
                return speed == null ? "the state must be NORMAL, FAST, FASTEST, FASTTIME or CONGELADO" : AddStep(a, engines[0], "SetVelocidad", speed);
            }
            if (a.Control == "PLAYER/drop") return a.Wanted == "press" ? AddStep(a, player, "SoltarObjetoEnSuelo", false) : "the state must be press"; // false: keep the game's checks
            return "use PLAYER/tablet, PLAYER/backpack, PLAYER/speed or PLAYER/drop";
        }

        // The named value of an enum parameter, or null.
        private static object EnumValue(MonoBehaviour on, string method, int parameter, string name)
        {
            for (Type t = on.GetType(); t != null; t = t.BaseType)
                foreach (MethodInfo m in t.GetMethods(Declared))
                {
                    if (m.Name != method || m.GetParameters().Length <= parameter) continue;
                    Type type = m.GetParameters()[parameter].ParameterType;
                    if (type.IsEnum && Array.IndexOf(Enum.GetNames(type), name) >= 0) return Enum.Parse(type, name);
                }
            return null;
        }

        private static string Place(Transform t)
        {
            Vector3 p = t.position;
            return p.x.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture) + "," + p.y.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture)
                + "," + p.z.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);
        }

        private static string Held()
        {
            MonoBehaviour player = Player();
            object item = player == null ? null : Get(player, "<ObjetoEnLaMano>k__BackingField");
            var o = item as UnityEngine.Object;
            return o == null ? "nothing" : o.name;
        }

        private static string PlayerJson()
        {
            MonoBehaviour player = Player();
            if (player == null) return "{\"list\":\"player\",\"outcome\":\"failed\",\"detail\":\"cannot find the player\"}\n";
            object bag = Get(player, "Mochila");
            var items = bag == null ? null : Get(bag, "_elementos") as System.Collections.IList; // a plain List
            var names = new List<string>();
            if (items != null)
                foreach (object item in items)
                {
                    var o = item as UnityEngine.Object;
                    names.Add(Json(o != null ? o.name : item == null ? "?" : item.GetType().Name));
                }
            return "{\"list\":\"player\",\"outcome\":\"success\",\"place\":" + Json(Place(player.transform)) + ",\"holding\":" + Json(Held())
                + ",\"walking\":" + WalkJson(player) + ",\"backpack\":" + (items == null ? "null" : "[" + string.Join(",", names.ToArray()) + "]") + "}\n";
        }

        private static string SelectorSteps(Attempt a, MonoBehaviour c)
        {
            int target, now;
            if (!int.TryParse(a.Wanted, out target) || target < 0) return "the state must be a position number";
            if (a.State == null || !int.TryParse(GeneralState(c, a.State), out now)) return "cannot read the position";
            if (Math.Abs(target - now) > 12) return "the position is too far away";
            a.Wanted = target.ToString();
            for (int i = 0; i < Math.Abs(target - now); i++)
            {
                string problem = AddStep(a, c, target > now ? "AumentarPosicion" : "DisminuirPosicion");
                if (problem != null) return problem;
            }
            return null;
        }

        private static string KeypadSteps(Attempt a, MonoBehaviour c)
        {
            a.IsPress = true;
            if (true.Equals(Get(c, "UnDecimal"))) return "this keypad has a decimal digit, so 93 could be taken as 9.3: use the webserver";
            if (a.Wanted.Length > 5) return "the number is too long";
            foreach (char d in a.Wanted) if (d < '0' || d > '9') return "the state must be a whole number";
            float most = Get(c, "MaximoValor") is float ? (float)Get(c, "MaximoValor") : Get(c, "MaximoValor") is int ? (int)Get(c, "MaximoValor") : float.NaN;
            if (float.Parse(a.Wanted) > most) return "the most this keypad takes is " + Num(most);

            var keys = new Dictionary<string, MonoBehaviour>();
            foreach (MonoBehaviour key in Live("TecladoNumericoNumeros"))
            {
                object pad = Get(key, "control");
                if (!ReferenceEquals(pad, c) && !ReferenceEquals(pad, c.gameObject)) continue;
                if (keys.ContainsKey(key.gameObject.name)) return "the keypad has two keys named " + key.gameObject.name;
                keys[key.gameObject.name] = key;
            }
            MonoBehaviour player = Player();
            if (player == null) return "cannot find the player";
            float away = Vector3.Distance(player.transform.position, c.transform.position);
            if (away > KeypadMetres) return "the player is " + Num(away) + " m away: GO/" + a.Control + " near first";
            // Some pads only answer from the game's own spot in front of them, where a click makes the player stand.
            string start = AddStep(a, c, "UbicarJugador");
            if (start == null) start = AddStep(a, c, "IniciarInteraccion", true); // what a click on the pad does
            if (start != null) return start;
            a.Steps.ToArray()[1].Wait = () => true.Equals(Get(c, "_posicionando"));
            var names = new List<string>(); // not NumCancel first: it ends the entry
            foreach (char d in a.Wanted) names.Add("Num0" + d);
            names.Add("NumEnter");
            foreach (string name in names)
            {
                MonoBehaviour key;
                if (!keys.TryGetValue(name, out key) || !key.isActiveAndEnabled) return "the keypad has no key " + name;
                string problem = AddStep(a, c, "PulsarTecla", name);
                if (problem != null) return problem;
            }
            foreach (Step step in a.Steps) step.Pause = KeySeconds;
            return AddStep(a, c, "IniciarInteraccion", false);
        }

        private static string AddStep(Attempt a, MonoBehaviour on, string method, params object[] args) { return AddPartStep(a, on, null, method, args); }

        private static string AddPartStep(Attempt a, MonoBehaviour on, object part, string method, params object[] args)
        {
            MethodInfo found = null;
            for (Type t = (part ?? on).GetType(); t != null && found == null; t = t.BaseType)
                foreach (MethodInfo m in t.GetMethods(Declared))
                {
                    ParameterInfo[] p = m.GetParameters();
                    if (m.Name != method || m.IsStatic || m.IsGenericMethod || p.Length != args.Length) continue;
                    bool fits = true;
                    for (int i = 0; i < p.Length; i++) if (!p[i].ParameterType.IsInstanceOfType(args[i])) fits = false;
                    if (fits) found = m;
                }
            if (found == null) return "this control has no usable " + method + " method";
            a.Steps.Enqueue(new Step { On = on, Part = part, Method = found, Args = args.Length == 0 ? null : args });
            return null;
        }

        private static MonoBehaviour OpenDialog()
        {
            foreach (MonoBehaviour c in Live(Dialog)) if (c.isActiveAndEnabled) return c;
            return null;
        }

        private static string DialogTitle(MonoBehaviour d)
        {
            var title = d == null ? null : Get(d, "Titulo") as Component;
            return title == null ? "" : Get(title, "m_text") as string ?? "";
        }

        private static bool IsModDialog(MonoBehaviour d) { return d != null && d == modDialog && DialogTitle(d) == modDialogTitle; }

        private static string FindDialogStep(Attempt a)
        {
            MonoBehaviour d = OpenDialog();
            if (d == null) return "no confirmation window is open";
            a.IsPress = true;
            a.Holder = a.Button = d;
            string what = a.Control.Substring("DIALOG/".Length);
            if (what != "cancel")
            {
                if (!IsModDialog(d)) return "this window was not opened by a request, so only the player may answer it";
                string page = OpenPageRefusal();
                if (page != null) return page;
            }
            if (what == "text")
            {
                var input = Get(d, "Input") as MonoBehaviour;
                if (input == null || !input.isActiveAndEnabled) return "this window has no text field";
                return AddStep(a, input, "set_text", a.Wanted);
            }
            string field = what == "accept" ? "BtnAceptar" : what == "cancel" ? "BtnCancelar" : what == "plus" ? "BtnSumar" : what == "minus" ? "BtnRestar" : null;
            if (field == null) return "use DIALOG/text, accept, cancel, plus or minus";
            if (a.Wanted != "press") return "the state must be press";
            var button = Get(d, field) as MonoBehaviour;
            if (button == null || !button.isActiveAndEnabled) return "this window has no such button";
            return AddStep(a, button, "Press");
        }

        private static string DialogJson()
        {
            MonoBehaviour d = OpenDialog();
            var sb = new StringBuilder("{\"list\":\"dialog\",\"outcome\":\"success\",\"open\":").Append(d == null ? "false" : "true");
            if (d != null)
            {
                foreach (string field in new[] { "Titulo", "Descripcion", "Input", "Cantidad", "BtnAceptar", "BtnCancelar", "BtnSumar", "BtnRestar" })
                {
                    var c = Get(d, field) as Component;
                    if (c == null || !c.gameObject.activeInHierarchy) continue;
                    sb.Append(',').Append(Json(field)).Append(':').Append(Json(Get(c, "m_Text") as string ?? ControlNames.Tidy(ControlNames.NoTags(RawLabel(c.transform)))));
                }
                sb.Append(",\"opened_by_request\":").Append(IsModDialog(d) ? "true" : "false");
            }
            return sb.Append("}\n").ToString();
        }

        private static string GeneralState(MonoBehaviour c, FieldInfo state)
        {
            if (c == null) return "gone"; // a tablet page that was replaced
            if (c.GetType().FullName == "Regulador") return KnobValue(c);
            object v = state == null ? null : state.GetValue(c);
            if (v is bool) return (bool)v ? "on" : "off";
            if (v == null) return "unknown";
            if (v is string) return (string)v;
            return v.GetType().IsEnum ? EnumName(v) : v is int || v is float ? Convert.ToString(v, System.Globalization.CultureInfo.InvariantCulture) : "unknown";
        }

        // A dial keeps its value in no field, so this asks its own GetValor.
        private static string KnobValue(MonoBehaviour c)
        {
            MethodInfo m = c.GetType().GetMethod("GetValor", Declared, null, Type.EmptyTypes, null);
            if (m == null || m.ReturnType != typeof(float) || !c.isActiveAndEnabled) return "unknown";
            try { return ((float)m.Invoke(c, null)).ToString("0.###", System.Globalization.CultureInfo.InvariantCulture); }
            catch (TargetInvocationException) { return "unknown"; }
        }

        private static List<Found> Controls(Kind kind)
        {
            var all = new List<Found>();
            foreach (MonoBehaviour c in Live(kind.TypeName))
            {
                if (kind.Name == "HATCH" && !OpensDoor(c)) continue;
                string name = kind.Name == "KEY" ? EnumName(Get(c, "Accion")) : kind.Name == "LEVER" ? EnumName(Get(c, "Sector")) : c.gameObject.name;
                if (kind.Name == "SELECTOR" || kind.Name == "HANDLE") name += Linked(Get(c, "Valvula"));
                var f = new Found { Control = c, Name = ControlNames.Token(name) };
                f.State = kind.State == null ? null : FindField(c.GetType(), kind.State);
                f.Refusal = RefusalFor(f);
                all.Add(f);
            }
            SetIds(all, kind.Name);
            return all;
        }

        // The same component also works breakers, valves and more, so only those that do nothing but move a box door count.
        private static bool OpensDoor(MonoBehaviour c)
        {
            var e = Get(c, "OnClic") as UnityEngine.Events.UnityEventBase;
            if (e == null || e.GetPersistentEventCount() == 0) return false;
            for (int i = 0; i < e.GetPersistentEventCount(); i++)
            {
                string method = e.GetPersistentMethodName(i);
                if (method != "AlternarPuerta" && method != "AlternarPuerta01" && method != "AlternarPuerta02") return false;
            }
            return true;
        }

        // ":<name>" of the valve that a control works, if any.
        private static string Linked(object valve)
        {
            var o = valve as UnityEngine.Object;
            string name = o != null ? o.name : valve as string ?? EnumName(valve);
            return string.IsNullOrEmpty(name) ? "" : ":" + name;
        }

        // Only what is showing now, below a component whose class name starts with "Tablet".
        private static List<Found> OnTablet(Kind kind)
        {
            var all = new List<Found>();
            string pageRefusal = OpenPageRefusal();
            foreach (MonoBehaviour c in Live(kind.TypeName))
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
                        if (name == null) name = FieldHolding(owner, c, kind.TypeName);
                    }
                if (!onTablet) continue;
                string raw = RawLabel(c.transform);
                string title = ControlNames.Title(raw);
                var f = new Found { Control = c, Label = ControlNames.Tidy(ControlNames.NoTags(raw)) };
                f.Name = ControlNames.Token(name ?? (title.Length > 0 ? title : c.gameObject.name));
                f.State = kind.State == null ? null : FindField(c.GetType(), kind.State);
                f.Refusal = RefusalFor(f) ?? pageRefusal;
                all.Add(f);
            }
            SetIds(all, kind.Name);
            return all;
        }

        // The buttons of the backpack screen, while it is open.
        private static List<Found> InBackpack(Kind kind)
        {
            var all = new List<Found>();
            MonoBehaviour player = Player();
            object bag = player == null ? null : Get(player, "Mochila");
            var view = bag == null ? null : Get(bag, "_vistaCanvas") as Component;
            if (view == null) return all;
            foreach (MonoBehaviour c in Live(kind.TypeName))
            {
                if (!c.isActiveAndEnabled || !c.transform.IsChildOf(view.transform)) continue;
                string raw = RawLabel(c.transform);
                string title = ControlNames.Title(raw);
                all.Add(new Found { Control = c, Label = ControlNames.Tidy(ControlNames.NoTags(raw)), Name = ControlNames.Token(title.Length > 0 ? title : c.gameObject.name) });
            }
            SetIds(all, kind.Name);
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
        private static string FieldHolding(MonoBehaviour owner, MonoBehaviour button, string typeName)
        {
            if (owner.GetType().Namespace != null) return null; // the game's own classes have none
            for (Type t = owner.GetType(); t != null && t != typeof(MonoBehaviour); t = t.BaseType)
                foreach (FieldInfo f in t.GetFields(Declared))
                    if (!f.IsStatic && f.FieldType.FullName == typeName && ReferenceEquals(f.GetValue(owner), button)) return owner.GetType().Name + "." + f.Name;
            return null;
        }

        // Every text below the object, with its formatting tags and a form feed between two of them.
        private static string RawLabel(Transform t)
        {
            var sb = new StringBuilder();
            foreach (MonoBehaviour c in t.GetComponentsInChildren<MonoBehaviour>(false))
            {
                if (c == null) continue;
                string text = Get(c, "m_text") as string ?? Get(c, "m_Text") as string;
                if (string.IsNullOrEmpty(text)) continue;
                if (sb.Length > 0) sb.Append('\f');
                sb.Append(text);
                if (sb.Length > 400) break;
            }
            return sb.ToString();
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
        // What the open tablet page says, from top to bottom, for messages and figures that no button carries.
        private static string TextJson()
        {
            var lines = new List<KeyValuePair<Vector3, string>>();
            foreach (string type in new[] { "TMPro.TextMeshProUGUI", "UnityEngine.UI.Text" })
                foreach (MonoBehaviour c in Live(type))
                {
                    if (!c.isActiveAndEnabled) continue;
                    Transform tablet = null;
                    for (Transform t = c.transform; t != null; t = t.parent)
                        foreach (MonoBehaviour owner in t.GetComponents<MonoBehaviour>())
                            if (owner != null && owner.GetType().Name.StartsWith("Tablet", StringComparison.Ordinal)) tablet = t;
                    string text = tablet == null ? null : (Get(c, type.StartsWith("TMPro", StringComparison.Ordinal) ? "m_text" : "m_Text") as string);
                    if (text == null || (text = ControlNames.NoTags(text).Trim()).Length == 0) continue;
                    lines.Add(new KeyValuePair<Vector3, string>(tablet.InverseTransformPoint(c.transform.position), text));
                }
            lines.Sort((x, y) => Mathf.Round(x.Key.y * 1000f) != Mathf.Round(y.Key.y * 1000f) ? y.Key.y.CompareTo(x.Key.y) : x.Key.x.CompareTo(y.Key.x));
            var sb = new StringBuilder("{\"list\":\"text\",\"outcome\":\"success\",\"count\":" + lines.Count + ",\"lines\":[");
            for (int i = 0; i < lines.Count && i < 400; i++) sb.Append(i == 0 ? "\n" : ",\n").Append(Json(lines[i].Value.Length > 8000 ? lines[i].Value.Substring(0, 8000) : lines[i].Value));
            return sb.Append("\n]}\n").ToString();
        }

        private static string ListJson(string what)
        {
            if (what == "dialog") return DialogJson();
            if (what == "player") return PlayerJson();
            if (what == "text") return TextJson();
            if (what != "tablet" && what != "controls" && what != "things" && what != "backpack") return null;
            var all = new List<Found>();
            foreach (Kind kind in Kinds)
                if (kind.List == what)
                    all.AddRange(what == "tablet" ? OnTablet(kind) : what == "backpack" ? InBackpack(kind) : Controls(kind));
            all.Sort((x, y) => string.CompareOrdinal(x.Id, y.Id));
            var sb = new StringBuilder("{\"list\":").Append(Json(what)).Append(",\"outcome\":\"success\",\"controls\":[");
            for (int i = 0; i < all.Count; i++)
            {
                Found f = all[i];
                sb.Append(i == 0 ? "\n" : ",\n").Append("{\"id\":").Append(Json(f.Id));
                if (what == "tablet" || what == "backpack") sb.Append(",\"label\":").Append(Json(f.Label)).Append(",\"clickable\":").Append(true.Equals(Get(f.Control, "m_Interactable")) ? "true" : "false");
                if (what != "tablet" && what != "backpack" || f.State != null) sb.Append(",\"state\":").Append(Json(GeneralState(f.Control, f.State)));
                if (what == "things") sb.Append(",\"place\":").Append(Json(Place(f.Control.transform)));
                if (what != "tablet" && what != "backpack") sb.Append(",\"active\":").Append(f.Control.isActiveAndEnabled ? "true" : "false");
                if (true.Equals(Get(f.Control, "TieneProtector"))) sb.Append(",\"cover\":true");
                if (f.Refusal != null) sb.Append(",\"refused\":").Append(Json(f.Refusal));
                sb.Append('}');
            }
            return sb.Append("\n]}\n").ToString();
        }
    }
}
