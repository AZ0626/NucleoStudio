# ==============================================================================
# NucleoStudio - scripts/build_release.ps1
# PyInstaller (--onedir)、最小構成 RNAstructure 同梱、ポータブル ZIP、
# および Inno Setup インストーラーを一括生成するスクリプト
# ==============================================================================

[CmdletBinding()]
param(
    [string]$Version = "",
    [switch]$Lite,
    [switch]$SkipSync
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

if ([string]::IsNullOrWhiteSpace($Version)) {
    $initPy = Get-Content (Join-Path $RepoRoot "core\__init__.py") -Raw -Encoding UTF8
    if ($initPy -match '__version__\s*=\s*["'']([^"'']+)["'']') {
        $Version = $Matches[1]
    } else {
        throw "core\__init__.py から __version__ を読み取れませんでした。"
    }
}
$Version = $Version.TrimStart("v", "V")

Write-Host "=== NucleoStudio リリースビルド開始 (v$Version) ===" -ForegroundColor Cyan

if (-not $SkipSync) {
    uv sync --group dev
    if ($LASTEXITCODE -ne 0) { throw "uv sync が失敗しました。" }
}

uv run python -m PyInstaller --clean --noconfirm main.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller が失敗しました。" }

$distAppDir = Join-Path $RepoRoot "dist\NucleoStudio"
if (-not (Test-Path (Join-Path $distAppDir "NucleoStudio.exe"))) {
    throw "PyInstaller の出力が見つかりません: $distAppDir\NucleoStudio.exe"
}

# 初回同梱版 (-Lite 無指定時): 使用する最小 10 ツール + data_tables を dist\NucleoStudio\bin\rnastructure へ配置
$srcRnaExe = Join-Path $RepoRoot "bin\rnastructure\exe"
$srcRnaDt  = Join-Path $RepoRoot "bin\rnastructure\data_tables"
$dstRnaDir = Join-Path $distAppDir "bin\rnastructure"
if (Test-Path $dstRnaDir) {
    Remove-Item $dstRnaDir -Recurse -Force
}

$bundledRna = $false
if ((-not $Lite) -and (Test-Path $srcRnaExe) -and (Test-Path $srcRnaDt)) {
    Write-Host "RNAstructure 最小構成 (使用ツール10本 + data_tables) を配置中..." -ForegroundColor Cyan
    $dstExe = Join-Path $dstRnaDir "exe"
    $dstDt  = Join-Path $dstRnaDir "data_tables"
    New-Item -ItemType Directory -Force -Path $dstExe | Out-Null

    $toolNames = @(
        "Fold", "bifold", "bipartition", "partition",
        "ProbKnot", "ProbabilityPlot", "ShapeKnots",
        "MaxExpect", "AllSub", "draw"
    )
    foreach ($tool in $toolNames) {
        $candidates = @(
            "$tool-smp.exe",
            "$tool.exe"
        )
        $copied = $false
        foreach ($cand in $candidates) {
            $srcPath = Join-Path $srcRnaExe $cand
            if (Test-Path $srcPath) {
                Copy-Item $srcPath -Destination $dstExe -Force
                $copied = $true
                break
            }
        }
        if (-not $copied) {
            Write-Warning "RNAstructure ツール '$tool' が見つからずスキップしました。"
        }
    }

    Copy-Item $srcRnaDt -Destination $dstDt -Recurse -Force
    $bundledRna = $true
    $rnaSizeMb = ((Get-ChildItem -Recurse $dstRnaDir -File | Measure-Object Length -Sum).Sum) / 1MB
    Write-Host ("RNAstructure 同梱完了: {0:N1} MB ({1})" -f $rnaSizeMb, $dstRnaDir) -ForegroundColor Green
} else {
    Write-Host "軽量版 (RNAstructure 非同梱) としてパッケージングします。" -ForegroundColor Yellow
}

$installerOutDir = Join-Path $RepoRoot "dist\installer"
New-Item -ItemType Directory -Force -Path $installerOutDir | Out-Null

# ポータブル ZIP 版作成
$zipSuffix = if ($bundledRna) { "win64" } else { "lite-win64" }
$zipPath = Join-Path $installerOutDir "NucleoStudio-Portable-v$Version-$zipSuffix.zip"
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
Compress-Archive -Path $distAppDir -DestinationPath $zipPath
Write-Host "ポータブル ZIP を生成しました: $zipPath" -ForegroundColor Green

# Inno Setup (ISCC.exe) 検索
$iscc = $null
$cmdIscc = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
if ($cmdIscc) {
    $iscc = $cmdIscc.Source
} else {
    $candidates = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles}\Inno Setup 6\ISCC.exe",
        "${env:LOCALAPPDATA}\Programs\Inno Setup 6\ISCC.exe"
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { $iscc = $c; break }
    }
}

if ($iscc) {
    $setupExe = Join-Path $installerOutDir "NucleoStudio-Setup-$Version.exe"
    $maxRetries = 3
    $isccSuccess = $false
    for ($attempt = 1; $attempt -le $maxRetries; $attempt++) {
        if (Test-Path $setupExe) {
            Remove-Item $setupExe -Force -ErrorAction SilentlyContinue
        }
        Write-Host ("Inno Setup でインストーラーを生成中 (試行 {0}/{1}: {2})..." -f $attempt, $maxRetries, $iscc) -ForegroundColor Cyan
        & $iscc "/DAppVersion=$Version" (Join-Path $RepoRoot "installer\NucleoStudio.iss")
        if ($LASTEXITCODE -eq 0) {
            $isccSuccess = $true
            break
        }
        if ($attempt -lt $maxRetries) {
            Write-Warning "ISCC.exe が終了コード $LASTEXITCODE で失敗しました。アンチウイルスやエクスプローラーのロック解除を待って 2 秒後に再試行します..."
            Start-Sleep -Seconds 2
        }
    }
    if (-not $isccSuccess) {
        throw "ISCC.exe が終了コード $LASTEXITCODE で失敗しました。dist\installer フォルダを開いているエクスプローラーを閉じるか、Windows Defender の除外フォルダへ '$installerOutDir' を追加してください。"
    }
    $setupMb = ((Get-Item $setupExe).Length) / 1MB
    Write-Host ("インストーラーを生成しました: {0} ({1:N1} MB)" -f $setupExe, $setupMb) -ForegroundColor Green
} else {
    Write-Warning "Inno Setup 6 (ISCC.exe) が見つかりませんでした。https://jrsoftware.org/isinfo.php から導入してください。"
}
