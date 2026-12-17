@echo off
rem Builds Money Bot's .exe and installer. Just double-click this file.
rem Takes a few minutes the first time. Nothing here places any trades.
title Building Money Bot
cd /d "%~dp0"

echo.
echo [1/4] Installing what Money Bot needs...
py -m pip install -r requirements.txt
if errorlevel 1 goto fail

echo.
echo [2/4] Drawing the icon...
py assets\make_icon.py
if errorlevel 1 goto fail

echo.
echo [3/4] Building MoneyBot.exe (this is the slow bit)...
py -m PyInstaller build_exe.spec --noconfirm
if errorlevel 1 goto fail

echo.
echo [4/4] Making the installer...
call :findiscc
if defined ISCC goto haveiscc
echo Inno Setup isn't installed yet, so installing it now (free, from Windows' own winget)...
winget install --id JRSoftware.InnoSetup -e --accept-source-agreements --accept-package-agreements
call :findiscc
if not defined ISCC goto noiscc
:haveiscc
"%ISCC%" installer.iss
if errorlevel 1 goto fail

echo.
echo ==========================================================
echo  Done! Your installer is: Output\MoneyBot_Setup_1.0.0.exe
echo  (The app on its own is: dist\MoneyBot\MoneyBot.exe)
echo ==========================================================
explorer Output
pause
exit /b 0

:findiscc
set "ISCC="
for %%V in (6 7 8) do (
  if exist "%ProgramFiles(x86)%\Inno Setup %%V\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup %%V\ISCC.exe"
  if exist "%ProgramFiles%\Inno Setup %%V\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup %%V\ISCC.exe"
  if exist "%LocalAppData%\Programs\Inno Setup %%V\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup %%V\ISCC.exe"
)
if not defined ISCC for /f "delims=" %%P in ('where ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%P"
exit /b 0

:noiscc
echo.
echo The .exe is built (dist\MoneyBot\MoneyBot.exe) but Inno Setup couldn't be installed.
echo Get it free from https://jrsoftware.org/isdl.php, install it, then double-click this file again.
pause
exit /b 1

:fail
echo.
echo Something went wrong above. Take a screenshot of this window and open an issue on the GitHub page.
pause
exit /b 1
