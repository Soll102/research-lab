# Synthetic PowerShell build checks; never runs Python, pip or a packager.
param(
    [string]$ResultPath,
    [string]$BuildScriptPath = (Join-Path $PSScriptRoot "..\build_exe.ps1"),
    [switch]$ArchiveOnly
)

$ErrorActionPreference = "Stop"
$sourcePath = [System.IO.Path]::GetFullPath($BuildScriptPath)
$source = [System.IO.File]::ReadAllText($sourcePath)
$parseTokens = $null
$parseErrors = $null
$tree = [System.Management.Automation.Language.Parser]::ParseInput($source, [ref]$parseTokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw "Build script has PowerShell parse errors: $parseErrors" }
$install = @($tree.FindAll({ param($node)
    $node -is [System.Management.Automation.Language.CommandAst] -and
    $node.Extent.Text.StartsWith('& $buildPython -m pip install')
}, $true))
if ($install.Count -ne 1) { throw "Cannot locate the single dependency-install boundary." }
$start = $source.IndexOf('$ErrorActionPreference =')
if ($start -lt 0) { throw "Cannot locate the build preflight boundary." }
$prefix = $source.Substring($start, $install[0].Extent.StartOffset - $start)
# Installation is inside the managed-environment branch. Close that reviewed
# branch in the selected prefix while excluding pip and every later operation.
$environmentBranch = @($tree.FindAll({ param($node)
    $node -is [System.Management.Automation.Language.IfStatementAst] -and
    $node.Clauses[0].Item1.Extent.Text -ceq '$UseInstalledPython'
}, $true))
if ($environmentBranch.Count -ne 1 -or
    $install[0].Extent.StartOffset -lt $environmentBranch[0].ElseClause.Extent.StartOffset -or
    $install[0].Extent.EndOffset -gt $environmentBranch[0].ElseClause.Extent.EndOffset) {
    throw 'Cannot locate the bounded managed-environment installation branch.'
}
$prefix += [Environment]::NewLine + '}'
$prefixTree = [System.Management.Automation.Language.Parser]::ParseInput($prefix, [ref]$parseTokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw "Cannot parse the bounded build preflight." }
# Only reviewed commands can occur in the extracted pre-install prefix. Dynamic
# calls resolve to the strict in-process doubles below, never an executable.
$allowedCommands = @('Set-Location', 'Get-Command', 'Join-Path', 'Test-Path',
    'ForEach-Object', 'Get-BuildPythonInfo', 'ConvertFrom-Json')
foreach ($command in $prefixTree.FindAll({ param($node)
    $node -is [System.Management.Automation.Language.CommandAst]
}, $true)) {
    $name = $command.GetCommandName()
    if ($name) {
        if ($name -notin $allowedCommands) { throw "Unreviewed command in synthetic prefix: $name" }
    } elseif ($command.CommandElements[0].Extent.Text -notin @('$bootstrapPython', '$buildPython', '$Executable')) {
        throw "Unreviewed dynamic command in synthetic prefix."
    }
}
$archiveStart = $source.IndexOf('$archiveCheck = ')
$archiveEnd = $source.IndexOf('$manifest = ', $archiveStart)
if ($archiveStart -lt 0 -or $archiveEnd -lt $archiveStart) { throw 'Cannot locate the archive-check boundary.' }
$archiveSource = $source.Substring($archiveStart, $archiveEnd - $archiveStart)
$archiveTree = [System.Management.Automation.Language.Parser]::ParseInput($archiveSource, [ref]$parseTokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw 'Cannot parse the archive-check boundary.' }
$archiveCommands = @($archiveTree.FindAll({ param($node)
    $node -is [System.Management.Automation.Language.CommandAst]
}, $true))
if ($archiveCommands.Count -ne 1 -or
    $archiveCommands[0].Extent.Text -cne '& $buildPython -I -B -c $archiveCheck $taskExecutable' -or
    @($archiveTree.FindAll({ param($node)
        $node -is [System.Management.Automation.Language.InvokeMemberExpressionAst]
    }, $true)).Count) { throw 'Unreviewed archive-check command or member invocation.' }
$archiveCode = [scriptblock]::Create($archiveSource)
$preflightCode = [scriptblock]::Create($prefix)
$cases = [System.Collections.Generic.List[object]]::new()
$observedCalls = [System.Collections.Generic.List[object]]::new()

