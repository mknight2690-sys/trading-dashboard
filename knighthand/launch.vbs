Set sh = CreateObject("WScript.Shell")
root = Left(WScript.ScriptFullName, Len(WScript.ScriptFullName) - Len(WScript.ScriptName))
sh.Run """" & root & "node_modules\electron\dist\electron.exe"" """ & root & """", 0, False
