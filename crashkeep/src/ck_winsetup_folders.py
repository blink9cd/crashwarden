r"""The PowerShell that makes the service accounts' dump folders readable.

Constant text, and function definitions alone: `ck_winsetup` puts it into both scripts, and
the suite runs these same functions on folders of its own. So nothing here reads a variable
of the script around it, names a real folder, or reaches the registry.

A service has full control of its own profile, so what is there may be arranged to turn an
administrator's step against someone else. These rules follow from that:

- The permissions of a folder that exists are never changed. Windows hands new access down to
  what a folder holds, a hard link to some other file included. So a readable folder is made
  new and empty and takes the old one's place.
- The folder above is held by an open file while anything in it is checked and moved, so
  Windows refuses to rename it, or any folder above it, in between. That ends every swap but
  one: a service that puts a link there for the instant the file is made, and takes it away
  before the next check, leaves the file holding some other folder. So no step is one that
  would do harm in the wrong place: a folder of dumps is renamed, or a new one made that this
  account can read, and nothing but an empty folder is ever deleted.
- A new folder gets the rules of the one it replaces only where each is one Windows itself gives
  such a folder (`Test-KnownRule`). Any other rule stops the step.
- No junction or link is followed, moved, or removed, and no folder that holds anything is
  deleted.
"""

from __future__ import annotations

