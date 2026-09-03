Option Explicit

' Mo o xem kenh trao doi (Claude <-> Codex <-> chu du an).
' Dung pythonw.exe de KHONG hien cua so den, va KHONG redirect log:
' app nay khong de ra tien trinh con nen khong can log, va tranh luon
' bay giu-khoa-file da tung lam ket watchdog (xem CLAUDE.md).

Dim shell, fso, folder, scriptPath, pyw, command
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

folder = fso.GetParentFolderName(WScript.ScriptFullName)
scriptPath = folder & "\traodoi.py"
shell.CurrentDirectory = folder

' Uu tien pythonw ben canh python dang dung; khong co thi de he thong tu tim.
pyw = shell.ExpandEnvironmentStrings( _
    "%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe")
If Not fso.FileExists(pyw) Then
    pyw = "pythonw.exe"
End If

command = Chr(34) & pyw & Chr(34) & " " & Chr(34) & scriptPath & Chr(34) & " view"
shell.Run command, 1, False