function Invoke-SyntheticPreflight {
    param($Bootstrap, $Build, [switch]$VerifyBoundary)
    $calls = [System.Collections.Generic.List[object]]::new()
    $boundary = @{ expected_denials = 0; unexpected_attempts = 0 }
    function Deny-SyntheticCommand {
        $boundary.unexpected_attempts += 1
        throw 'Synthetic command boundary denied an unapproved operation.'
    }
    # These local functions shadow every filesystem/command discovery operation
    # in the prefix. The existing environment is always synthetic and present.
    function Set-Location { param($LiteralPath) }
    function Get-Command { param($Name, $ErrorAction)
        if ($Name -cne 'python') { Deny-SyntheticCommand }
        [pscustomobject]@{ Source = 'Invoke-SyntheticBootstrapPython' }
    }
    function Join-Path { param($Path, $ChildPath)
        if ($ChildPath -ceq 'Scripts\python.exe') { return 'Invoke-SyntheticBuildPython' }
        return [System.IO.Path]::Combine([string]$Path, [string]$ChildPath)
    }
    function Test-Path { param($LiteralPath)
        if ($LiteralPath -cne 'Invoke-SyntheticBuildPython') { Deny-SyntheticCommand }
        return $true
    }
    function Invoke-SyntheticBootstrapPython {
        if ($args -contains '--root') {
            if ($args.Count -ne 5 -or $args[0] -cne '-I' -or $args[1] -cne '-B' -or
                -not $args[2].EndsWith('tools\check_release_inputs.py') -or $args[3] -cne '--root') {
                Deny-SyntheticCommand
            }
            $calls.Add([pscustomobject]@{ command = 'source-preflight'; isolated = $true })
            $global:LASTEXITCODE = 0
            return
        }
        if ($args.Count -notin @(2, 4) -or $args -notcontains '-c') {
            Deny-SyntheticCommand
        }
        $isolated = $args.Count -eq 4 -and $args[0] -ceq '-I' -and $args[1] -ceq '-B'
        $calls.Add([pscustomobject]@{ command = 'bootstrap-identity'; isolated = $isolated })
        $global:LASTEXITCODE = 0
        if ($args[-1].Contains('json.dumps')) { return ($Bootstrap | ConvertTo-Json -Compress) }
        return ($Bootstrap.version -join '.')
    }
    function Invoke-SyntheticBuildPython {
        if ($args.Count -ne 4 -or $args[0] -cne '-I' -or $args[1] -cne '-B' -or
            $args[2] -cne '-c' -or -not $args[3].Contains('json.dumps')) {
            Deny-SyntheticCommand
        }
        $calls.Add([pscustomobject]@{ command = 'build-identity'; isolated = $true })
        $global:LASTEXITCODE = 0
        if ($Build -is [string]) { return $Build }
        return ($Build | ConvertTo-Json -Compress)
    }
    if ($VerifyBoundary) {
        foreach ($probe in @(
            { Invoke-SyntheticBootstrapPython -m venv 'never-create' },
            { Invoke-SyntheticBuildPython -m pip install 'never-install' },
            { Test-Path -LiteralPath 'nonexistent-synthetic-unapproved-target' },
            { Get-Command -Name 'never-launch' }
        )) {
            $prior = $boundary.unexpected_attempts
            $denied = $false
            try { & $probe } catch {
                $denied = $_.Exception.Message -ceq 'Synthetic command boundary denied an unapproved operation.'
            }
            if (-not $denied -or $boundary.unexpected_attempts -ne ($prior + 1)) {
                throw 'Synthetic command boundary self-check failed.'
            }
            $boundary.unexpected_attempts -= 1  # Remove this expected increment only.
            $boundary.expected_denials += 1
        }
    }
    $accepted = $true
    $diagnostic = ''
    try { & $preflightCode } catch { $accepted = $false; $diagnostic = $_.Exception.Message }
    foreach ($call in $calls) { $observedCalls.Add($call) }
    return [pscustomobject]@{ accepted = $accepted; diagnostic = $diagnostic; calls = @($calls.ToArray()); boundary = $boundary }
}

$current = @{ version = @(3, 11); platform = 'win-amd64' }
$newer = @{ version = @(3, 12); platform = 'win-amd64' }
$older = @{ version = @(3, 10); platform = 'win-amd64' }
$win32 = @{ version = @(3, 11); platform = 'win32' }
$arm64 = @{ version = @(3, 11); platform = 'win-arm64' }
$identityCases = @(
    @{ name = 'matching-311'; bootstrap = $current; build = $current; accept = $true },
    @{ name = 'matching-newer-policy'; bootstrap = $newer; build = $newer; accept = $true },
    @{ name = 'unsupported-bootstrap'; bootstrap = $older; build = $older; accept = $false; diagnostic = '3.11' },
    @{ name = 'stale-build-python'; bootstrap = $current; build = $older; accept = $false; diagnostic = '3.11' },
    @{ name = 'different-build-python'; bootstrap = $current; build = $newer; accept = $false; diagnostic = 'differs' },
    @{ name = 'win32-bootstrap'; bootstrap = $win32; build = $win32; accept = $false; diagnostic = 'x64' },
    @{ name = 'win32-build'; bootstrap = $current; build = $win32; accept = $false; diagnostic = 'x64' },
    @{ name = 'arm64-bootstrap'; bootstrap = $arm64; build = $arm64; accept = $false; diagnostic = 'x64' },
    @{ name = 'malformed-build-identity'; bootstrap = $current; build = 'invalid synthetic JSON'; accept = $false; diagnostic = 'identity' }
)
if (-not $ArchiveOnly) {
foreach ($case in $identityCases) {
    $actual = Invoke-SyntheticPreflight $case.bootstrap $case.build -VerifyBoundary:($case.name -eq 'matching-311')
    $passed = $actual.accepted -eq $case.accept
    $passed = $passed -and $actual.boundary.unexpected_attempts -eq 0
    if (-not $case.accept) { $passed = $passed -and $actual.diagnostic.Contains($case.diagnostic) }
    if ($case.accept) {
        $passed = $passed -and @($actual.calls | Where-Object { $_.command -eq 'build-identity' }).Count -eq 1
    }
    $cases.Add([pscustomobject]@{ name = $case.name; passed = [bool]$passed; expected_accept = $case.accept; actual = $actual })
}
$isolatedProbes = @($observedCalls | Where-Object { $_.command -eq 'bootstrap-identity' })
$cases.Add([pscustomobject]@{ name = 'bootstrap-identity-is-isolated'; passed = -not ($isolatedProbes | Where-Object { -not $_.isolated }) })
}