#: The functions both scripts use. The undo's own are in `ck_winsetup_undo`.
SHARED = r"""
# Whether every part of a folder's path is there. Any part that is a junction or a link
# stops the step: following one would lead somewhere else.
function Test-PlainFolder {
    param([string] $Folder)
    $current = $Folder.Substring(0, 3)
    foreach ($part in $Folder.Substring(3).Split('\')) {
        $current = [System.IO.Path]::Combine($current, $part)
        try {
            $attributes = [System.IO.File]::GetAttributes($current)
        }
        catch [System.IO.FileNotFoundException], [System.IO.DirectoryNotFoundException] {
            return $false
        }
        if ($attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "$current is a junction or a link, which is never followed."
        }
    }
    return $true
}

# While a file in a folder is open, Windows refuses to rename or replace that folder or any
# above it, so a path checked while this is held stays as checked, unless the file was made
# through a link that was gone again by that check, which no step here does harm by.
# The file is empty and removes itself when it is closed.
function Open-FolderHold {
    param([string] $Folder)
    $name = "$Folder\crashkeep-" + [System.Guid]::NewGuid().ToString('N') + '.tmp'
    return [System.IO.FileStream]::new($name, [System.IO.FileMode]::CreateNew,
        [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite, 1,
        [System.IO.FileOptions]::DeleteOnClose)
}

# The two rules the setup gives a folder it makes: first to read and list, for the folder and
# all made in it later; then the setup's mark, a rule for the folder alone that allows nothing
# the first does not, so nobody has a reason to add one by hand.
function Get-SetupRule {
    param([string] $Account)
    $sid = [System.Security.Principal.SecurityIdentifier]::new($Account)
    [System.Security.AccessControl.FileSystemAccessRule]::new($sid,
        [System.Security.AccessControl.FileSystemRights]::ReadAndExecute,
        [System.Security.AccessControl.InheritanceFlags] 'ContainerInherit, ObjectInherit',
        [System.Security.AccessControl.PropagationFlags]::None,
        [System.Security.AccessControl.AccessControlType]::Allow)
    [System.Security.AccessControl.FileSystemAccessRule]::new($sid,
        [System.Security.AccessControl.FileSystemRights]::ReadAttributes,
        [System.Security.AccessControl.InheritanceFlags]::None,
        [System.Security.AccessControl.PropagationFlags]::None,
        [System.Security.AccessControl.AccessControlType]::Allow)
}

# One line of text for each rule, so that two can be compared.
function Get-RuleText {
    param([System.Security.AccessControl.FileSystemAccessRule[]] $Rule)
    foreach ($one in $Rule) {
        "$($one.IdentityReference.Value) $($one.AccessControlType) " +
        "$([int] $one.FileSystemRights) $($one.InheritanceFlags) $($one.PropagationFlags)"
    }
}

# A folder's owner and rules.
function Get-FolderSecurity {
    param([string] $Folder)
    return [System.IO.DirectoryInfo]::new($Folder).GetAccessControl(
        [System.Security.AccessControl.AccessControlSections] 'Access, Owner')
}

# Whether a rule is one that Windows itself gives a service's dump folder: full control for an
# account that writes there, or the one that lets an isolated desktop app pass through, which
# is the capability isolatedWin32-userProfileMinimal. Its SID is made from that name's hash.
function Test-KnownRule {
    param([System.Security.AccessControl.FileSystemAccessRule] $Rule, [string[]] $Writers)
    if ($Rule.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow) {
        return $false
    }
    $isolated = 'S-1-15-3-65536-599108337-2355189375-1353122160-3480128286-3345335107-' +
    '485756383-4087318168-230526575'
    if ($Rule.IdentityReference.Value -eq $isolated) {
        return $Rule.FileSystemRights -eq
        [System.Security.AccessControl.FileSystemRights] 'ExecuteFile, Synchronize'
    }
    $rights = [int] $Rule.FileSystemRights
    $full = [int][System.Security.AccessControl.FileSystemRights]::FullControl
    # Windows writes inherit-only full control on kernel dump folders as GENERIC_ALL (0x10000000).
    return ($Writers -contains $Rule.IdentityReference.Value) -and
    (($rights -eq $full) -or ($rights -eq 0x10000000))
}

# The rules set on a folder itself that are not such ones.
function Get-UnknownRule {
    param([System.Security.AccessControl.DirectorySecurity] $Security, [string[]] $Writers)
    foreach ($rule in $Security.GetAccessRules($true, $false,
            [System.Security.Principal.SecurityIdentifier])) {
        if (-not (Test-KnownRule -Rule $rule -Writers $Writers)) {
            $rule
        }
    }
}

# Whether the setup made this folder: it has the setup's owner, and its two rules, and no other
# but those Windows gives such a folder. A service that forges the mark, on a folder that
# Administrators own already, gains nothing: the setup then changes nothing, and the undo moves
# that folder aside, or deletes it when it is empty. One that spoils the mark only makes the
# undo leave the folder alone.
function Test-SetupFolder {
    param([string] $Folder, [string] $Account, [string] $Owner, [string[]] $Writers)
    $security = Get-FolderSecurity -Folder $Folder
    $held = $security.GetOwner([System.Security.Principal.SecurityIdentifier])
    if (($null -eq $held) -or ($held.Value -ne $Owner)) {
        return $false
    }
    $wanted = [System.Collections.Generic.HashSet[string]]::new(
        [string[]] @(Get-RuleText -Rule @(Get-SetupRule -Account $Account)))
    $own = @(Get-UnknownRule -Security $security -Writers $Writers)
    return $wanted.SetEquals([string[]] @(Get-RuleText -Rule $own))
}

# Deletes a folder that holds nothing, and says whether it is gone. Windows itself refuses to
# delete one that holds anything, so a file that arrives at the last moment is safe.
function Clear-EmptyFolder {
    param([string] $Folder)
    try {
        if (Test-PlainFolder -Folder $Folder) {
            [System.IO.Directory]::Delete($Folder)
        }
        return $true
    }
    catch {
        return $false
    }
}

# Ends the script in an error if any folder was not done, once all else is.
function Assert-EveryFolder {
    param([System.Collections.Generic.List[string]] $Failed)
    if ($Failed.Count -gt 0) {
        throw "Not done for $($Failed.Count) of the dump folders, for the reasons above: " +
        ($Failed -join ', ')
    }
}
"""

