import os
import io
import zipfile
import base64
import urllib.request
import urllib.parse

BASE_DIR = "/home/user/trade"

files_to_zip = [
    "requirements.txt",
    "app/bot/handlers/__init__.py",
    "app/bot/handlers/admin_panel.py",
    "app/bot/handlers/broker.py",
    "app/bot/handlers/channels.py",
    "app/bot/handlers/common.py",
    "app/bot/handlers/dbadmin.py",
    "app/bot/handlers/paper.py",
    "app/bot/handlers/reports.py",
    "app/bot/handlers/settings.py",
    "app/bot/handlers/signals.py",
    "app/bot/handlers/stats.py",
    "app/bot/keyboards.py",
    "app/core/access.py",
    "app/core/timeuz.py",
    "app/database/models/access.py",
    "app/database/models/paper.py",
    "app/database/models/system.py",
    "app/database/session.py",
    "app/engine/ai_trader.py",
    "app/engine/brain.py",
    "app/engine/entry.py",
    "app/engine/risk.py",
    "app/engine/scoring.py",
    "app/engine/sizing.py",
    "app/main.py",
    "app/notifications/telegram.py",
    "app/paper_trading/engine.py",
    "app/services/access.py",
    "app/services/ai_chain.py",
    "app/services/bootmsg.py",
    "app/services/broker.py",
    "app/services/broker_exness.py",
    "app/services/broker_exness_exec.py",
    "app/services/channel_feed.py",
    "app/services/channel_inbox.py",
    "app/services/channel_parse.py",
    "app/services/channel_real.py",
    "app/services/channel_store.py",
    "app/services/channel_watcher.py",
    "app/services/channel_archive.py",
    "app/services/dbbackup.py",
    "app/services/dbdump.py",
    "app/services/dbhealth.py",
    "app/services/explanation.py",
    "app/services/fast_tick.py",
    "app/services/gemini_ai.py",
    "app/services/local_ai.py",
    "app/services/lot_settings.py",
    "app/services/news_filter.py",
    "app/services/price_now.py",
    "app/services/reports.py",
    "app/services/symbol_universe.py",
    "app/services/tracker.py",
    "app/services/voice_transcribe.py",
    "app/services/weather.py",
]

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
    for rel in files_to_zip:
        full = os.path.join(BASE_DIR, rel)
        if os.path.exists(full):
            z.write(full, arcname=rel)
            print(f"[ZIP] Added: {rel}")
        else:
            print(f"[WARN] Not found: {rel}")

zip_bytes = buf.getvalue()
b64_str = base64.b64encode(zip_bytes).decode("ascii")
chunked_b64 = "\r\n".join(b64_str[i:i+76] for i in range(0, len(b64_str), 76))
print(f"[OK] Zip tayyorlandi: {len(zip_bytes)} bayt, Base64: {len(b64_str)} belgi ({len(b64_str)//76} qator)")

