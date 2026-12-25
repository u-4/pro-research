[CmdletBinding()]
param(
    [ValidateSet('plus','pro')][string]$CodexPlan,
    [ValidateSet('pro_ultra','plus_free')][string]$GeminiPlan,
    [ValidateSet('pro','max')][string]$ClaudePlan,
    [switch]$WithClaude, [switch]$AutoUpdate, [switch]$Update, [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
if ($Update -and $Uninstall) { throw 'Choose either -Update or -Uninstall.' }
if ($Update -and ($CodexPlan -or $GeminiPlan -or $ClaudePlan -or $WithClaude -or $AutoUpdate)) {
    throw 'Use -Update alone. Run without -Update to change plans or automatic updates.'
}
if (-not $env:LOCALAPPDATA) { throw 'LOCALAPPDATA is required.' }

function Read-Settings($Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if (!$item) { return [pscustomobject]@{} }
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Refusing link: $Path" }
    $data = [IO.File]::ReadAllText($Path) | ConvertFrom-Json
    if ($data -isnot [pscustomobject]) { throw "Expected a JSON object in $Path" }
    return $data
}

function Save-Settings($Path, $Data) {
    $tmp = "$Path.$([guid]::NewGuid()).tmp"
    try {
        [IO.File]::WriteAllText($tmp, ($Data | ConvertTo-Json -Depth 100), [Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($Path)) {
            [IO.File]::Replace($tmp, $Path, [NullString]::Value)
        } else { [IO.File]::Move($tmp, $Path) }
    } finally {
        if ([IO.File]::Exists($tmp)) { [IO.File]::Delete($tmp) }
    }
}

function Test-SkillJunction($Item) {
    return ($Item -and $Item.LinkType -eq 'Junction' -and
        ([string]$Item.Target).TrimEnd('\') -eq $skill.TrimEnd('\'))
}

$taskName = 'pro-research-auto-update'
$record = Join-Path $env:LOCALAPPDATA 'pro-research-installation.json'
$state = Read-Settings $record
$config = Join-Path $env:LOCALAPPDATA 'pro-research'
$source = $env:PRO_RESEARCH_REPO_URL
if (!$source) { $source = 'https://github.com/u-4/pro-research.git' }
$root = $env:PRO_RESEARCH_INSTALL_DIR
if (!$root) { $root = $state.root }
if (!$root -and (Test-Path -LiteralPath "$PSScriptRoot\.git") -and
    (Test-Path -LiteralPath "$PSScriptRoot\skills\pro-research\SKILL.md")) { $root = $PSScriptRoot }
if (!$root) { $root = Join-Path $env:LOCALAPPDATA 'pro-research-repo' }
$root = [IO.Path]::GetFullPath($root)
if ($state.root -and $state.root -ne $root) { throw 'Uninstall the previous registration first.' }
$skill = Join-Path $root 'skills\pro-research'
$targets = [ordered]@{
    gemini = "$HOME\.gemini\config\skills\pro-research"
    codex = "$HOME\.codex\skills\pro-research"
    agents = "$HOME\.agents\skills\pro-research"
    claude = "$HOME\.claude\skills\pro-research"
}

function Find-UpdateTask {
    Get-ScheduledTask -TaskPath '\' -ErrorAction Stop | Where-Object { $_.TaskName -eq $taskName }
}

function Test-ManagedTask($Task) {
    return ($Task -and $state.task -and $Task.Description -eq $state.task.description -and
        @($Task.Actions).Count -eq 1 -and $Task.Actions[0].Execute -eq $state.task.exe -and
        $Task.Actions[0].Arguments -ceq $state.task.arguments)
}

if ($Uninstall) {
    if (!$state.root) { return }
    if ($state.task) {
        $task = Find-UpdateTask
        if (Test-ManagedTask $task) {
            Unregister-ScheduledTask -TaskName $taskName -TaskPath '\' -Confirm:$false
        } elseif ($task) { Write-Warning 'Changed task preserved.' }
    }
    foreach ($key in $targets.Keys) {
        $item = Get-Item -LiteralPath $targets[$key] -Force -ErrorAction SilentlyContinue
        if ((Test-SkillJunction $item) -and $state.links.$key) {
            [IO.Directory]::Delete($targets[$key])
        } elseif ($item) { Write-Warning "Preserved: $($targets[$key])" }
    }
    [IO.File]::Delete($record)
    Write-Output 'Removed managed links and automatic updates. Files and settings retained.'
    return
}

$git = (Get-Command git -CommandType Application | Select-Object -First 1).Source
if ((Get-Item -LiteralPath $root -Force -ErrorAction SilentlyContinue).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The install directory must not be a link.'
}
if (Test-Path -LiteralPath "$root\.git") {
    $remote = & $git -C $root remote get-url origin
    if ($LASTEXITCODE -ne 0 -or ($remote -cne $source -and ($root -ne $PSScriptRoot -or $env:PRO_RESEARCH_REPO_URL))) {
        throw 'Wrong repository origin.'
    }
    if (!(Test-Path -LiteralPath "$skill\SKILL.md" -PathType Leaf)) { throw 'Not a pro-research checkout.' }
    & $git -C $root pull --ff-only
} elseif ($Update) {
    throw 'Install pro-research before updating.'
} else {
    & $git clone -- $source $root
}
if ($LASTEXITCODE -ne 0) { throw 'Git failed. Check the network and the working tree.' }
foreach ($path in @("$root\skills", $skill, "$skill\SKILL.md")) {
    if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Refusing skill link: $path"
    }
}
$header = [IO.File]::ReadAllText((Join-Path $skill 'SKILL.md'))
if ($header -cnotmatch '(?m)^name: pro-research\r?$' -or $header -cnotmatch '(?m)^  version: "([0-9.]+)"') {
    throw 'Unknown skill or version.'
}
Write-Output "pro-research v$($Matches[1])"
if ($Update) { return }
$python = 'py', 'python3', 'python' | Where-Object {
    try { & $_ -c 'import sys; sys.exit(sys.version_info < (3, 10))' *> $null; $LASTEXITCODE -eq 0 } catch { $false }
} | Select-Object -First 1
if (!$python) { Write-Warning 'Python 3.10 or later was not found. The skill needs it.' }
if ($CodexPlan -or $GeminiPlan -or $ClaudePlan) {
    [void][IO.Directory]::CreateDirectory($config)
    $models = Join-Path $config 'models.json'
    $data = Read-Settings $models
    if (!$data.PSObject.Properties['plans']) { $data | Add-Member plans ([pscustomobject]@{}) }
    if ($data.plans -isnot [pscustomobject]) { throw 'Invalid plans in models.json.' }
    foreach ($entry in @{codex=$CodexPlan; gemini=$GeminiPlan; claude=$ClaudePlan}.GetEnumerator()) {
        if ($entry.Value) { $data.plans | Add-Member -NotePropertyName $entry.Key -NotePropertyValue $entry.Value.ToLowerInvariant() -Force }
    }
    Save-Settings $models $data
}
if (!$state.root) {
    $state = [pscustomobject]@{root=$root; links=[pscustomobject]@{}}
    Save-Settings $record $state
}
foreach ($key in $targets.Keys) {
    if ($key -eq 'claude' -and !$WithClaude -and !(Test-Path -LiteralPath "$HOME\.claude" -PathType Container)) { continue }
    $link = $targets[$key]
    $item = Get-Item -LiteralPath $link -Force -ErrorAction SilentlyContinue
    if (Test-SkillJunction $item) { continue }
    if ($item) { Write-Warning "Skipped existing path: $link"; continue }
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $link))
    $junction = New-Item -ItemType Junction -Path $link -Target $skill
    if (!(Test-SkillJunction $junction)) { throw "Could not verify junction: $link" }
    $state.links | Add-Member -NotePropertyName $key -NotePropertyValue $junction.CreationTimeUtc.Ticks.ToString() -Force
    Save-Settings $record $state
    Write-Output "$link -> $skill"
}
if ($AutoUpdate) {
    $task = Find-UpdateTask
    if (Test-ManagedTask $task) { return }
    if ($task) { Write-Warning 'Existing update task preserved.'; return }
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $argsGit = '-c credential.interactive=false -C "' + $root + '" pull --ff-only --quiet'
    $action = New-ScheduledTaskAction -Execute $git -Argument $argsGit
    $triggers = @((New-ScheduledTaskTrigger -AtLogOn -User $user), (New-ScheduledTaskTrigger -Daily -At '09:15'))
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
    $description = "pro-research managed update $([guid]::NewGuid())"
    $state | Add-Member -NotePropertyName task -NotePropertyValue ([pscustomobject]@{
        description=$description; exe=$git; arguments=$argsGit
    }) -Force
    Save-Settings $record $state
    Register-ScheduledTask -TaskPath '\' -TaskName $taskName -Description $description -Action $action -Trigger $triggers -Principal $principal -Settings $settings | Out-Null
    if (!(Test-ManagedTask (Find-UpdateTask))) { throw 'Could not verify automatic updates.' }
}
