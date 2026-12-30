"""The PowerShell that undoes the service accounts' readable dump folders.

Constant text, and function definitions alone, under the rules that `ck_winsetup_folders`
states. They call the functions in its `SHARED`, which the undo script holds before these.
"""

from __future__ import annotations

#: The functions of the undo script alone.
REVOKE = r"""
# Moves the folder the setup made out of the way, and the one from before back in. A folder
# the setup did not make stays, and so do its permissions.
function Revoke-FolderRead {
    param([string] $Folder, [string] $Account, [string] $Owner, [string[]] $Writers)
    # Both names are checked before the first move.
    $before = "$Folder-before-crashkeep"
    $back = Test-PlainFolder -Folder $before
    $aside = $null
    if (Test-PlainFolder -Folder $Folder) {
        if (-not (Test-SetupFolder -Folder $Folder -Account $Account -Owner $Owner -Writers $Writers)) {
            "${Folder}: the setup did not make it, or it was changed since, so it stays as it is."
            return
        }
        if ([System.IO.Directory]::GetFileSystemEntries($Folder).Length -eq 0) {
            [System.IO.Directory]::Delete($Folder)
            "${Folder}: the setup's was empty, so it is removed. Windows makes one when it needs it."
        }
        else {
            $aside = "$Folder-from-crashkeep-" + [System.Guid]::NewGuid().ToString('N')
            [System.IO.Directory]::Move($Folder, $aside)
        }
    }
    if (-not $back) {
        return
    }
    try {
        [System.IO.Directory]::Move($before, $Folder)
    }
    catch {
        $why = $_
        if ($null -ne $aside) {
            try {
                [System.IO.Directory]::Move($aside, $Folder)
            }
            catch {
                "${Folder}: the setup's could not be put back either."
            }
        }
        throw $why
    }
    "${Folder}: the one from before the setup is back."
}

# Names every folder a setup or an undo left beside this one. It removes only a new one that
# was never used, and only while it is empty.
function Show-LeftFolder {
    param([string] $Folder)
    $above = [System.IO.Path]::GetDirectoryName($Folder)
    $name = [System.IO.Path]::GetFileName($Folder)
    # The whole name, since a service can choose one, and what is printed may be pasted.
    $ours = '^-(before-crashkeep|(kept|new|from-crashkeep)-[0-9a-f]{32})\z'
    foreach ($path in [System.IO.Directory]::GetDirectories($above, "$name-*")) {
        $kind = $path.Substring($Folder.Length)
        if ($kind -notmatch $ours) {
            continue
        }
        if ([System.IO.File]::GetAttributes($path) -band [System.IO.FileAttributes]::ReparsePoint) {
            "${path}: a junction or a link the setup did not make, so it stays."
        }
        elseif (($kind -match '^-new-') -and (Clear-EmptyFolder -Folder $path)) {
            "${path}: removed, as it was empty."
        }
        elseif ($kind -match '^-from-') {
            "${path}: still there, with dumps this account can read. It can stay."
        }
        else {
            "${path}: still there, and may hold dumps. It can stay."
        }
    }
}

# Undoes one service's folder, then names what is left there, whether or not that worked.
function Undo-FolderRead {
    param([string] $Folder, [string] $Account, [string] $Owner, [string[]] $Writers)
    $above = [System.IO.Path]::GetDirectoryName($Folder)
    if (-not (Test-PlainFolder -Folder $above)) {
        "${Folder}: not there, so there is nothing to undo."
        return
    }
    $hold = Open-FolderHold -Folder $above
    try {
        if (-not (Test-PlainFolder -Folder $above)) {
            throw "$above went away, so nothing was done there."
        }
        try {
            Revoke-FolderRead -Folder $Folder -Account $Account -Owner $Owner -Writers $Writers
        }
        finally {
            Show-LeftFolder -Folder $Folder
        }
    }
    finally {
        $hold.Dispose()
    }
}

# Every service's folder in turn: one that cannot be done is named, and stops no other.
function Revoke-ServiceRead {
    param([System.Collections.IDictionary] $Folders, [string] $Account, [string] $Owner,
        [System.Collections.Generic.List[string]] $Failed)
    foreach ($folder in $Folders.Keys) {
        try {
            Undo-FolderRead -Folder $folder -Account $Account -Owner $Owner -Writers $Folders[$folder]
        }
        catch {
            "${folder}: NOT DONE: $($_.Exception.GetBaseException().Message)"
            $Failed.Add($folder)
        }
    }
}
"""