# Module-name/type/section cases run in the guarded Python boundary selection.
# Here only the actual isolated launch and native-error propagation are tested.
$archiveCases = @(
    @{ name = 'isolated-reader-launch'; code = 0; accept = $true },
    @{ name = 'reader-native-error'; code = 72; accept = $false },
    @{ name = 'reader-launch-error'; code = 0; launchError = $true; accept = $false }
)
function Invoke-SyntheticArchiveCheck {
    param($Spec)
    $buildPython = 'Invoke-SyntheticArchivePython'
    $taskExecutable = 'R:\synthetic-artifact\Research Lab.exe'
    $trace = [System.Collections.Generic.List[object]]::new()
    $guard = @{ expected_denials = 0; unexpected_attempts = 0 }
    function Invoke-SyntheticArchivePython {
        if ($args.Count -ne 5 -or $args[0] -cne '-I' -or $args[1] -cne '-B' -or
            $args[2] -cne '-c' -or $args[3] -cne $archiveCheck -or $args[4] -cne $taskExecutable) {
            $guard.unexpected_attempts += 1
            throw 'SYNTHETIC_ARCHIVE_COMMAND_DENIED'
        }
        $trace.Add([pscustomobject]@{ isolated = $true; artifact = $args[4]; payload = 'actual inline archive inspection' })
        if ($Spec.launchError) { throw 'Synthetic archive reader launch error.' }
        $global:LASTEXITCODE = $Spec.code
    }
    # This direct function call must deny before any executable or target access.
    $denied = $false
    try { Invoke-SyntheticArchivePython -m pip install 'never-install' } catch {
        $denied = $_.Exception.Message -ceq 'SYNTHETIC_ARCHIVE_COMMAND_DENIED'
    }
    if (-not $denied -or $guard.unexpected_attempts -ne 1) { throw 'Archive command self-check failed.' }
    $guard.unexpected_attempts -= 1
    $guard.expected_denials += 1
    $accepted = $true
    $diagnostic = ''
    try { & $archiveCode } catch { $accepted = $false; $diagnostic = $_.Exception.Message }
    return [pscustomobject]@{ accepted = $accepted; diagnostic = $diagnostic; boundary = $guard; trace = $trace.ToArray() }
}
foreach ($case in $archiveCases) {
    $actual = Invoke-SyntheticArchiveCheck $case
    $passed = $actual.accepted -eq $case.accept -and $actual.trace.Count -eq 1 -and $actual.boundary.unexpected_attempts -eq 0
    if ($case.code) { $passed = $passed -and $actual.diagnostic.Contains('(' + $case.code + ')') }
    if ($case.launchError) { $passed = $passed -and $actual.diagnostic.Contains('launch error') }
    $cases.Add([pscustomobject]@{ name = $case.name; passed = [bool]$passed; expected_accept = $case.accept; actual = $actual })
}
$failed = @($cases | Where-Object { -not $_.passed })
$expectedDenials = ($cases | Where-Object { $_.actual -and $_.actual.boundary } |
    ForEach-Object { $_.actual.boundary.expected_denials } | Measure-Object -Sum).Sum
$unexpectedAttempts = ($cases | Where-Object { $_.actual -and $_.actual.boundary } |
    ForEach-Object { $_.actual.boundary.unexpected_attempts } | Measure-Object -Sum).Sum
$record = [ordered]@{
    execution = 'actual selected pre-install prefix/archive-check launch; in-process PowerShell command doubles; no native children'
    unique_cases = $cases.Count; passed = $cases.Count - $failed.Count; failed = $failed.Count
    cases = $cases.ToArray(); intercepted_calls = $observedCalls.ToArray()
    real_python_invocations = 0; installation_invocations = 0; packaging_invocations = 0
    owner_target_filesystem_calls = 0; harness_exit_code = [int]($failed.Count -gt 0)
    guard_self_checks_passed = $expectedDenials; expected_probe_denials = $expectedDenials
    unexpected_boundary_attempts = $unexpectedAttempts
}
$json = $record | ConvertTo-Json -Depth 12
if ($ResultPath) {
    if ([System.IO.File]::Exists($ResultPath)) { throw "Refusing to overwrite an existing result." }
    [System.IO.File]::WriteAllText($ResultPath, $json + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
}
Write-Output ([pscustomobject]$record | Select-Object unique_cases, passed, failed, harness_exit_code | ConvertTo-Json -Compress)
exit $record.harness_exit_code
