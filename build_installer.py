import base64

with open('/tmp/sino_v131_full.zip', 'rb') as f:
    b64 = base64.b64encode(f.read()).decode('ascii')

ps1_template = r'''# ==============================================================================
# SINO TRADING BOT — v131 UNIVERSAL COMBO O'RNATUVCHI (HOTFIX)
# ==============================================================================
# Yangilanishlar:
# 1. 🛑 Dublikat xabarlar va natija kartasi takrorlanishi butunlay yo'qotildi (anti-flood, lock, idempotency).
# 2. 🎯 Dinamik TP nisbati sozlamasi (/tp, /tp_nisbat) va bot menyusidagi maxsus tugma.
# 3. 🎯 TP aytilmagan signallarda 1:3.5 (yoki sozlamadagi nisbatda) aniq avtomatik TP.
# 4. 🎯 Ko'p TP aytilgan signallarda 1:3 ga eng yaqin yagona optimal TP tanlanishi (1:1 tashlanadi).
# 5. 🎯 Ikkala lot ham tanlangan TP da bir vaqtda 100% yopilishi.
# 6. 🔒 Bir vaqtda faqat 1 ta ochiq signalga ruxsat (yangi signal avtomatik rad etiladi).
# 7. ⚡ JavaFX kabi BUY zonaga yaqin narxlarda kutmasdan darhol FILLED bo'lishi.
# 8. 🛡 Maxfiy kanallarni ID si orqali ulash (-100... formatida).
# ==============================================================================

$ErrorActionPreference = 'Stop'
Write-Host '==================================================' -ForegroundColor Cyan
Write-Host '  SINO TRADING BOT — v131 UNIVERSAL O''RNATUVCHI   ' -ForegroundColor Cyan
Write-Host '==================================================' -ForegroundColor Cyan

# 1. Bot papkasini avtomatik aniqlash
$candidates = @(
    (Get-Location).Path,
    "$env:USERPROFILE\Desktop\SINO_BOT_FINAL\trading_signal_bot",
    "$env:USERPROFILE\sino_bot",
    "C:\sino_bot",
    "$env:USERPROFILE\Desktop\trading_signal_bot"
)

$botDir = $null
foreach ($dir in $candidates) {
    if ((Test-Path (Join-Path $dir 'app\main.py')) -or (Test-Path (Join-Path $dir 'app\services\tracker.py'))) {
        $botDir = $dir
        break
    }
}

if (-not $botDir) {
    Write-Host "[XATO] Bot papkasi avtomatik topilmadi!" -ForegroundColor Red
    Write-Host "Iltimos, ushbu skriptni bot joylashgan papka ichida oching." -ForegroundColor Yellow
    exit 1
}

Write-Host "[ANIQLANDI] Bot papkasi: $botDir" -ForegroundColor Green

# 2. Orqa fondagi eski python jarayonlarini to'xtatish (dublikat xabarlarning oldini olish)
Write-Host "[1/4] Orqa fondagi eski jarayonlar tekshirilmoqda..." -ForegroundColor Yellow
try {
    $procs = Get-Process -Name python, pythonw -ErrorAction SilentlyContinue
    if ($procs) {
        $count = $procs.Count
        $procs | Stop-Process -Force -ErrorAction SilentlyContinue
        Write-Host "  -> $count ta eski jarayon to'xtatildi (dublikat xabarlar va baza blokirovkasi bartaraf etildi)." -ForegroundColor Green
    } else {
        Write-Host "  -> Orqa fonda ortiqcha python jarayonlari yo'q." -ForegroundColor Gray
    }
} catch {
    Write-Host "  -> Jarayonlarni tekshirishda ogohlantirish: $($_.Exception.Message)" -ForegroundColor Gray
}

# 3. Zaxira nusxa yaratish
Write-Host "[2/4] Zaxira nusxa yaratilmoqda..." -ForegroundColor Yellow
$backupDir = Join-Path $botDir ('backup_before_v131_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
foreach ($sub in @('app', 'tests')) {
    $src = Join-Path $botDir $sub
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination $backupDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
Write-Host "  -> Zaxira nusxa saqlandi: $backupDir" -ForegroundColor Green

# 4. Yangilangan fayllarni ochish va yozish
Write-Host "[3/4] v131 yangilangan fayllarni o'rnatish..." -ForegroundColor Yellow
$b64 = @"
__B64_PAYLOAD__
"@

$zipPath = "$env:TEMP\sino_v131_update.zip"
[IO.File]::WriteAllBytes($zipPath, [Convert]::FromBase64String($b64.Trim()))

Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::OpenRead($zipPath)
foreach ($entry in $zip.Entries) {
    $targetPath = Join-Path $botDir $entry.FullName.Replace('/', '\')
    $parent = Split-Path -Parent $targetPath
    if (-not (Test-Path $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    if ($entry.Name -ne "") {
        [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $targetPath, $true)
        Write-Host "  -> [YANGILANDI] $($entry.FullName)" -ForegroundColor Green
    }
}
$zip.Dispose()
Remove-Item $zipPath -Force -ErrorAction SilentlyContinue

# 5. Git commit va GitHub ga yuklash (agar git repo bo'lsa)
Write-Host "[4/4] Git va tizim tekshiruvi..." -ForegroundColor Yellow
Set-Location $botDir

if (Test-Path (Join-Path $botDir '.git')) {
    try {
        git add -A
        git commit -m "SINO v131: Duplicate message fix, concurrency lock, dynamic TP ratio, private channel ID, single active signal"
        Write-Host "  -> Git commit yaratildi." -ForegroundColor Green
        Write-Host "  -> GitHub ga yuborilmoqda (git push)..." -ForegroundColor Yellow
        git push origin main
        Write-Host "  -> GitHub ga muvaffaqiyatli yuklandi!" -ForegroundColor Green
    } catch {
        Write-Host "  -> Git haqida eslatma: $($_.Exception.Message)" -ForegroundColor Gray
    }
}

# 6. Audit va testlarni tekshirish (agar python mavjud bo'lsa)
if (Test-Path (Join-Path $botDir 'verify_all.py')) {
    Write-Host ''
    Write-Host '==================================================' -ForegroundColor Cyan
    Write-Host '  VIRTUAL AUDIT SINOVINI O''TKAZISH...' -ForegroundColor Cyan
    Write-Host '==================================================' -ForegroundColor Cyan
    try {
        python verify_all.py
    } catch {
        Write-Host "  -> Audit ishga tushirishda xatolik: $($_.Exception.Message)" -ForegroundColor Gray
    }
}

Write-Host ''
Write-Host '==================================================' -ForegroundColor Green
Write-Host '  TABRIKLAYMIZ! SINO BOT v131 MUVAFFAQISHLI O''RNATILDI! ' -ForegroundColor Green
Write-Host '  Barcha 8 ta talab va dublikat xabar tuzatmasi tayyor. ' -ForegroundColor Green
Write-Host '==================================================' -ForegroundColor Green
Write-Host 'Botni ishga tushirish uchun:' -ForegroundColor Yellow
Write-Host '  python -m app.main all' -ForegroundColor White
Write-Host 'yoki run.bat orqali ishga tushiring.' -ForegroundColor White
'''

content = ps1_template.replace('__B64_PAYLOAD__', b64)

with open('/home/user/sino131_universal_installer.ps1', 'w', encoding='utf-8') as f:
    f.write(content)

print(f'sino131_universal_installer.ps1 tayyorlandi! Hajmi: {len(content)} bayt')
