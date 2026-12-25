@echo off
rem Starts the helper of the in-game chat. Close this window to stop it.
title Nucleares chat helper
cd /d "%~dp0"
py -3.12 chat_helper.py
pause
