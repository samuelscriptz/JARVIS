' J.A.R.V.I.S. Silent Background Launcher
' Starts J.A.R.V.I.S. without opening any command prompt or terminal window.
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "d:\Projects\JARVIS"
WshShell.Run "cmd /c npm start", 0, False
