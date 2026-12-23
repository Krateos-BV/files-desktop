# SPDX-FileCopyrightText: 2026 Nextcloud GmbH and Nextcloud contributors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# XEN-304: build the Xenia Files MSI in CI from a craft build.
#
# Expects, before it runs:
#   - the client compiled by craft with -DBUILD_WIN_MSI=ON (installs make-msi.bat,
#     the .wxs sources and NCMsiHelper64.dll to msi/, and the app .ico to bin/);
#   - `craft --package` run with [Packager]PackageType=PortablePackager, which
#     collects the client and its runtime dependencies into <buildRoot>\archive;
#   - WiX Toolset 3 installed, with the WIX environment variable set.
#
# It stages a flat install dir from that archive, runs make-msi.bat against it and
# prints the path of the resulting MSI. It signs nothing.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)] [string] $CraftRoot,
    [Parameter(Mandatory = $true)] [string] $OutDir
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$buildRoot = Join-Path $CraftRoot 'build\nextcloud-client'
$archive = Join-Path $buildRoot 'archive'
foreach ($p in @("$archive\bin", "$archive\msi\make-msi.bat")) {
    if (-not (Test-Path $p)) { throw "Missing $p. Did craft --package run with PortablePackager after a BUILD_WIN_MSI=ON compile?" }
}

Write-Host ':: Top level of the craft archive'
Get-ChildItem $archive | Format-Table -AutoSize Mode, Name | Out-String | Write-Host

if (-not $env:WIX -or -not (Test-Path (Join-Path $env:WIX 'bin\heat.exe'))) {
    throw "WiX Toolset 3 not found (WIX='$env:WIX')."
}

# The branded executable name, as configured into OEM.wxi.
$oem = Get-Content "$archive\msi\OEM.wxi" -Raw
if ($oem -notmatch '<\?define AppExe = "([^"]+)" \?>') { throw 'AppExe not found in OEM.wxi' }
$appExe = $Matches[1]
if ($oem -notmatch '<\?define AppIcon = "([^"]+)" \?>') { throw 'AppIcon not found in OEM.wxi' }
$appIcon = $Matches[1]
Write-Host ":: AppExe=$appExe AppIcon=$appIcon"

# Stage the install dir. Work on copies so the craft archive stays as craft left it.
$stage = Join-Path $env:RUNNER_TEMP 'msi-harvest'
$work = Join-Path $env:RUNNER_TEMP 'msi-work'
foreach ($d in @($stage, $work)) {
    if (Test-Path $d) { Remove-Item $d -Recurse -Force }
    New-Item -ItemType Directory -Path $d | Out-Null
}
Copy-Item "$archive\bin\*" $stage -Recurse

# The nextcloud-client blueprint's package blacklist drops every bin\*.exe whose
# name does not start with "nextcloud", which removes the branded xenia-files*.exe.
# Put back the executables this package itself installs, from its image dir.
$image = Get-ChildItem $buildRoot -Directory -Filter 'image-*' |
    Where-Object { $_.Name -notlike '*-dbg*' } | Select-Object -First 1
if (-not $image) { throw "No image-* dir under $buildRoot" }
Get-ChildItem (Join-Path $image.FullName 'bin') -Filter '*.exe' -ErrorAction SilentlyContinue | ForEach-Object {
    $dest = Join-Path $stage $_.Name
    if (-not (Test-Path $dest)) {
        Write-Host ":: Restoring $($_.Name) from $($image.Name) (dropped by the craft blacklist)"
        Copy-Item $_.FullName $dest
    }
}

# Windows builds install the client translations to <prefix>\i18n, but the client
# looks for them in <exe dir>\i18n (src/gui/application.cpp).
if (Test-Path "$archive\i18n") {
    Write-Host ':: Moving i18n next to the executable'
    New-Item -ItemType Directory -Path "$stage\i18n" -Force | Out-Null
    Copy-Item "$archive\i18n\*" "$stage\i18n" -Recurse -Force
}

# XEN-579: the client reads its default ignore list from next to the executable
# (ConfigFile::excludeFileFromSystem). CMake installs it to <prefix>\config\<name>,
# which this staging does not harvest, so copy it from the source tree, as
# upstream's single-build-installer-collect.bat does for its installer.
Copy-Item (Join-Path $PSScriptRoot '..\..\..\sync-exclude.lst') $stage

