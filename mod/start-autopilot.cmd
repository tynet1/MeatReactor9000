@echo off
rem Starts the helper of the autopilot panel in the game. It does not start the autopilot: you do that in the game.
title Nucleares autopilot helper
cd /d "%~dp0"
py -3.12 autopanel.py
pause
