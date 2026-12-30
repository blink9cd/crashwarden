r"""The PowerShell of crashkeep's Windows setup script and of its undo, as constant text.

`ck_winsetup` puts one block of checked, quoted variables between these parts and changes
nothing in them. The only values written in here are the whole numbers just below.

The scripts run as administrator from an ordinary account's session, which decides two things
about them. They use PowerShell's own language, .NET, and `Set-StrictMode`, and no cmdlet from
a module: PowerShell looks for a module in the account's own folder first, so one planted
there would run as administrator. Their first statement leaves only the system's modules to be
found, all the same. And they start no other program.

The functions for the service accounts' folders are in `ck_winsetup_folders` and
`ck_winsetup_undo`, apart from everything here, so that a suite can run them on folders of its
own.
"""

from __future__ import annotations

from ck_windows import CRASH_DUMPS, LAB

#: The parent key's values: small dumps, and enough of them to outlast an hourly run.
SMALL_DUMP, KEPT_DUMPS = 1, 100
#: A lab program's values: full dumps, fewer of them, in a folder of their own.
FULL_DUMP, KEPT_LAB_DUMPS = 2, 10
#: The lab folder as the registry holds it: Windows fills in the crashing account's own, so
#: the script names no home folder.
LAB_FOLDER = rf"%LOCALAPPDATA%\{CRASH_DUMPS}\{LAB}"

APPLY_ABOUT = """\
# Written by crashkeep's --mode windows-setup. It runs as administrator.
# It keeps small dumps of every crash, full dumps of the lab programs below, and lets one
# account read, never change, the dump folders of Windows' four service accounts and
# Windows' kernel dump folders (Minidump and LiveKernelReports).
# windows-setup-undo.ps1 beside it puts the settings back.
# Run it only with the command that mode prints, which checks this file first."""

UNDO_ABOUT = """\
# Written by crashkeep's --mode windows-setup. It runs as administrator.
# It puts back the settings recorded before windows-setup.ps1 first changed them, but for a
# value another program changed since. The dump files stay.
# Run it only with the command that mode prints, which checks this file first."""

STRICT = """\
Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
"""

#: The functions both scripts use. Constant text: nothing is ever put into it.
COMMON = r"""
# The 64-bit registry, which is the one Windows reads these settings from.
$Machine = [Microsoft.Win32.RegistryKey]::OpenBaseKey(
    [Microsoft.Win32.RegistryHive]::LocalMachine,
    [Microsoft.Win32.RegistryView]::Registry64)

function Assert-Host {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [System.Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Nothing was changed: open the window as windows-setup says, as administrator.'
    }
    if ($PSVersionTable.PSVersion.Major -ne 5) {
        throw 'Nothing was changed: run this in Windows PowerShell 5.1.'
    }
    # Windows shows a 32-bit program another System32 than the real one.
    if (-not [System.Environment]::Is64BitProcess) {
        throw 'Nothing was changed: run this in 64-bit PowerShell.'
    }
    # Windows itself answers this, not an environment variable.
    if ([System.Environment]::SystemDirectory -ne "$WindowsFolder\System32") {
        throw "Nothing was changed: Windows is not in $WindowsFolder."
    }
}

# Whether a program's key is one crashkeep made: only those name the lab folder.
function Test-LabKey {
    param([Microsoft.Win32.RegistryKey] $Key)
    $held = $Key.GetValue('DumpFolder', $null,
        [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    return ($held -is [string]) -and ($held -eq $LabFolder)
}

function Unregister-LabProgram {
    param([string] $Program)
    $path = "$DumpsKey\$Program"
    $key = $Machine.OpenSubKey($path)
    if ($null -eq $key) {
        return
    }
    try {
        if (-not (Test-LabKey -Key $key)) {
            "${Program}: its key is not crashkeep's, so it is left alone."
            return
        }
    }
    finally {
        $key.Dispose()
    }
    $key = $Machine.OpenSubKey($path, $true)
    try {
        # The folder goes last: it is what marks the key as crashkeep's if this is cut short.
        foreach ($name in @('DumpType', 'DumpCount', 'DumpFolder')) {
            $key.DeleteValue($name, $false)
        }
        $empty = ($key.ValueCount -eq 0) -and ($key.SubKeyCount -eq 0)
    }
    finally {
        $key.Dispose()
    }
    if ($empty) {
        $Machine.DeleteSubKey($path)
        "${Program}: full dumps are off."
    }
    else {
        "${Program}: full dumps are off; its key stays, since it holds something else."
    }
}
"""

