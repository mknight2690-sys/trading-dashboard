Set sh = CreateObject("WScript.Shell")
root = Left(WScript.ScriptFullName, Len(WScript.ScriptFullName) - Len(WScript.ScriptName))
sh.CurrentDirectory = root
sh.Run "node """ & root & "bishop_trader.js""", 0, False