#: The functions of the setup script alone.
GRANT = r"""
# Holds a folder, after making it and any missing one above it. The nearest one that is there
# is held first, and each is made while the one above it is held, so none can be swapped for
# a junction on the way.
function Open-MadeFolderHold {
    param([string] $Folder)
    $missing = [System.Collections.Generic.Stack[string]]::new()
    $current = $Folder
    while (-not (Test-PlainFolder -Folder $current)) {
        $missing.Push($current)
        $current = [System.IO.Path]::GetDirectoryName($current)
    }
    $hold = Open-FolderHold -Folder $current
    try {
        while ($true) {
            # Again, now that nobody can change it.
            if (-not (Test-PlainFolder -Folder $current)) {
                throw "$current went away, so nothing was done there."
            }
            if ($missing.Count -eq 0) {
                return $hold
            }
            $current = $missing.Pop()
            [void][System.IO.Directory]::CreateDirectory($current)
            # Before the hold as well, which would otherwise make its file through a link.
            [void](Test-PlainFolder -Folder $current)
            $next = Open-FolderHold -Folder $current
            $hold.Dispose()
            $hold = $next
        }
    }
    catch {
        $hold.Dispose()
        throw
    }
}

# Whether an account may write in a folder and to the files made in it, by rules that name it.
# Windows turns a CREATOR OWNER rule into one for its owner that covers the folder alone, so
# asking about the files too leaves that one out.
function Test-WriteRule {
    param([object[]] $Rule, [string] $Account)
    $write = [int][System.Security.AccessControl.FileSystemRights]::Write
    # Rights a rule may hold in general terms, for what is made below: all, and write.
    $general = 0x50000000
    $here = 0
    $files = 0
    foreach ($one in $Rule) {
        if (($one.IdentityReference.Value -ne $Account) -or
            ($one.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow)) {
            continue
        }
        $rights = [int] $one.FileSystemRights
        if ($rights -band $general) {
            $rights = $rights -bor $write
        }
        if (-not ($one.PropagationFlags -band
                [System.Security.AccessControl.PropagationFlags]::InheritOnly)) {
            $here = $here -bor $rights
        }
        if ($one.InheritanceFlags -band
            [System.Security.AccessControl.InheritanceFlags]::ObjectInherit) {
            $files = $files -bor $rights
        }
    }
    return (($here -band $write) -eq $write) -and (($files -band $write) -eq $write)
}

# Stops the step when a service could not write its dumps in this folder.
function Assert-ServiceWrite {
    param([string] $Folder, [string[]] $Writers)
    $rules = @((Get-FolderSecurity -Folder $Folder).GetAccessRules($true, $true,
            [System.Security.Principal.SecurityIdentifier]))
    $stops = 0x50000000 -bor [int][System.Security.AccessControl.FileSystemRights]::Write
    foreach ($rule in $rules) {
        if (($rule.AccessControlType -eq [System.Security.AccessControl.AccessControlType]::Deny) -and
            ([int] $rule.FileSystemRights -band $stops)) {
            throw "A new folder here gets a rule that denies $($rule.IdentityReference.Value) writing."
        }
    }
    foreach ($writer in $Writers) {
        if (-not (Test-WriteRule -Rule $rules -Account $writer)) {
            throw "A new folder here gets no rule that lets $writer write, so dumps could be lost."
        }
    }
}

# The rules Windows hands down to any new folder in this place, read from a plain one made and
# deleted there. Windows adds none by itself to a folder that is created with rules of its own.
function Get-HandedDownSecurity {
    param([string] $Folder, [string] $Account)
    [void][System.IO.Directory]::CreateDirectory($Folder)
    $plain = Get-FolderSecurity -Folder $Folder
    [System.IO.Directory]::Delete($Folder)
    $raw = [System.Security.AccessControl.RawSecurityDescriptor]::new(
        $plain.GetSecurityDescriptorBinaryForm(), 0)
    for ($at = $raw.DiscretionaryAcl.Count - 1; $at -ge 0; $at--) {
        $one = $raw.DiscretionaryAcl[$at]
        # Neither a rule added in between, nor one that names the account and could give it
        # more than reading. That holds until permissions are next changed on a folder above:
        # Windows then hands down again whatever rules that folder has, for the account too.
        if ((-not $one.IsInherited) -or ($one.SecurityIdentifier.Value -eq $Account)) {
            $raw.DiscretionaryAcl.RemoveAce($at)
        }
    }
    $bytes = [byte[]]::new($raw.BinaryLength)
    $raw.GetBinaryForm($bytes, 0)
    $security = [System.Security.AccessControl.DirectorySecurity]::new()
    $security.SetSecurityDescriptorBinaryForm($bytes)
    return $security
}

# The permissions for a folder the setup makes: its owner, its two rules, those carried over
# from the folder it replaces, and what is handed down there. A sealed folder takes nothing
# from above, and neither does the new one in its place, so nobody gains access by the change
# but the account.
function Get-NewSecurity {
    param([string] $Folder, [string] $Account, [string] $Owner, [bool] $Sealed,
        [System.Security.AccessControl.FileSystemAccessRule[]] $Carried)
    if ($Sealed) {
        $security = [System.Security.AccessControl.DirectorySecurity]::new()
        $security.SetSecurityDescriptorSddlForm('D:P', 'Access')
    }
    else {
        $security = Get-HandedDownSecurity -Folder $Folder -Account $Account
    }
    $security.SetOwner([System.Security.Principal.SecurityIdentifier]::new($Owner))
    foreach ($rule in @($Carried) + @(Get-SetupRule -Account $Account)) {
        $security.AddAccessRule($rule)
    }
    return $security
}

# Makes an empty folder with those permissions from its first moment, and reads them back.
function Add-ReadableFolder {
    param([string] $Folder, [string] $Account, [string] $Owner, [string[]] $Writers,
        [bool] $Sealed, [System.Security.AccessControl.FileSystemAccessRule[]] $Carried)
    $security = Get-NewSecurity -Folder $Folder -Account $Account -Owner $Owner -Sealed $Sealed `
        -Carried $Carried
    [void][System.IO.Directory]::CreateDirectory($Folder, $security)
    if (-not (Test-SetupFolder -Folder $Folder -Account $Account -Owner $Owner -Writers $Writers)) {
        throw 'The new folder did not get its owner and the permissions it was made with.'
    }
    # The test above passes over the rules carried here, and says nothing of the seal. The rules
    # to compare with are added to an empty set, since Windows may write two rules as one.
    $made = Get-FolderSecurity -Folder $Folder
    $asked = [System.Security.AccessControl.DirectorySecurity]::new()
    foreach ($rule in @($Carried) + @(Get-SetupRule -Account $Account)) {
        $asked.AddAccessRule($rule)
    }
    $wanted = [System.Collections.Generic.HashSet[string]]::new(
        [string[]] @(Get-OwnRuleText -Security $asked))
    $handed = @($made.GetAccessRules($false, $true,
            [System.Security.Principal.SecurityIdentifier]))
    if ((-not $wanted.SetEquals([string[]] @(Get-OwnRuleText -Security $made))) -or
        ($made.AreAccessRulesProtected -ne $Sealed) -or ($Sealed -and ($handed.Count -gt 0))) {
        throw 'The new folder did not get the rules of the one it replaces.'
    }
    Assert-ServiceWrite -Folder $Folder -Writers $Writers
}

# The rules set on a folder itself, for the new one in its place to get as well. A rule that is
# not known stops the step: a service that writes there by it would lose its dumps, and nothing
# would say so later. So this refuses rather than print a line and go on: a line can be missed,
# and a folder left as it is loses nothing.
function Get-CarriedRule {
    param([System.Security.AccessControl.DirectorySecurity] $Security, [string[]] $Writers)
    $own = @($Security.GetAccessRules($true, $false,
            [System.Security.Principal.SecurityIdentifier]))
    $unknown = @(Get-UnknownRule -Security $Security -Writers $Writers)
    $bare = $Security.AreAccessRulesProtected -and ($own.Count -eq 0)
    if (($unknown.Count -eq 0) -and (-not $bare)) {
        return $own
    }
    $names = @(foreach ($rule in $unknown) {
            "$($rule.AccessControlType) $($rule.FileSystemRights) to $($rule.IdentityReference.Value)"
        })
    if ($bare) {
        $names += 'none, and it takes none from the folder above'
    }
    throw 'It has permissions of its own that the setup does not know, so a service could lose ' +
    "its dumps in a new folder ($($names -join '; ')). It stays as it is."
}

# The rules set on a folder itself, rather than handed down to it, as text.
function Get-OwnRuleText {
    param([System.Security.AccessControl.DirectorySecurity] $Security)
    Get-RuleText -Rule @($Security.GetAccessRules($true, $false,
            [System.Security.Principal.SecurityIdentifier]))
}

# Puts a readable folder in the place of one service's. When a step fails, the folder from
# before is in its place again, and the new one is gone.
function Grant-FolderRead {
    param([string] $Folder, [string] $Account, [string] $Owner, [string[]] $Writers)
    $hold = Open-MadeFolderHold -Folder ([System.IO.Path]::GetDirectoryName($Folder))
    try {
        $there = Test-PlainFolder -Folder $Folder
        $sealed = $false
        $carried = @()
        $kept = "$Folder-before-crashkeep"
        if (Test-PlainFolder -Folder $kept) {
            $kept = "$Folder-kept-" + [System.Guid]::NewGuid().ToString('N')
        }
        if ($there) {
            if (Test-SetupFolder -Folder $Folder -Account $Account -Owner $Owner -Writers $Writers) {
                "${Folder}: made already, and this account can read it."
                return
            }
            $read = @(Get-RuleText -Rule @(Get-SetupRule -Account $Account))[0]
            $security = Get-FolderSecurity -Folder $Folder
            if (@(Get-OwnRuleText -Security $security) -contains $read) {
                "${Folder}: this account can read it by a rule the setup did not make, so it stays."
                return
            }
            $sealed = $security.AreAccessRulesProtected
            $carried = @(Get-CarriedRule -Security $security -Writers $Writers)
        }
        $new = "$Folder-new-" + [System.Guid]::NewGuid().ToString('N')
        $moved = $false
        try {
            Add-ReadableFolder -Folder $new -Account $Account -Owner $Owner -Writers $Writers `
                -Sealed $sealed -Carried $carried
            if ($there) {
                [System.IO.Directory]::Move($Folder, $kept)
                $moved = $true
            }
            [System.IO.Directory]::Move($new, $Folder)
        }
        catch {
            $why = $_
            if (-not (Clear-EmptyFolder -Folder $new)) {
                "${Folder}: $new could not be removed."
            }
            if ($moved) {
                try {
                    [System.IO.Directory]::Move($kept, $Folder)
                    "${Folder}: the one from before is back."
                }
                catch {
                    "${Folder}: the one from before stays in $kept."
                }
            }
            throw $why
        }
        if ($there) {
            "${Folder}: what it held is now in $kept, which this account still cannot read."
        }
        "${Folder}: this account can read the dumps Windows writes here from now on."
    }
    finally {
        $hold.Dispose()
    }
}

# Every service's folder in turn: one that cannot be done is named, and stops no other.
function Grant-ServiceRead {
    param([System.Collections.IDictionary] $Folders, [string] $Account, [string] $Owner,
        [System.Collections.Generic.List[string]] $Failed)
    foreach ($folder in $Folders.Keys) {
        try {
            Grant-FolderRead -Folder $folder -Account $Account -Owner $Owner -Writers $Folders[$folder]
        }
        catch {
            "${folder}: NOT DONE: $($_.Exception.GetBaseException().Message)"
            $Failed.Add($folder)
        }
    }
}
"""
