' SPDX-FileCopyrightText: 2026 Nextcloud GmbH and Nextcloud contributors
' SPDX-License-Identifier: GPL-2.0-or-later
'
' XEN-473: list every language the MSI has a transform for in the summary
' information Template property ("x64;1033,1043,..."). Windows Installer only
' looks for an embedded language transform when the display language is in that
' list. Same command line as the Windows SDK sample WiLangId.vbs ("Package" form),
' which make-msi.bat calls through %WILANGID%:
'
'   cscript //nologo xenia-set-languages.vbs <package.msi> Package <id>[,<id>...]
Option Explicit

Const msiOpenDatabaseModeTransact = 1
Const PID_TEMPLATE = 7

Dim args : Set args = WScript.Arguments
If args.Count <> 3 Then
    WScript.Echo "usage: cscript xenia-set-languages.vbs <package.msi> Package <id>[,<id>...]"
    WScript.Quit 2
End If
If LCase(args(1)) <> "package" Then
    WScript.Echo "error: only the Package form is supported, got '" & args(1) & "'"
    WScript.Quit 2
End If
Dim msiPath, ids, id
msiPath = args(0) : ids = args(2)
For Each id In Split(ids, ",")
    If Not IsNumeric(id) Then
        WScript.Echo "error: language ID '" & id & "' is not a number"
        WScript.Quit 2
    End If
Next

Dim installer, db, si, template, platform
Set installer = CreateObject("WindowsInstaller.Installer")
Set db = installer.OpenDatabase(msiPath, msiOpenDatabaseModeTransact)
Set si = db.SummaryInformation(1)
template = si.Property(PID_TEMPLATE)
platform = ""
If InStr(template, ";") > 0 Then platform = Left(template, InStr(template, ";") - 1)
si.Property(PID_TEMPLATE) = platform & ";" & ids
si.Persist
db.Commit
WScript.Echo "Template of " & msiPath & ": '" & template & "' -> '" & platform & ";" & ids & "'"
