// "GO/<any id> near": walks the player to a control or thing.
//
// The route comes from the navigation map that the game's repair bot uses. The player is moved with the same Unity character
// controller as when a person plays, at walking speed, so walls and closed doors still stop them and a walk takes as long as
// it should. It can't use the elevator, the train or doors by itself: those have their own buttons.
using System;
using System.Text;
using UnityEngine;
using UnityEngine.AI;

namespace ControlSwitch
{
    public partial class Runner
    {
        private const float WalkSpeed = 5f; // the game's own walking speed, from PlayerMove
        private const float WalkLimitSeconds = 180f;
        private const float StuckSeconds = 6f; // a door that opens by itself needs a few seconds
        private const float CornerMetres = 0.4f;
        private const float NearMetres = 3f;

        private class Walk
        {
            public Transform To;
            public Vector3[] Corners;
            public int Next = 1; // the first corner is where the player stands
            public bool Partial, Stopped;
            public CharacterController Body;
            public MonoBehaviour Mover;
            public Vector3 LastPlace;
            public float LastMoved;
            public int Retries;
            public float Health;
        }

        private static string StartWalk(Attempt a, MonoBehaviour to)
        {
            MonoBehaviour player = Player();
            if (player == null) return "cannot find the player";
            var w = new Walk { To = to.transform, Body = player.GetComponent<CharacterController>(), LastPlace = player.transform.position };
            foreach (MonoBehaviour c in player.GetComponents<MonoBehaviour>()) if (c != null && c.GetType().Name == "PlayerMove") w.Mover = c;
            if (w.Body == null || w.Mover == null) return "cannot find how the player moves";
            string problem = CannotMove(w);
            if (problem != null) return problem;

            problem = FindRoute(w, player.transform.position);
            if (problem != null) return problem;
            w.Health = Health(player);
            if (float.IsNaN(w.Health)) return "cannot read the player's health";
            a.Holder = a.Button = player;
            a.Walk = w;
            LogRoute(a);
            return null;
        }

        private static void LogRoute(Attempt a)
        {
            Walk w = a.Walk;
            var route = new StringBuilder("Route to " + a.Control + (w.Partial ? ", only part of the way:" : ":"));
            foreach (Vector3 corner in w.Corners) route.Append(' ').Append(Num(corner.x)).Append('/').Append(Num(corner.y)).Append('/').Append(Num(corner.z));
            Log.LogInfo(route.ToString());
        }

        private static string FindRoute(Walk w, Vector3 start)
        {
            NavMeshQueryFilter filter = Filter();
            NavMeshHit from, goal;
            if (!NavMesh.SamplePosition(start, out from, 3f, filter)) return "the player is not standing on the navigation map";
            if (!NavMesh.SamplePosition(w.To.position, out goal, 5f, filter)) return "there is no floor on the navigation map near this one";
            var path = new NavMeshPath();
            if (!NavMesh.CalculatePath(from.position, goal.position, filter, path) || path.corners.Length < 2)
            {
                if (Vector3.Distance(start, w.To.position) > NearMetres) return "found no route";
                w.Corners = new[] { from.position }; // already there
            }
            else
            {
                w.Corners = path.corners;
                w.Partial = path.status != NavMeshPathStatus.PathComplete;
            }
            for (int i = 1; i < w.Corners.Length; i++)
            {
                float down = w.Corners[i - 1].y - w.Corners[i].y;
                if (down > 1f && down > 1.2f * Flat(w.Corners[i] - w.Corners[i - 1]).magnitude) return "the route has a drop of " + Num(down) + " m";
            }
            return null;
        }

        // A place on the map a little back and to one side. The same line again would only lead to the same obstacle.
        private static Vector3 Sidestep(Vector3 here, Vector3 to, float side)
        {
            Vector3 way = Flat(to - here).normalized;
            NavMeshHit hit;
            bool found = NavMesh.SamplePosition(here - way * 0.7f + new Vector3(way.z, 0f, -way.x) * side * 1.2f, out hit, 1f, Filter());
            return found && Mathf.Abs(hit.position.y - here.y) < 0.8f ? hit.position : here;
        }

