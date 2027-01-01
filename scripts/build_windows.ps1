[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$OutputDirectory = 'build/candidate',
    [string]$PythonExecutable = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ExpectedProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..')).TrimEnd('\', '/')
$ResolvedProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot -ErrorAction Stop).ProviderPath.TrimEnd('\', '/')
if (-not [string]::Equals($ResolvedProjectRoot, $ExpectedProjectRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'ProjectRoot must identify the workspace containing this build script.'
}

if ([System.IO.Path]::IsPathRooted($OutputDirectory)) {
    $ResolvedOutputDirectory = [System.IO.Path]::GetFullPath($OutputDirectory).TrimEnd('\', '/')
} else {
    $ResolvedOutputDirectory = [System.IO.Path]::GetFullPath((Join-Path $ResolvedProjectRoot $OutputDirectory)).TrimEnd('\', '/')
}
$WorkspacePrefix = $ResolvedProjectRoot + [System.IO.Path]::DirectorySeparatorChar
if (-not $ResolvedOutputDirectory.StartsWith($WorkspacePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Stage a build inside the source checkout.'
}
function Assert-OutputPath {
    $Path = $ResolvedOutputDirectory
    while ($Path -ne $ResolvedProjectRoot) {
        if (Test-Path -LiteralPath $Path) {
            $Item = Get-Item -LiteralPath $Path -Force
            if (-not $Item.PSIsContainer -or $Item.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
                throw "Unexpected directory or reparse point: $Path"
            }
        }
        $Path = Split-Path -Parent $Path
    }
}
Assert-OutputPath

$ProjectPython = if ($PythonExecutable) {
    (Resolve-Path -LiteralPath $PythonExecutable -ErrorAction Stop).ProviderPath
} else {
    Join-Path $ResolvedProjectRoot '.venv\Scripts\python.exe'
}
$SpecificationPath = Join-Path $ResolvedProjectRoot 'CoastalFusion.spec'
$EntryPointPath = Join-Path $ResolvedProjectRoot 'main.py'
$InventoryPath = Join-Path $ResolvedProjectRoot 'packaging-data.json'
$VersionHelperPath = Join-Path $ResolvedProjectRoot 'scripts\version_support.py'
$IconPath = Join-Path $ResolvedProjectRoot 'assets\app.ico'
foreach ($RequiredFile in @($ProjectPython, $SpecificationPath, $EntryPointPath, $InventoryPath, $VersionHelperPath, $IconPath)) {
    if (-not (Test-Path -LiteralPath $RequiredFile -PathType Leaf)) {
        throw "Required project file is missing: $RequiredFile"
    }
}
$IdentityOutput = & $ProjectPython -B $VersionHelperPath --project-root $ResolvedProjectRoot --provenance
if ($LASTEXITCODE -ne 0) {
    throw 'The application version could not be read from its source.'
}
$Identity = $IdentityOutput | ConvertFrom-Json
$Inventory = Get-Content -LiteralPath $InventoryPath -Raw | ConvertFrom-Json
if ($Inventory.format -ne 'coastal-fusion-packaging-v2') {
    throw 'Unsupported packaging inventory.'
}
function Get-ContainedPath([string]$Base, [string]$Relative) {
    if ([System.IO.Path]::IsPathRooted($Relative)) {
        throw "Packaging paths must be relative: $Relative"
    }
    $Full = [System.IO.Path]::GetFullPath((Join-Path $Base $Relative))
    $Prefix = $Base.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
    if (-not $Full.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Packaging path escapes its parent: $Relative"
    }
    return $Full
}
foreach ($Entry in $Inventory.internal_files) {
    $SourcePath = Get-ContainedPath $ResolvedProjectRoot $Entry.source
    Get-ContainedPath $ResolvedProjectRoot $Entry.target | Out-Null
    if (-not (Test-Path -LiteralPath $SourcePath -PathType Leaf)) {
        throw "Required packaging data is missing: $SourcePath"
    }
}
foreach ($Resource in $Inventory.workspace_resources) {
    $ResourcePath = Get-ContainedPath $ResolvedProjectRoot $Resource
    if (-not (Test-Path -LiteralPath $ResourcePath -PathType Leaf)) {
        throw "Shared workspace resource is missing: $ResourcePath"
    }
}
$NoticeSource = Get-ContainedPath $ResolvedProjectRoot $Inventory.root_notice
if (-not (Test-Path -LiteralPath $NoticeSource -PathType Leaf)) {
    throw 'The third-party notice is missing.'
}

$BundleDirectory = Join-Path $ResolvedOutputDirectory $Identity.version_directory
foreach ($ProtectedDistribution in $Inventory.protected_distributions) {
    $ProtectedPath = Get-ContainedPath $ResolvedProjectRoot $ProtectedDistribution
    $ProtectedPrefix = $ProtectedPath + [System.IO.Path]::DirectorySeparatorChar
    foreach ($CandidatePath in @($ResolvedOutputDirectory.TrimEnd('\', '/'), $BundleDirectory)) {
        if ([string]::Equals($CandidatePath, $ProtectedPath, [System.StringComparison]::OrdinalIgnoreCase) -or
            $CandidatePath.StartsWith($ProtectedPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw 'The destination is a protected distribution.'
        }
    }
}
if (Test-Path -LiteralPath $BundleDirectory) {
    throw 'A staged bundle already exists at the destination. Choose a new -OutputDirectory.'
}
function Assert-LocalTree([string]$Path, [string]$Parent) {
    $Resolved = (Resolve-Path -LiteralPath $Path -ErrorAction Stop).ProviderPath
    $Directory = Get-Item -LiteralPath $Resolved -Force
    if ($Path -ne $Resolved -or (Split-Path -Parent $Resolved) -ne $Parent -or
        -not $Directory.PSIsContainer -or $Directory.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint) -or
        @(Get-ChildItem -LiteralPath $Resolved -Recurse -Force |
            Where-Object { $_.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint) }).Count) {
        throw "Unexpected directory or reparse point: $Path"
    }
}
$BuildRoot = Join-Path $ResolvedProjectRoot 'build'
[System.IO.Directory]::CreateDirectory($BuildRoot) | Out-Null
if ((Get-Item -LiteralPath $BuildRoot).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
    throw 'The project build directory must be a local directory.'
}
$BuildWorkDirectory = Join-Path $BuildRoot ('pyinstaller-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $BuildWorkDirectory -ErrorAction Stop | Out-Null
$Stage = Join-Path $BuildWorkDirectory 'dist'
$StagedBundle = Join-Path $Stage $Identity.version_directory
$CompleteStage = $false

$PreviousGraphBinding = [Environment]::GetEnvironmentVariable('PYQTGRAPH_QT_LIB', 'Process')
$PreviousQtApi = [Environment]::GetEnvironmentVariable('QT_API', 'Process')
$PreviousMatplotlibBackend = [Environment]::GetEnvironmentVariable('MPLBACKEND', 'Process')
$PreviousMatplotlibCache = [Environment]::GetEnvironmentVariable('MPLCONFIGDIR', 'Process')
$PreviousPyInstallerCache = [Environment]::GetEnvironmentVariable('PYINSTALLER_CONFIG_DIR', 'Process')
$PreviousBuildPath = [Environment]::GetEnvironmentVariable('PATH', 'Process')
try {
    $env:PYQTGRAPH_QT_LIB = 'PySide6'
    $env:QT_API = 'pyside6'
    $env:MPLBACKEND = 'Agg'
    $env:MPLCONFIGDIR = Join-Path $BuildWorkDirectory 'matplotlib'
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $BuildWorkDirectory 'cache'
    # PyInstaller resolves native dependencies through PATH. Keep unrelated PDF,
    # media and developer-tool runtimes out of the application bundle.
    $env:PATH = (Split-Path -Parent $ProjectPython) + ';' + $env:SystemRoot + '\System32;' + $env:SystemRoot
    Push-Location -LiteralPath $ResolvedProjectRoot
    try {
        & $ProjectPython -B -m PyInstaller --distpath $Stage --workpath (Join-Path $BuildWorkDirectory 'work') $SpecificationPath
        if ($LASTEXITCODE -ne 0) {
            throw "PyInstaller failed with exit code $LASTEXITCODE."
        }
    } finally {
        Pop-Location
    }
    $StagedApplication = Join-Path $StagedBundle 'CoastalFusion.exe'
    if (-not (Test-Path -LiteralPath $StagedApplication -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $StagedBundle '_internal') -PathType Container)) {
        throw 'PyInstaller failed to produce the complete expected bundle.'
    }
    $FinalIdentityOutput = & $ProjectPython -B $VersionHelperPath --project-root $ResolvedProjectRoot --provenance
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not verify the build inputs.'
    }
    $FinalIdentity = $FinalIdentityOutput | ConvertFrom-Json
    if ($FinalIdentity.source_sha256 -ne $Identity.source_sha256) {
        throw 'The source files changed during packaging. Build again from the final source.'
    }
    Copy-Item -LiteralPath $NoticeSource -Destination $StagedBundle -ErrorAction Stop
    $ExecutableHash = (Get-FileHash -LiteralPath $StagedApplication -Algorithm SHA256).Hash.ToLowerInvariant()
    $BuildInfo = [ordered]@{
        format = 'coastal-fusion-build-v1'
        version = $Identity.version
        version_source = $Identity.version_source
        windows_version = @($Identity.windows_version)
        prerelease = $Identity.prerelease
        distribution_name = $Identity.distribution_name
        version_directory = $Identity.version_directory
        build_id = $Identity.version + '-' + $Identity.source_sha256.Substring(0, 12) + '-' + $ExecutableHash.Substring(0, 12)
        built_utc = [DateTime]::UtcNow.ToString('o')
        source_sha256 = $Identity.source_sha256
        git_head = $Identity.git_head
        python = $Identity.python
        packages = $Identity.packages
        executable_sha256 = $ExecutableHash
    }
    $BuildInfoPath = Join-Path $StagedBundle 'build-info.json'
    [System.IO.File]::WriteAllText($BuildInfoPath, ($BuildInfo | ConvertTo-Json -Depth 6) + [Environment]::NewLine,
        [System.Text.UTF8Encoding]::new($false))
    Assert-LocalTree $StagedBundle $Stage
    $CompleteStage = $true

    Assert-OutputPath
    [IO.Directory]::CreateDirectory($ResolvedOutputDirectory) | Out-Null
    if (Test-Path -LiteralPath $BundleDirectory) {
        throw 'The staging destination appeared during compilation.'
    }
    [IO.Directory]::Move($StagedBundle, $BundleDirectory)
} finally {
    [Environment]::SetEnvironmentVariable('PYQTGRAPH_QT_LIB', $PreviousGraphBinding, 'Process')
    [Environment]::SetEnvironmentVariable('QT_API', $PreviousQtApi, 'Process')
    [Environment]::SetEnvironmentVariable('MPLBACKEND', $PreviousMatplotlibBackend, 'Process')
    [Environment]::SetEnvironmentVariable('MPLCONFIGDIR', $PreviousMatplotlibCache, 'Process')
    [Environment]::SetEnvironmentVariable('PYINSTALLER_CONFIG_DIR', $PreviousPyInstallerCache, 'Process')
    [Environment]::SetEnvironmentVariable('PATH', $PreviousBuildPath, 'Process')
    if ($CompleteStage -and (Test-Path -LiteralPath $StagedBundle)) {
        Write-Warning "The complete verified build remains available at $StagedBundle."
    } else {
        Assert-LocalTree $BuildWorkDirectory $BuildRoot
        Remove-Item -LiteralPath $BuildWorkDirectory -Recurse -Force
    }
}

$ApplicationPath = Join-Path $BundleDirectory 'CoastalFusion.exe'
Write-Host ("Application version: " + $Identity.version)
Write-Host "Application ready: $ApplicationPath"
Write-Host 'Keep CoastalFusion.exe and _internal together. The bundle includes examples, profiles and offline maps.'
Write-Host 'User data is stored in CoastalFusion-data beside the executable.'