foreach ($f in @($appExe, $appIcon, 'NCContextMenu.dll', 'NCOverlays.dll', 'sync-exclude.lst')) {
    if (-not (Test-Path (Join-Path $stage $f))) { throw "Staged install dir is missing $f" }
}

# XEN-513: craft's archive\bin also holds the build and test tooling of the
# dependencies (gettext/glib/ICU/libpng/libxml2/pcre2 scripts, Qt's qt-cmake*.bat and
# *.py helpers, Qt Test and ICU test libraries). End users never need them, and
# scripts in Program Files are executable content. Drop them before harvesting.
$toolingRules = @(
    # Scripts by extension, at any depth: nothing in the client runs them.
    @{ Why = 'script'; Match = { param($f) $f.Extension -in '.bat', '.cmd', '.py', '.pl', '.sh' } },
    # Extensionless scripts (autopoint, gettextize, *-config, gdbus-codegen,
    # glib-mkenums, ...): recognised by their #! line, so no binary is touched.
    @{ Why = 'shebang script'; Match = {
        param($f)
        if ($f.Extension -ne '' -and $f.Name -notlike '*-config') { return $false }
        $fs = [System.IO.File]::OpenRead($f.FullName)
        try { $b = New-Object byte[] 2; $n = $fs.Read($b, 0, 2) } finally { $fs.Dispose() }
        return ($n -eq 2 -and $b[0] -eq 0x23 -and $b[1] -eq 0x21)
    } },
    # Test frameworks: Qt Test, Qt Quick Test and ICU's test and tool-util libraries.
    @{ Why = 'test/tool library'; Match = { param($f) $f.Name -match '^(Qt6(Quick)?Test[d]?\.dll|icu(test|tu)\d*[d]?\.dll)$' } },
    # Link-time and packaging metadata.
    @{ Why = 'build metadata'; Match = { param($f) $f.Extension -in '.lib', '.a', '.prl', '.pc', '.cmake' } }
)
$removed = @()
foreach ($f in @(Get-ChildItem $stage -File -Recurse)) {
    foreach ($rule in $toolingRules) {
        if (& $rule.Match $f) {
            $removed += [pscustomobject]@{ Path = $f.FullName.Substring($stage.Length + 1); Why = $rule.Why; Name = $f.Name }
            Remove-Item $f.FullName -Force
            break
        }
    }
}
# The QML test module (QtTest, quicktestplugin.dll) only loads Qt6QuickTest.dll,
# which is gone now. Drop the whole module directory, wherever craft put it.
foreach ($qmlTest in @(Get-ChildItem $stage -Directory -Recurse -Filter 'QtTest' |
        Where-Object { Get-ChildItem $_.FullName -File -Filter 'quicktestplugin*.dll' })) {
    Get-ChildItem $qmlTest.FullName -File -Recurse | ForEach-Object {
        $removed += [pscustomobject]@{ Path = $_.FullName.Substring($stage.Length + 1); Why = 'QML test module'; Name = $_.Name }
    }
    Remove-Item $qmlTest.FullName -Recurse -Force
}
# And the plugin itself, if it sits outside a QtTest directory.
foreach ($f in @(Get-ChildItem $stage -File -Recurse -Filter 'quicktestplugin*.dll')) {
    $removed += [pscustomobject]@{ Path = $f.FullName.Substring($stage.Length + 1); Why = 'QML test module'; Name = $f.Name }
    Remove-Item $f.FullName -Force
}
Write-Host ":: Removed $($removed.Count) build/test tooling files from the install dir (XEN-513)"
$removed | Sort-Object Why, Path | ForEach-Object { Write-Host ("   {0,-18} {1}" -f $_.Why, $_.Path) }
# A removed library must not be needed by anything that stays. PE import tables
# name their DLLs in ASCII, so a byte search of every remaining binary is enough.
$removedDlls = @($removed | Where-Object { $_.Name -like '*.dll' } | ForEach-Object { $_.Name })
if ($removedDlls) {
    $latin1 = [System.Text.Encoding]::GetEncoding(28591)
    $refs = @()
    foreach ($bin in @(Get-ChildItem $stage -File -Recurse -Include '*.dll', '*.exe')) {
        $text = $latin1.GetString([System.IO.File]::ReadAllBytes($bin.FullName))
        foreach ($d in $removedDlls) {
            if ($text.IndexOf($d, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
                $refs += "$($bin.FullName.Substring($stage.Length + 1)) -> $d"
            }
        }
    }
    if ($refs) { throw "Remaining binaries reference libraries XEN-513 removed: $($refs -join '; ')" }
}
foreach ($f in @($appExe, $appIcon, 'NCContextMenu.dll', 'NCOverlays.dll', 'Qt6Core.dll')) {
    if (-not (Test-Path (Join-Path $stage $f))) { throw "XEN-513 tooling removal took $f" }
}
$staged = @(Get-ChildItem $stage -File -Recurse | ForEach-Object { $_.FullName.Substring($stage.Length + 1) } | Sort-Object)
Write-Host "::group::Staged install dir: $($staged.Count) files"
$staged | ForEach-Object { Write-Host "   $_" }
Write-Host '::endgroup::'

# make-msi.bat calls uuidgen for the per-build ProductCode; it ships with the Windows SDK.
$uuidgen = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin\*\x64\uuidgen.exe' -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1
if (-not $uuidgen) { throw 'uuidgen.exe not found in the Windows SDK' }
$env:PATH = "$($uuidgen.DirectoryName);$env:PATH"

# XEN-473: make-msi.bat builds and embeds the language transforms only when
# WISUBSTG (and WILANGID) point at the Windows SDK sample scripts WiSubStg.vbs and
# WiLangId.vbs, which the runners do not have; without them the MSI is English only.
# Point both at our own scripts with the same command lines.
$env:WISUBSTG = Join-Path $PSScriptRoot 'xenia-embed-transform.vbs'
$env:WILANGID = Join-Path $PSScriptRoot 'xenia-set-languages.vbs'
foreach ($v in @($env:WISUBSTG, $env:WILANGID)) { if (-not (Test-Path $v)) { throw "Missing $v" } }

Copy-Item "$archive\msi\*" $work -Recurse
Push-Location $work
try {
    # make-msi.bat tests %ERRORLEVEL% inside parenthesised loops, where it is expanded
    # before the tool runs, so a failing candle/light does not stop it. Fail on any
    # WiX error line instead (the first CI run produced an MSI despite LGHT0204/ICE03).
    $log = & cmd /c "make-msi.bat `"$stage`" 2>&1"
    $code = $LASTEXITCODE
    $log | ForEach-Object { Write-Host $_ }
    if ($code -ne 0) { throw "make-msi.bat exited with $code" }
    $errors = @($log | Where-Object { $_ -match ' : error [A-Z]+[0-9]+' })
    if ($errors.Count -gt 0) { throw "WiX reported $($errors.Count) error(s); the MSI is not trustworthy." }
} finally {
    Pop-Location
}

$msi = @(Get-ChildItem $work -Filter '*.msi')
if ($msi.Count -ne 1) { throw "Expected one MSI in $work, found $($msi.Count)" }
# Read back what the MSI actually contains, so the CI log is evidence and a wrong
# UpgradeCode, product name or missing executable fails here, not on a user's PC.
function Get-MsiRows([string] $path, [string] $query) {
    $installer = New-Object -ComObject WindowsInstaller.Installer
    $db = $installer.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $installer, @($path, 0))
    $view = $db.GetType().InvokeMember('OpenView', 'InvokeMethod', $null, $db, @($query))
    $view.GetType().InvokeMember('Execute', 'InvokeMethod', $null, $view, $null) | Out-Null
    $rows = @()
    while ($rec = $view.GetType().InvokeMember('Fetch', 'InvokeMethod', $null, $view, $null)) {
        $n = $rec.GetType().InvokeMember('FieldCount', 'GetProperty', $null, $rec, $null)
        # A plain for loop: an index taken from the pipeline ($_) reaches COM wrapped,
        # and StringData rejects it with DISP_E_TYPEMISMATCH.
        $fields = @()
        for ([int] $i = 1; $i -le $n; $i++) {
            $fields += [string] $rec.GetType().InvokeMember('StringData', 'GetProperty', $null, $rec, [object[]] @($i))
        }
        $rows += , $fields
    }
    $view.GetType().InvokeMember('Close', 'InvokeMethod', $null, $view, $null) | Out-Null
    return , $rows
}
$props = @{}
foreach ($r in (Get-MsiRows $msi[0].FullName "SELECT Property, Value FROM Property")) { $props[$r[0]] = $r[1] }
Write-Host ':: MSI properties'
foreach ($k in 'ProductName', 'Manufacturer', 'ProductVersion', 'ProductCode', 'UpgradeCode', 'ARPPRODUCTICON', 'ARPCOMMENTS') {
    Write-Host ("   {0,-15} {1}" -f $k, $props[$k])
}
$fileRows = Get-MsiRows $msi[0].FullName "SELECT FileName FROM File"
$fileNames = @($fileRows | ForEach-Object { ($_[0] -split '\|')[-1] })
Write-Host ":: MSI File table: $($fileNames.Count) files"
$upgrade = Get-MsiRows $msi[0].FullName "SELECT UpgradeCode, Attributes FROM Upgrade"
Write-Host ":: MSI Upgrade table: $(($upgrade | ForEach-Object { $_ -join ' ' }) -join '; ')"
# WiX writes non-advertised <Class> elements as Registry rows (HKCR\CLSID\{...}),
# not into the Class table.
# Key is a reserved word in MSI SQL, so the column names are quoted.
$regRows = Get-MsiRows $msi[0].FullName 'SELECT `Root`, `Key` FROM `Registry`'
Write-Host ":: MSI Registry table: $($regRows.Count) rows"
$clsids = @($regRows | ForEach-Object { if ($_[1] -match '^CLSID\\(\{[0-9A-Fa-f-]+\})$') { $Matches[1].ToUpper() } } | Sort-Object -Unique)
Write-Host ":: MSI registers CLSIDs: $($clsids -join ', ')"

$cmake = Get-Content (Join-Path $PSScriptRoot '..\..\..\NEXTCLOUD.cmake') -Raw
if ($cmake -notmatch 'WIN_MSI_UPGRADE_CODE\s+"([0-9A-Fa-f-]+)"') { throw 'WIN_MSI_UPGRADE_CODE not found in NEXTCLOUD.cmake' }
$expectedUpgrade = "{$($Matches[1].ToUpper())}"
$problems = @()
if ($props['UpgradeCode'] -ne $expectedUpgrade) { $problems += "UpgradeCode $($props['UpgradeCode']) is not $expectedUpgrade" }
if ($props['UpgradeCode'] -eq '{FD2FCCA9-BB8F-4485-8F70-A0621B84A7F4}') { $problems += 'UpgradeCode is upstream Nextcloud''s' }
foreach ($f in @($appExe, 'NCContextMenu.dll', 'NCOverlays.dll', 'Qt6Core.dll', 'sync-exclude.lst')) {
    if ($fileNames -notcontains $f) { $problems += "File table lacks $f" }
}
$shellExtGuids = @([regex]::Matches($cmake, 'WIN_SHELLEXT_[A-Z_]+\s+"(\{[0-9A-Fa-f-]+\})"') | ForEach-Object { $_.Groups[1].Value.ToUpper() })
if ($shellExtGuids.Count -ne 6) { $problems += "found $($shellExtGuids.Count) WIN_SHELLEXT_* GUIDs in NEXTCLOUD.cmake, expected 6" }
foreach ($g in $shellExtGuids) {
    if ($clsids -notcontains $g) { $problems += "MSI does not register $g" }
}
# Upstream Nextcloud's context-menu and overlay CLSIDs must not appear.
foreach ($g in '{BC6988AB-ACE2-4B81-84DC-DC34F9B24401}', '{E0342B74-7593-4C70-9D61-22F294AAFE05}', '{E1094E94-BE93-4EA2-9639-8475C68F3886}',
               '{E243AD85-F71B-496B-B17E-B8091CBE93D2}', '{E3D6DB20-1D83-4829-B5C9-941B31C0C35A}', '{E4977F33-F93A-4A0A-9D3C-83DEA0EE8483}') {
    if ($clsids -contains $g) { $problems += "MSI registers upstream Nextcloud CLSID $g" }
}
# XEN-373: a release build (the workflow wrote xenia-release-version.txt) must name
# its release in the product name, which Apps shows, and in ARPCOMMENTS.
$releaseFile = Join-Path $PSScriptRoot '..\..\..\xenia-release-version.txt'
if (Test-Path $releaseFile) {
    $release = (Get-Content $releaseFile -TotalCount 1).Trim()
    if ($props['ProductName'] -notmatch " $([regex]::Escape($release))$") { $problems += "ProductName '$($props['ProductName'])' does not end with the release version $release" }
    if ($props['ARPCOMMENTS'] -notmatch [regex]::Escape($release)) { $problems += "ARPCOMMENTS '$($props['ARPCOMMENTS'])' lacks the release version $release" }
}

# XEN-473: the installer dialogs must be translated. Check that every language
# transform is embedded, that the Template lists its language (Windows Installer
# ignores the transform otherwise), and that applying it really changes the
# welcome dialog text. Keep this list in step with languages_to_id in make-msi.bat.in.
$expectedLanguages = [ordered]@{ '1031' = 'de-de'; '1036' = 'fr-fr'; '1040' = 'it-it'; '3082' = 'es-es'; '1043' = 'nl-nl'; '1032' = 'el-gr' }
# Assign first: Get-MsiRows returns its rows wrapped in one array (see $fileRows above).
$storageRows = Get-MsiRows $msi[0].FullName 'SELECT `Name` FROM `_Storages`'
$storages = @($storageRows | ForEach-Object { $_[0] })
Write-Host ":: MSI embedded transforms: $($storages -join ', ')"
$installer = New-Object -ComObject WindowsInstaller.Installer
$roDb = $installer.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $installer, [object[]] @([string] $msi[0].FullName, [int] 0))
$summary = $roDb.GetType().InvokeMember('SummaryInformation', 'GetProperty', $null, $roDb, [object[]] @([int] 0))
$template = [string] $summary.GetType().InvokeMember('Property', 'GetProperty', $null, $summary, [object[]] @([int] 7))
$summary = $null; $roDb = $null
Write-Host ":: MSI Template: $template"
$templateIds = @((($template -split ';', 2)[-1]) -split ',')
if ($templateIds[0] -ne '1033') { $problems += "Template '$template' does not start with the base language 1033" }
$welcomeQuery = 'SELECT `Text` FROM `Control` WHERE `Dialog_`=''WelcomeDlg'' AND `Control`=''Title'''
$welcomeRows = Get-MsiRows $msi[0].FullName $welcomeQuery
$englishWelcome = $welcomeRows[0][0]
Write-Host ("   {0,-6} {1}" -f 'en-us', $englishWelcome)
foreach ($id in $expectedLanguages.Keys) {
    $culture = $expectedLanguages[$id]
    if ($storages -notcontains $id) { $problems += "no embedded transform $id ($culture)"; continue }
    if ($templateIds -notcontains $id) { $problems += "Template '$template' lacks $id ($culture)" }
    # Apply the transform that was built for this culture to a scratch copy and read
    # the welcome title back. The embedded storage is a copy of the same .mst.
    # 32 = msiTransformErrorChangeCodePage: el-gr is built with codepage 1253.
    # [string]: Join-Path output reaches COM wrapped and InvokeMember rejects it
    # with DISP_E_TYPEMISMATCH.
    [string] $mst = Join-Path $work "$culture.mst"
    if (-not (Test-Path $mst)) { $problems += "transform file $culture.mst missing"; continue }
    [string] $scratch = Join-Path $env:RUNNER_TEMP "msi-lang-$culture.msi"
    Copy-Item $msi[0].FullName $scratch -Force
    $db = $installer.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $installer, [object[]] @($scratch, [int] 1))
    $db.GetType().InvokeMember('ApplyTransform', 'InvokeMethod', $null, $db, [object[]] @($mst, [int] 32)) | Out-Null
    $view = $db.GetType().InvokeMember('OpenView', 'InvokeMethod', $null, $db, [object[]] @([string] $welcomeQuery))
    $view.GetType().InvokeMember('Execute', 'InvokeMethod', $null, $view, $null) | Out-Null
    $rec = $view.GetType().InvokeMember('Fetch', 'InvokeMethod', $null, $view, $null)
    $text = [string] $rec.GetType().InvokeMember('StringData', 'GetProperty', $null, $rec, [object[]] @([int] 1))
    $view.GetType().InvokeMember('Close', 'InvokeMethod', $null, $view, $null) | Out-Null
    $rec = $null; $view = $null; $db = $null
    [System.GC]::Collect(); [System.GC]::WaitForPendingFinalizers()
    Remove-Item $scratch -Force -ErrorAction SilentlyContinue
    Write-Host ("   {0,-6} {1}" -f $culture, $text)
    if (-not $text -or $text -eq $englishWelcome) { $problems += "transform $id ($culture) leaves the welcome dialog in English" }
}
$installer = $null

if ($problems) { throw "MSI check failed: $($problems -join '; ')" }
Write-Host ':: MSI check passed'

New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
Copy-Item $msi[0].FullName $OutDir
$out = Join-Path $OutDir $msi[0].Name
Write-Host ":: Built $out ($([math]::Round($msi[0].Length / 1MB, 1)) MB)"
if ($env:GITHUB_OUTPUT) { "msi=$out" | Out-File -FilePath $env:GITHUB_OUTPUT -Encoding utf8 -Append }