        // Called every frame until the walk ends.
        private void KeepWalking(Attempt a, float now)
        {
            Walk w = a.Walk;
            string stop = w.Stopped ? "stopped by a request" : w.To == null ? "the target went away" : CannotMove(w);
            if (stop == null && !(Health(a.Holder) >= w.Health - 1f)) stop = "the player is getting hurt";
            Vector3 here = a.Holder.transform.position;
            if (w.LastMoved == 0f || Vector3.Distance(here, w.LastPlace) > 0.3f || Time.timeScale == 0f)
            {
                w.LastMoved = now;
                w.LastPlace = here;
            }
            while (w.Next < w.Corners.Length && Flat(w.Corners[w.Next] - here).magnitude < CornerMetres) w.Next++;
            bool arrived = w.Next >= w.Corners.Length;
            if (stop == null && !arrived && now - w.LastMoved > StuckSeconds)
            {
                Log.LogInfo("Stuck at " + Place(a.Holder.transform) + ", on the way to corner " + w.Next);
                if (w.Retries++ >= 2) stop = "something is in the way";
                else stop = FindRoute(w, Sidestep(here, w.Corners[w.Next], w.Retries == 1 ? 1f : -1f));
                w.Next = 0; // the sidestep itself
                w.LastMoved = now;
                if (stop == null) { LogRoute(a); return; }
                arrived = false;
            }
            if (stop == null && !arrived && now - a.Start > WalkLimitSeconds) stop = "it takes too long";
            if (stop == null && !arrived)
            {
                Vector3 way = Flat(w.Corners[w.Next] - here);
                float step = Mathf.Min(WalkSpeed * Mathf.Min(Time.deltaTime, 0.1f), way.magnitude);
                // Without the small step down the controller would count as airborne, and the game could add up a long fall.
                w.Body.Move(way.normalized * step + Vector3.down * 2f * Mathf.Min(Time.deltaTime, 0.1f));
                return;
            }
            attempt = null;
            a.After = Place(a.Holder.transform);
            float left = w.To == null ? float.NaN : Vector3.Distance(here, w.To.position);
            bool near = arrived && !w.Partial;
            Finish(a, near ? "success" : "failed", (stop ?? (near ? "arrived" : "the route ends here: a door, the elevator or a gap may be in the way")) + ", " + Num(left) + " m from it");
        }

        private static float Health(MonoBehaviour player)
        {
            object v = Get(player, "<Salud>k__BackingField");
            return v is float ? (float)v : v is int ? (int)v : float.NaN;
        }

        private static Vector3 Flat(Vector3 v) { return new Vector3(v.x, 0f, v.z); }

        private static string CannotMove(Walk w)
        {
            if (!w.Body.enabled) return "the player cannot move now";
            string mode = EnumName(Get(w.Mover, "<Modo>k__BackingField"));
            return mode == "LIBRE" ? null : "the player is not free to walk: " + (mode ?? "unknown mode") + " (is the tablet or a menu open?)";
        }

        private static NavMeshAgent Robot()
        {
            foreach (MonoBehaviour c in Live("CAsistente"))
            {
                var agent = Get(c, "Agente") as NavMeshAgent;
                if (agent != null) return agent;
            }
            return null;
        }

        private static NavMeshQueryFilter Filter()
        {
            NavMeshAgent robot = Robot();
            return new NavMeshQueryFilter { agentTypeID = robot == null ? 0 : robot.agentTypeID, areaMask = NavMesh.AllAreas };
        }

        private static string WalkJson(MonoBehaviour player)
        {
            var body = player.GetComponent<CharacterController>();
            string mode = null;
            foreach (MonoBehaviour c in player.GetComponents<MonoBehaviour>()) if (c != null && c.GetType().Name == "PlayerMove") mode = EnumName(Get(c, "<Modo>k__BackingField"));
            NavMeshAgent robot = Robot();
            NavMeshHit hit;
            return "{\"mode\":" + Json(mode ?? "unknown")
                + ",\"on_map\":" + (NavMesh.SamplePosition(player.transform.position, out hit, 3f, Filter()) ? "true" : "false")
                + (body == null ? "" : ",\"radius\":" + Num(body.radius) + ",\"height\":" + Num(body.height) + ",\"step\":" + Num(body.stepOffset) + ",\"slope\":" + Num(body.slopeLimit))
                + (robot == null ? "" : ",\"robot_type\":" + robot.agentTypeID + ",\"robot_areas\":" + robot.areaMask + ",\"robot_radius\":" + Num(robot.radius) + ",\"robot_height\":" + Num(robot.height)) + "}";
        }
    }
}