APPLY = rf"""
# The undo script can put back a DWORD only, so any other kind stops the script here.
function Assert-DumpValue {{
    $parent = $Machine.OpenSubKey($DumpsKey)
    if ($null -eq $parent) {{
        return
    }}
    try {{
        foreach ($name in @('DumpType', 'DumpCount')) {{
            if (($parent.GetValueNames() -contains $name) -and
                ($parent.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::DWord)) {{
                throw "Nothing was changed: LocalDumps holds a $name that is not a DWORD."
            }}
        }}
    }}
    finally {{
        $parent.Dispose()
    }}
}}

function Register-LabProgram {{
    param([string] $Program)
    $path = "$DumpsKey\$Program"
    $key = $Machine.OpenSubKey($path)
    if ($null -ne $key) {{
        try {{
            if (-not (Test-LabKey -Key $key)) {{
                "${{Program}}: another program made its key, so it is left alone."
                return
            }}
        }}
        finally {{
            $key.Dispose()
        }}
    }}
    $key = $Machine.CreateSubKey($path)
    try {{
        # The folder comes first: it is what marks the key as crashkeep's.
        $key.SetValue('DumpFolder', $LabFolder, [Microsoft.Win32.RegistryValueKind]::ExpandString)
        $key.SetValue('DumpType', {FULL_DUMP}, [Microsoft.Win32.RegistryValueKind]::DWord)
        $key.SetValue('DumpCount', {KEPT_LAB_DUMPS}, [Microsoft.Win32.RegistryValueKind]::DWord)
    }}
    finally {{
        $key.Dispose()
    }}
    "${{Program}}: full dumps, the last {KEPT_LAB_DUMPS}, in $LabFolder"
}}

# Every check comes before the first change.
Assert-Host
Assert-DumpValue

# The folders come before the registry: only a folder step can be refused, by what a service
# has put there, and each puts back what it moved. So if the script stops in one, no setting
# has changed. A folder that is not done stops neither the others nor the settings.
$failed = [System.Collections.Generic.List[string]]::new()
Grant-ServiceRead -Folders $ServiceFolders -Account $Account -Owner $FolderOwner -Failed $failed
Grant-ServiceRead -Folders $KernelFolders -Account $Account -Owner $FolderOwner -Failed $failed

$parent = $Machine.CreateSubKey($DumpsKey)
try {{
    $parent.SetValue('DumpType', {SMALL_DUMP}, [Microsoft.Win32.RegistryValueKind]::DWord)
    $parent.SetValue('DumpCount', {KEPT_DUMPS}, [Microsoft.Win32.RegistryValueKind]::DWord)
}}
finally {{
    $parent.Dispose()
}}
'Every program: small dumps, the last {KEPT_DUMPS}.'

foreach ($program in $LeftAlone) {{
    "${{program}}: its key was there before crashkeep's setup, so it is left alone."
}}
foreach ($program in $DroppedPrograms) {{
    Unregister-LabProgram -Program $program
}}
foreach ($program in $LabPrograms) {{
    Register-LabProgram -Program $program
}}
Assert-EveryFolder -Failed $failed
'Done. windows-setup-undo.ps1 puts the settings back.'
"""

UNDO = r"""
# Puts back one value, if it still is the one the setup wrote.
function Restore-DumpValue {
    param([Microsoft.Win32.RegistryKey] $Key, [string] $Name, [int] $Written, $Value)
    $held = $Key.GetValue($Name)
    # The kind is asked too: PowerShell calls the text '1' equal to the number.
    if (($held -isnot [int]) -or ($held -ne $Written)) {
        if (($null -eq $held) -and ($null -eq $Value)) {
            "${Name}: not set, as before the setup."
        }
        elseif (($held -is [int]) -and ($held -eq $Value)) {
            "${Name}: already $Value, as before the setup."
        }
        else {
            "${Name}: another program changed it since the setup, so it is left alone."
        }
        return
    }
    if ($null -eq $Value) {
        $Key.DeleteValue($Name, $false)
        "${Name}: removed, as it was not set before."
    }
    else {
        $Key.SetValue($Name, [int] $Value, [Microsoft.Win32.RegistryValueKind]::DWord)
        "${Name}: back to $Value."
    }
}

Assert-Host
# The settings come first here: once they are back, no new dump lands in a folder being moved
# because of them, and a folder that is not done leaves no setting on.
foreach ($program in $LabPrograms) {
    Unregister-LabProgram -Program $program
}

$parent = $Machine.OpenSubKey($DumpsKey, $true)
if (($null -eq $parent) -and $KeyExisted) {
    'LocalDumps: another program removed it since the setup, so it is left alone.'
}
if ($null -ne $parent) {
    $empty = $false
    try {
        Restore-DumpValue -Key $parent -Name 'DumpType' -Written $SetDumpType -Value $OldDumpType
        Restore-DumpValue -Key $parent -Name 'DumpCount' -Written $SetDumpCount -Value $OldDumpCount
        $empty = ($parent.ValueCount -eq 0) -and ($parent.SubKeyCount -eq 0)
    }
    finally {
        $parent.Dispose()
    }
    # A key that holds another program's settings stays.
    if ($empty -and (-not $KeyExisted)) {
        $Machine.DeleteSubKey($DumpsKey)
        'LocalDumps: removed, as it was not there before.'
    }
}
$failed = [System.Collections.Generic.List[string]]::new()
Revoke-ServiceRead -Folders $ServiceFolders -Account $Account -Owner $FolderOwner -Failed $failed
Revoke-ServiceRead -Folders $KernelFolders -Account $Account -Owner $FolderOwner -Failed $failed
Assert-EveryFolder -Failed $failed
'Done. The settings are back, but for any named above as left alone.'
"""
