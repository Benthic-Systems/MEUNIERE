# Scan added lines for personal filesystem paths.
#
# Environment:
#   EVENT_NAME  pull_request, push or workflow_dispatch
#   BASE_SHA    pull-request base, push before-SHA, or empty for dispatch
#   HEAD_SHA    commit being checked
#
# Exits non-zero when a personal path is added. Placeholders such as
# C:\Users\<user> or /home/<user> are accepted.

$ErrorActionPreference = 'Stop'

$head = $env:HEAD_SHA
$base = $env:BASE_SHA
$eventName = $env:EVENT_NAME

if ($head -notmatch '^[0-9a-fA-F]{40}$') {
    throw 'Invalid head SHA.'
}

if ($eventName -eq 'pull_request') {
    if ($base -notmatch '^[0-9a-fA-F]{40}$') { throw 'Invalid base SHA.' }
    $base = git merge-base $base $head
    if ($LASTEXITCODE -ne 0 -or -not $base) { throw 'Cannot determine merge base.' }
} elseif ($eventName -eq 'workflow_dispatch') {
    $base = git rev-parse --verify "$head^" 2>$null
    if ($LASTEXITCODE -ne 0) { $base = $null }
}

if (-not $base -or $base -eq ('0' * 40)) {
    $base = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'
} elseif ($base -notmatch '^[0-9a-fA-F]{40}$') {
    throw 'Invalid base SHA.'
}

$diff = @(git diff --no-ext-diff --no-renames --unified=0 $base $head --)
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect the change range.' }

# Assemble the patterns from fragments so this script does not match itself.
$patterns = @(
    ('[A-Za-z]:' + '\\Users\\' + '(?![<{])[^\\/\s]+'),
    ('/' + 'home/' + '(?![<{])[^/\s]+'),
    ('/' + 'Users/' + '(?![<{])[^/\s]+')
)

$inHunk = $false
$hits = 0
foreach ($line in $diff) {
    if ($line -match '^diff --git ') { $inHunk = $false; continue }
    if ($line -match '^@@ ') { $inHunk = $true; continue }
    if ($inHunk -and $line.StartsWith('+')) {
        foreach ($pattern in $patterns) {
            if ($line -match $pattern) { $hits++; break }
        }
    }
}

if ($hits -gt 0) {
    throw "Personal paths were introduced on $hits changed line(s)."
}
Write-Host 'No personal paths introduced in changed lines.'
