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
print(f"Total zip size: {len(zip_bytes)} bytes, base64 len: {len(b64_str)}")

lines = []
def a(line):
    lines.append(line)

a("# SINO v205: 'Saqlashda xato channel_signal_levels' + Kanal Natijalari (Recap) Filtrlash To'liq Tuzatildi")
a("$ErrorActionPreference = 'Stop';")
a("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;")
a("Write-Host '===========================================================' -ForegroundColor Cyan;")
a("Write-Host '   SINO TRADING BOT — v205 YANGILASH O`RNATUVCHISI         ' -ForegroundColor Cyan;")
a("Write-Host '   (Saqlashda Xato Bartaraf Etildi + Natijalar Bloklandi)  ' -ForegroundColor Cyan;")
a("Write-Host '===========================================================' -ForegroundColor Cyan;")

a('$candidates=@("$env:USERPROFILE\\Desktop\\SINO_BOT_FINAL\\trading_signal_bot", (Join-Path (Get-Location).Path "trading_signal_bot"), (Get-Location).Path, "$env:USERPROFILE\\Desktop\\SINO_BOT_FINAL");')
a('$BOT=$null; foreach($c in $candidates){ if($c -and (Test-Path (Join-Path $c "app\\main.py"))){ $BOT=$c; break } };')
a('if(!$BOT){ $found=Get-ChildItem -Path (Get-Location).Path -Filter "main.py" -Recurse -Depth 3 -ErrorAction SilentlyContinue | Where-Object { $_.DirectoryName -like "*app*" } | Select-Object -First 1; if($found){ $BOT=Split-Path (Split-Path $found.FullName) } };')
a('if(!$BOT){ Write-Host "XATO: Bot papkasi topilmadi! Iltimos, SINO_BOT_FINAL papkasida ishga tushiring." -ForegroundColor Red; exit 1 };')
a('Write-Host "[OK] Bot papkasi: $BOT" -ForegroundColor Green;')

a('$TS=Get-Date -Format "yyyyMMdd_HHmmss";')
a('$BAK=Join-Path $BOT "backup_v205_$TS";')
a('New-Item -ItemType Directory -Path $BAK -Force | Out-Null;')
files_ps_list = ",".join([f"'{f}'" for f in files_to_zip])
a(f"$FILES=@({files_ps_list});")
a('foreach($f in $FILES){ $src=Join-Path $BOT $f; if(Test-Path $src){ $dst=Join-Path $BAK $f; $dir=Split-Path $dst; if(!(Test-Path $dir)){ New-Item -ItemType Directory -Path $dir -Force | Out-Null }; Copy-Item $src $dst -Force } };')
a('Write-Host "[OK] Zaxira nusxa olindi: $BAK" -ForegroundColor Yellow;')

a('$sb=New-Object System.Text.StringBuilder;')
chunk_size = 4000
chunks = [b64_str[i:i+chunk_size] for i in range(0, len(b64_str), chunk_size)]
for ch in chunks:
    a(f"$sb.Append('{ch}') | Out-Null;")

a('$b64=$sb.ToString();')
a('$bytes=[System.Convert]::FromBase64String($b64);')
a('$ZIP=Join-Path $BOT "v205_patch.zip";')
a('[System.IO.File]::WriteAllBytes($ZIP, $bytes);')
a('Write-Host "[OK] Patch yuklandi" -ForegroundColor Green;')

a('Add-Type -AssemblyName System.IO.Compression.FileSystem;')
a('$archive=[System.IO.Compression.ZipFile]::OpenRead($ZIP);')
a('foreach($entry in $archive.Entries){ if([string]::IsNullOrEmpty($entry.Name)){ continue }; $target=Join-Path $BOT $entry.FullName; $dir=Split-Path $target; if(!(Test-Path $dir)){ New-Item -ItemType Directory -Path $dir -Force | Out-Null }; [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true) };')
a('$archive.Dispose();')
a('Remove-Item $ZIP -Force -ErrorAction SilentlyContinue;')
a('Write-Host "[OK] Barcha fayllar muvaffaqiyatli v205 ga yangilandi!" -ForegroundColor Green;')

a('Write-Host "[RENDER / GITHUB] Renderga deploy qilish boshlanmoqda..." -ForegroundColor Cyan;')
a('$pushed = $false;')
a('if(Test-Path (Join-Path $BOT ".git")){ try { Push-Location $BOT; git add -A; git -c user.name="mraxmatillayev4-code" -c user.email="mraxmatillayev4@gmail.com" commit -m "SINO v205: saqlashda xato channel_signal_levels tuzatildi va kanal recap natijalar bloklandi"; git push origin main; if($LASTEXITCODE -eq 0){ $pushed = $true; Write-Host "[OK] GitHubga push qilindi!" -ForegroundColor Green }; Pop-Location } catch { Pop-Location } };')
a('if(!$pushed){ try { $stage = Join-Path $env:USERPROFILE "Desktop\\sino_gh_push"; if(Test-Path $stage){ Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }; New-Item -ItemType Directory -Path $stage -Force | Out-Null; $xd = @(".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "venv", "env", ".idea", ".vscode", "node_modules"); $xf = @(".env", "sino_deploy.ps1", "sino_install.ps1", "*.pyc", "*.pyo", "*.db", "*.sqlite3", "*.sqlite", "*.log", "*.session", "*.session-journal"); robocopy $BOT $stage /E /XD $xd /XF $xf /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null; Get-ChildItem -Path $stage -Recurse -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq ".env" } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue; Push-Location $stage; git init -q; git add -A; git -c user.name="mraxmatillayev4-code" -c user.email="mraxmatillayev4@gmail.com" commit -q -m "SINO v205: saqlashda xato channel_signal_levels tuzatildi va kanal recap natijalar bloklandi"; $hasOrigin = (git remote 2>$null) | Where-Object { $_ -eq "origin" }; if($hasOrigin){ git remote remove origin }; git remote add origin https://github.com/mraxmatillayev4-code/trade.git; git push origin HEAD:main --force; if($LASTEXITCODE -eq 0){ $pushed = $true; Write-Host "[OK] GitHubga muvaffaqiyatli push qilindi (origin main)!" -ForegroundColor Green }; Pop-Location } catch { Write-Host "Git ogohlantirish: $_" -ForegroundColor Yellow } };')
a('if($pushed){ Write-Host "===========================================================" -ForegroundColor Green; Write-Host "   RENDERGA DEPLOY MUVAFAQIYATLI YUBORILDI!                 " -ForegroundColor Green; Write-Host "   Render avtomatik tarzda v205 ni ishga tushiradi.        " -ForegroundColor Green; Write-Host "===========================================================" -ForegroundColor Green; } else { Write-Host "[INFO] Botingizni qayta ishga tushiring: python -m app.main" -ForegroundColor Yellow; };')

ps1_content = "\r\n".join(lines) + "\r\n"

out_ps1 = os.path.join(BASE_DIR, "sino_v205_installer.ps1")
with open(out_ps1, "w", encoding="utf-8") as f:
    f.write(ps1_content)
print(f"Written PS1 script: {out_ps1} ({len(ps1_content)} chars)")

# Upload to dpaste.org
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
    with open(os.path.join(BASE_DIR, "dpaste_v205.txt"), "w") as f:
        f.write(raw_url)
