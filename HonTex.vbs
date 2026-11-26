Option Explicit
Dim fso, sh, baseDir, serverPy, pyCmd, candidates, c, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")

baseDir  = fso.GetParentFolderName(WScript.ScriptFullName)
serverPy = baseDir & "\app\server.py"

' Find Python 3 pythonw.exe (windowless) cleanly
pyCmd = ""
candidates = Array( _
  "C:\Python312\pythonw.exe", _
  "C:\Python311\pythonw.exe", _
  "C:\Python314\pythonw.exe", _
  sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"), _
  sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe"), _
  sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe") _
)

For Each c In candidates
  If fso.FileExists(c) Then
    pyCmd = """" & c & """"
    Exit For
  End If
Next

If pyCmd = "" Then
  ' Fallback to pyw launcher or pythonw on PATH
  On Error Resume Next
  If sh.Run("cmd /c where pyw >nul 2>&1", 0, True) = 0 Then
    pyCmd = "pyw -3"
  ElseIf sh.Run("cmd /c where pythonw >nul 2>&1", 0, True) = 0 Then
    pyCmd = "pythonw"
  End If
  On Error GoTo 0
End If

If pyCmd = "" Then
  MsgBox "Python 3 was not found. Please install Python 3.8+ from https://python.org and try again.", vbExclamation, "HonTex"
  WScript.Quit 1
End If

cmd = pyCmd & " """ & serverPy & """ --app-window"
sh.CurrentDirectory = baseDir
sh.Run cmd, 0, False
