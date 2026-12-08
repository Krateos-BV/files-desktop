' SPDX-FileCopyrightText: 2026 Nextcloud GmbH and Nextcloud contributors
' SPDX-License-Identifier: GPL-2.0-or-later
'
' XEN-473: embed a language transform into an MSI as a sub-storage named by its
' language ID, so Windows Installer applies it on a matching display language.
' Same command line as the Windows SDK sample WiSubStg.vbs, which make-msi.bat
' calls through %WISUBSTG% but which is not on the build runners:
'
'   cscript //nologo xenia-embed-transform.vbs <package.msi> <transform.mst> <langid>
Option Explicit

Const msiOpenDatabaseModeTransact = 1
Const msiViewModifyAssign = 3

Dim args : Set args = WScript.Arguments
If args.Count <> 3 Then
    WScript.Echo "usage: cscript xenia-embed-transform.vbs <package.msi> <transform.mst> <langid>"
    WScript.Quit 2
End If
Dim msiPath, mstPath, storageName
msiPath = args(0) : mstPath = args(1) : storageName = args(2)
If Not IsNumeric(storageName) Then
    WScript.Echo "error: language ID '" & storageName & "' is not a number"
    WScript.Quit 2
End If

Dim installer, db, view, rec
Set installer = CreateObject("WindowsInstaller.Installer")
Set db = installer.OpenDatabase(msiPath, msiOpenDatabaseModeTransact)
Set view = db.OpenView("SELECT `Name`, `Data` FROM `_Storages`")
view.Execute
Set rec = installer.CreateRecord(2)
rec.StringData(1) = storageName
rec.SetStream 2, mstPath
' Assign inserts the sub-storage, or replaces one with the same name.
view.Modify msiViewModifyAssign, rec
view.Close
db.Commit
WScript.Echo "Embedded " & mstPath & " as sub-storage " & storageName & " in " & msiPath