lines = [
    '$ErrorActionPreference = "Stop";',
    '[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;',
    'Write-Host "===========================================================" -ForegroundColor Cyan;',
    'Write-Host "   SINO TRADING BOT - v208 YANGILANISH O''RNATILMOQDA...    " -ForegroundColor Cyan;',
    'Write-Host "===========================================================" -ForegroundColor Cyan;',
    '',
    '$BOT = "";',
    'if(Test-Path (Join-Path $PWD "app\\main.py")){ $BOT = $PWD.Path };',
    'if(!$BOT -and (Test-Path (Join-Path $PWD "main.py"))){ $BOT = (Split-Path $PWD.Path -Parent) };',
    'if(!$BOT){',
    '    $candidates = @(',
    '        (Join-Path $env:USERPROFILE "Desktop\\SINO_BOT_FINAL"),',
    '        (Join-Path $env:USERPROFILE "Desktop\\trade"),',
    '        (Join-Path $env:USERPROFILE "Desktop\\sino"),',
    '        (Join-Path $env:USERPROFILE "SINO_BOT_FINAL"),',
    '        (Join-Path $env:USERPROFILE "trade"),',
    '        (Join-Path $env:USERPROFILE "sino"),',
    '        "C:\\SINO_BOT_FINAL",',
    '        "C:\\trade",',
    '        "C:\\sino",',
    '        "D:\\SINO_BOT_FINAL",',
    '        "D:\\trade",',
    '        "D:\\sino"',
    '    );',
    '    foreach($c in $candidates){ if(Test-Path (Join-Path $c "app\\main.py")){ $BOT = $c; break } };',
    '};',
    'if(!$BOT){',
    '    $found = Get-ChildItem -Path $env:USERPROFILE -Filter "main.py" -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.FullName -like "*app\\main.py" } | Select-Object -First 1;',
    '    if($found){ $BOT = (Split-Path (Split-Path $found.FullName -Parent) -Parent) }',
    '};',
    'if(!$BOT){ Write-Host "[XATO] Bot papkasi topilmadi! Desktop/SINO_BOT_FINAL yoki Desktop/trade papkasi mavjudligini tekshiring." -ForegroundColor Red; exit 1 };',
    'Write-Host "[OK] Bot papkasi topildi: $BOT" -ForegroundColor Green;',
    '',
    '$b64 = @\'',
    chunked_b64,
    '\'@;',
    '$bytes = [System.Convert]::FromBase64String($b64);',
    '$ZIP = Join-Path $BOT "v208_patch.zip";',
    '[System.IO.File]::WriteAllBytes($ZIP, $bytes);',
    'Write-Host "[OK] v208 Patch paketi qabul qilindi" -ForegroundColor Green;',
    '',
    'Add-Type -AssemblyName System.IO.Compression.FileSystem;',
    '$archive = [System.IO.Compression.ZipFile]::OpenRead($ZIP);',
    'foreach($entry in $archive.Entries){',
    '    if([string]::IsNullOrEmpty($entry.Name)){ continue };',
    '    $target = Join-Path $BOT $entry.FullName;',
    '    $dir = Split-Path $target;',
    '    if(!(Test-Path $dir)){ New-Item -ItemType Directory -Path $dir -Force | Out-Null };',
    '    [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)',
    '};',
    '$archive.Dispose();',
    'Remove-Item $ZIP -Force -ErrorAction SilentlyContinue;',
    'Write-Host "[OK] Barcha fayllar muvaffaqiyatli v208 ga yangilandi!" -ForegroundColor Green;',
    '',
    'Write-Host "[RENDER / GITHUB] Renderga avto-deploy jo''natilmoqda..." -ForegroundColor Cyan;',
    '$pushed = $false;',
    'if(Test-Path (Join-Path $BOT ".git")){',
    '    try {',
    '        Push-Location $BOT;',
    '        git add -A;',
    '        git -c user.name="mraxmatillayev4-code" -c user.email="mraxmatillayev4@gmail.com" commit -m "SINO v208: Real Exness MT5 deals AI integratsiyasi, dinamik TP pips va signallar monitoringi toliq yangilandi";',
    '        git push origin main;',
    '        if($LASTEXITCODE -eq 0){ $pushed = $true; Write-Host "[OK] GitHubga push qilindi (origin main)!" -ForegroundColor Green };',
    '        Pop-Location',
    '    } catch { Pop-Location }',
    '};',
    'if(!$pushed){',
    '    try {',
    '        $stage = Join-Path $env:USERPROFILE "Desktop\\sino_gh_push";',
    '        if(Test-Path $stage){ Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue };',
    '        New-Item -ItemType Directory -Path $stage -Force | Out-Null;',
    '        $xd = @(".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "venv", "env", ".idea", ".vscode", "node_modules");',
    '        $xf = @(".env", "sino_deploy.ps1", "sino_install.ps1", "*.pyc", "*.pyo", "*.db", "*.sqlite3", "*.sqlite", "*.log", "*.session", "*.session-journal");',
    '        robocopy $BOT $stage /E /XD $xd /XF $xf /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null;',
    '        Get-ChildItem -Path $stage -Recurse -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq ".env" } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue;',
    '        Push-Location $stage;',
    '        git init -q;',
    '        git add -A;',
    '        git -c user.name="mraxmatillayev4-code" -c user.email="mraxmatillayev4@gmail.com" commit -q -m "SINO v208: Real Exness MT5 deals AI integratsiyasi, dinamik TP pips va signallar monitoringi toliq yangilandi";',
    '        $hasOrigin = (git remote 2>$null) | Where-Object { $_ -eq "origin" };',
    '        if($hasOrigin){ git remote remove origin };',
    '        git remote add origin https://github.com/mraxmatillayev4-code/trade.git;',
    '        git push origin HEAD:main --force;',
    '        if($LASTEXITCODE -eq 0){ $pushed = $true; Write-Host "[OK] GitHubga muvaffaqiyatli push qilindi (origin main)!" -ForegroundColor Green };',
    '        Pop-Location',
    '    } catch { Write-Host ("Git ogohlantirish: " + $_) -ForegroundColor Yellow }',
    '};',
    'if($pushed){',
    '    Write-Host "===========================================================" -ForegroundColor Green;',
    '    Write-Host "   RENDERGA DEPLOY MUVAFAQIYATLI YUBORILDI!                 " -ForegroundColor Green;',
    '    Write-Host "   Render avtomatik tarzda v208 ni ishga tushiradi.        " -ForegroundColor Green;',
    '    Write-Host "===========================================================" -ForegroundColor Green;',
    '} else {',
    '    Write-Host "[INFO] Botingizni qayta ishga tushiring: python -m app.main" -ForegroundColor Yellow;',
    '};'
]

ps1_content = "\r\n".join(lines) + "\r\n"

out_ps1 = os.path.join(BASE_DIR, "sino_v208_installer.ps1")
with open(out_ps1, "w", encoding="utf-8") as f:
    f.write(ps1_content)
print(f"Written PS1 script: {out_ps1} ({len(ps1_content)} chars)")

workspace_ps1 = "/home/user/install_v208.ps1"
with open(workspace_ps1, "w", encoding="utf-8") as f:
    f.write(ps1_content)

raw_url = None
try:
    data = urllib.parse.urlencode({"content": ps1_content, "format": "url", "expiry_days": 30}).encode("utf-8")
    req = urllib.request.Request("https://dpaste.org/api/", data=data, headers={"User-Agent": "curl/7.82.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        dpaste_url = resp.read().decode("utf-8").strip().strip('"')
        raw_url = dpaste_url + "/raw" if not dpaste_url.endswith("/raw") else dpaste_url
        print("DPASTE.ORG URL:", dpaste_url)
        print("RAW URL:", raw_url)
except Exception as exc:
    print("dpaste.org error:", exc)

if raw_url:
    with open(os.path.join(BASE_DIR, "dpaste_v208.txt"), "w") as f:
        f.write(raw_url)
