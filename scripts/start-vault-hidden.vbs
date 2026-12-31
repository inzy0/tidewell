' Runs start-vault.cmd with no console window (used by the sign-in autostart).
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Run "cmd /c """ & here & "\start-vault.cmd""", 0, False
