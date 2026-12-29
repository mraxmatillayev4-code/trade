$ErrorActionPreference = 'Stop';
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;
Write-Host '===========================================================' -ForegroundColor Cyan;
Write-Host '   SINO TRADING BOT - v208 YANGILANISH O''RNATILMOQDA...    ' -ForegroundColor Cyan;
Write-Host '===========================================================' -ForegroundColor Cyan;

$loc = (Get-Location).Path;
$BOT = '';

if(Test-Path (Join-Path $loc 'app\main.py')){
    $BOT = $loc;
} elseif(Test-Path (Join-Path $loc 'trade\app\main.py')){
    $BOT = Join-Path $loc 'trade';
} elseif(Test-Path (Join-Path $loc 'app')){
    $BOT = $loc;
} elseif(Test-Path (Join-Path $loc 'requirements.txt')){
    $BOT = $loc;
} else {
    $candidates = @(
        $loc,
        (Join-Path $loc 'trade'),
        (Join-Path $env:USERPROFILE 'Desktop\SINO_BOT_FINAL'),
        (Join-Path $env:USERPROFILE 'Desktop\SINO_BOT_FINAL\trade'),
        (Join-Path $env:USERPROFILE 'Desktop\trade'),
        (Join-Path $env:USERPROFILE 'Desktop\sino'),
        (Join-Path $env:USERPROFILE 'SINO_BOT_FINAL'),
        (Join-Path $env:USERPROFILE 'trade'),
        'C:\SINO_BOT_FINAL',
        'C:\trade',
        'D:\SINO_BOT_FINAL',
        'D:\trade'
    );
    foreach($c in $candidates){
        if((Test-Path (Join-Path $c 'app\main.py')) -or (Test-Path (Join-Path $c 'app'))){
            $BOT = $c;
            break;
        }
    };
    if(!$BOT){
        $BOT = $loc;
    }
};

Write-Host "[OK] Bot papkasi aniqlandi: $BOT" -ForegroundColor Green;

$ZIP = Join-Path $BOT 'v208_patch.zip';
$B64_FILE = Join-Path $BOT 'v208_patch.b64';

Write-Host '[1/3] Patch paketi yuklab olinmoqda...' -ForegroundColor Cyan;
curl.exe -s --resolve dpaste.org:443:104.20.36.119 https://dpaste.org/UO5Vr/raw -o $B64_FILE;
if(!(Test-Path $B64_FILE) -or (Get-Item $B64_FILE).Length -lt 1000){
    Write-Host '[XATO] Paket yuklanmadi!' -ForegroundColor Red; exit 1
};

$b64 = [System.IO.File]::ReadAllText($B64_FILE).Trim();
$bytes = [System.Convert]::FromBase64String($b64);
[System.IO.File]::WriteAllBytes($ZIP, $bytes);
Remove-Item $B64_FILE -Force -ErrorAction SilentlyContinue;
Write-Host '[OK] Patch paketi muvaffaqiyatli qabul qilindi' -ForegroundColor Green;

Write-Host '[2/3] Barcha 52 ta fayl yangilanmoqda...' -ForegroundColor Cyan;
$extracted = $false;
try {
    Expand-Archive -Path $ZIP -DestinationPath $BOT -Force;
    $extracted = $true;
} catch {
    try {
        Add-Type -AssemblyName System.IO.Compression.FileSystem;
        $archive = [System.IO.Compression.ZipFile]::OpenRead($ZIP);
        foreach($entry in $archive.Entries){
            if([string]::IsNullOrEmpty($entry.Name)){ continue };
            $rel = $entry.FullName -replace '/', '\';
            $target = Join-Path $BOT $rel;
            $dir = Split-Path $target;
            if(!(Test-Path $dir)){ New-Item -ItemType Directory -Path $dir -Force | Out-Null };
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
        };
        $archive.Dispose();
        $extracted = $true;
    } catch {
        Write-Host ('Zip xatosi: ' + $_) -ForegroundColor Yellow;
    }
};

Remove-Item $ZIP -Force -ErrorAction SilentlyContinue;
if(!$extracted){ Write-Host '[XATO] Zip arxiv ochilmadi!' -ForegroundColor Red; exit 1 };
Write-Host '[OK] Barcha 52 ta fayllar muvaffaqiyatli v208 ga yangilandi!' -ForegroundColor Green;

Write-Host '[3/3] Renderga avto-deploy jo''natilmoqda...' -ForegroundColor Cyan;
$pushed = $false;
if(Test-Path (Join-Path $BOT '.git')){
    try {
        Push-Location $BOT;
        git add -A;
        git -c user.name='mraxmatillayev4-code' -c user.email='mraxmatillayev4@gmail.com' commit -m 'SINO v208: Real Exness MT5 deals AI integratsiyasi, dinamik TP pips va signallar monitoringi toliq yangilandi';
        git push origin main;
        if($LASTEXITCODE -eq 0){ $pushed = $true; Write-Host '[OK] GitHubga push qilindi (origin main)!' -ForegroundColor Green };
        Pop-Location
    } catch { Pop-Location }
};
if(!$pushed){
    try {
        $stage = Join-Path $env:USERPROFILE 'Desktop\sino_gh_push';
        if(Test-Path $stage){ Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue };
        New-Item -ItemType Directory -Path $stage -Force | Out-Null;
        $xd = @('.git', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.venv', 'venv', 'env', '.idea', '.vscode', 'node_modules');
        $xf = @('.env', 'sino_deploy.ps1', 'sino_install.ps1', 'install.ps1', '*.pyc', '*.pyo', '*.db', '*.sqlite3', '*.sqlite', '*.log', '*.session', '*.session-journal');
        robocopy $BOT $stage /E /XD $xd /XF $xf /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null;
        Get-ChildItem -Path $stage -Recurse -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq '.env' } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue;
        Push-Location $stage;
        git init -q;
        git add -A;
        git -c user.name='mraxmatillayev4-code' -c user.email='mraxmatillayev4@gmail.com' commit -q -m 'SINO v208: Real Exness MT5 deals AI integratsiyasi, dinamik TP pips va signallar monitoringi toliq yangilandi';
        $hasOrigin = (git remote 2>$null) | Where-Object { $_ -eq 'origin' };
        if($hasOrigin){ git remote remove origin };
        git remote add origin https://github.com/mraxmatillayev4-code/trade.git;
        git push origin HEAD:main --force;
        if($LASTEXITCODE -eq 0){ $pushed = $true; Write-Host '[OK] GitHubga muvaffaqiyatli push qilindi (origin main)!' -ForegroundColor Green };
        Pop-Location
    } catch { Write-Host ('Git ogohlantirish: ' + $_) -ForegroundColor Yellow }
};
if($pushed){
    Write-Host '===========================================================' -ForegroundColor Green;
    Write-Host '   RENDERGA DEPLOY MUVAFAQIYATLI YUBORILDI!                 ' -ForegroundColor Green;
    Write-Host '   Render avtomatik tarzda v208 ni ishga tushiradi.        ' -ForegroundColor Green;
    Write-Host '===========================================================' -ForegroundColor Green;
} else {
    Write-Host '[INFO] Botingizni qayta ishga tushiring: python -m app.main' -ForegroundColor Yellow;
};
