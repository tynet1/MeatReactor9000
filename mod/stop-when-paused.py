"""Waits until the game is closed (with --pause: or has been paused for 5 s), then stops the driver and guard given by process id."""
import subprocess, sys, time
import nuc

pids, plant, paused, down = [a for a in sys.argv[1:] if a != "--pause"], nuc.Plant(None), 0, 0
print("watching over", pids, flush=True)
while True:
    try:
        speed, down = nuc.num(plant.read(["GAME_SIM_SPEED"]).get("GAME_SIM_SPEED")), 0
        paused = paused + 1 if speed == 0 else 0
    except nuc.Down:
        paused, down = 0, down + 1
    if down >= 5:
        listing = subprocess.run(["tasklist", "/fi", "imagename eq Nucleares.exe", "/nh"], capture_output=True, text=True).stdout
        if "Nucleares" not in listing:
            why = "game closed"; break
        down = 0
    if paused >= 5 and "--pause" in sys.argv:
        why = "game paused"; break
    time.sleep(1)
for pid in pids:
    line = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
                          capture_output=True, text=True).stdout
    if "--live" in line and any(n in line for n in ("guard.py", "drive.py", "power.py")):
        subprocess.run(["taskkill", "/f", "/pid", pid])
print(time.strftime("%H:%M:%S", time.gmtime()), why, "- driver and guard stopped", flush=True)
