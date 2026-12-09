@echo off
echo Launching Microsoft Edge with Same-Browser Automation (CDP port 9222)...
set EDGE="C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if not exist %EDGE% set EDGE="C:\Program Files\Microsoft\Edge\Application\msedge.exe"
start "" %EDGE% --remote-debugging-port=9222 --user-data-dir="%~dp0..\data\edge_shared_profile" "http://127.0.0.1:8765/"
