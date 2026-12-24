Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = appDir
pythonw = "C:\Users\acc4\AppData\Local\Programs\Python\Python312\pythonw.exe"
If Not fso.FileExists(pythonw) Then
    pythonw = "pythonw.exe"
End If
' Use window style 1 (SW_SHOWNORMAL) so the PyWebView GUI window is visible;
' pythonw.exe guarantees there is NO black terminal window.
WshShell.Run """" & pythonw & """ """ & appDir & "\desktop_launcher.py""", 1, False
