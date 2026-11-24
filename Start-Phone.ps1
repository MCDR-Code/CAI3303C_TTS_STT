# Starts Sky for the phone app:
#   1. the TTS server (port 5000) and Ollama, if they are not running yet
#   2. the Sky server (port 5001) in its own window, with an access key
#   3. the Cloudflare quick tunnel, then prints the link to open on the phone
#      (also copied to the clipboard, and shown as a QR code)
#
#   .\Start-Phone.ps1
#   .\Start-Phone.ps1 -Fp32                  Whisper in fp32 (if check_whisper.py showed fp16 mishears)
#   .\Start-Phone.ps1 -Matcher embedding     FAQ matched by meaning
#   .\Start-Phone.ps1 -Cloudflared C:\Tools\cloudflared.exe
#
# Press Enter (or Ctrl+C) in this window to close the tunnel. The Sky server window stays open.
param(
    [string]$Cloudflared = 'G:\Tools\cloudflared.exe',
    [ValidateSet('tfidf', 'embedding')] [string]$Matcher = '',
    [switch]$Fp32,
    [switch]$NoTunnel
)
$ErrorActionPreference = 'Stop'
if ($Matcher) { $env:SKY_MATCHER = $Matcher }
if ($Fp32) { $env:WHISPER_FP16 = '0' }
. (Join-Path $PSScriptRoot '_tts_env.ps1')

# ---- access key: the tunnel address is public, so the phone link carries a key.
# It is kept in .phone_key (not uploaded to GitHub) so it stays the same between runs.
$keyFile = Join-Path $PSScriptRoot '.phone_key'
if (!(Test-Path -LiteralPath $keyFile)) {
    $bytes = New-Object byte[] 18
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_') | Set-Content -LiteralPath $keyFile -NoNewline
}
$env:SKY_ACCESS_KEY = (Get-Content -LiteralPath $keyFile -Raw).Trim()

# ---- TTS server (F5-TTS, Sky's English voice)
if (!(Test-TtsServer)) {
    Write-Host 'Starting the TTS server in a new window...'
    Start-Process powershell -ArgumentList '-NoExit', '-ExecutionPolicy', 'Bypass', '-File', "`"$(Join-Path $TtsRoot 'Start-TTS.ps1')`""
}

# ---- Ollama (MDC website answers)
function Test-Ollama { try { Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3 } catch { $null } }
$tags = Test-Ollama
if (!$tags) {
    $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (!$ollama) { $ollama = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe' }
    if (Test-Path -LiteralPath $ollama) {
        Write-Host 'Starting Ollama...'
        Start-Process $ollama -ArgumentList 'serve' -WindowStyle Hidden
        for ($i = 0; $i -lt 15 -and !$tags; $i++) { Start-Sleep -Seconds 1; $tags = Test-Ollama }
    }
}
$ollamaModel = if ($env:SKY_OLLAMA_MODEL) { $env:SKY_OLLAMA_MODEL } else { 'qwen2.5:3b' }
if (!$tags) { Write-Warning 'Ollama is not running. FAQ answers and translation still work; MDC website answers need Ollama.' }
elseif (-not ($tags.models | Where-Object { $_.name -eq $ollamaModel })) { Write-Warning "Ollama does not have $ollamaModel yet. Run: ollama pull $ollamaModel" }

# ---- Sky server
$skyUp = { try { Invoke-RestMethod 'http://localhost:5001/health' -TimeoutSec 3 | Out-Null; $true } catch { $false } }
if (& $skyUp) {
    Write-Warning 'A Sky server is already running on port 5001. Close its window first if it was started without the phone access key (Start-Demo.ps1).'
} else {
    Write-Host 'Starting the Sky server in a new window...'
    $command = "Set-Location -LiteralPath '$PSScriptRoot'; & '$TtsPython' app.py"
    Start-Process powershell -ArgumentList '-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', $command
    $waited = 0
    while (!(& $skyUp) -and $waited -lt 120) { Start-Sleep -Seconds 2; $waited += 2 }
    if (!(& $skyUp)) { throw 'The Sky server did not start. Look at its window for the error.' }
}
Write-Host 'Sky server is ready: http://localhost:5001/app on this computer.'
if ($NoTunnel) { return }

# ---- Cloudflare quick tunnel
if (!(Test-Path -LiteralPath $Cloudflared)) { throw "cloudflared was not found at $Cloudflared. Pass -Cloudflared <path>." }
$log = Join-Path $env:TEMP 'sky-cloudflared.log'
Remove-Item -LiteralPath $log -ErrorAction SilentlyContinue
$tunnel = Start-Process $Cloudflared -ArgumentList 'tunnel', '--no-autoupdate', '--url', 'http://localhost:5001' `
    -RedirectStandardError $log -NoNewWindow -PassThru
try {
    $url = $null
    for ($i = 0; $i -lt 60 -and !$url; $i++) {
        Start-Sleep -Seconds 1
        if ($tunnel.HasExited) { throw "cloudflared stopped. Its log: $log" }
        if (Test-Path -LiteralPath $log) {
            $match = Select-String -LiteralPath $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1
            if ($match) { $url = $match.Matches[0].Value }
        }
    }
    if (!$url) { throw "No tunnel address after 60 seconds. Its log: $log" }
    $link = "$url/app?key=$($env:SKY_ACCESS_KEY)"
    Set-Clipboard -Value $link
    Write-Host ''
    Write-Host 'Open this on the phone (copied to the clipboard):' -ForegroundColor Cyan
    Write-Host "  $link" -ForegroundColor Green
    Write-Host 'Then add it to the home screen (Android: menu > Install app / Add to Home screen; iPhone: Share > Add to Home Screen).'
    Write-Host 'The address changes every time the tunnel starts, so open the new link after each start.'
    $qr = Join-Path $env:TEMP 'sky-phone-link.png'
    Remove-Item -LiteralPath $qr -ErrorAction SilentlyContinue
    $ErrorActionPreference = 'Continue'      # the QR code is optional
    & $TtsPython -c "import sys, qrcode; qrcode.make(sys.argv[1], box_size=12, border=3).save(sys.argv[2])" $link $qr
    $ErrorActionPreference = 'Stop'
    if (Test-Path -LiteralPath $qr) { Start-Process $qr; Write-Host 'A QR code of the link is open: scan it with the phone camera.' }
    Write-Host ''
    Read-Host 'Press Enter to close the tunnel'
} finally {
    if (!$tunnel.HasExited) { Stop-Process -Id $tunnel.Id -ErrorAction SilentlyContinue }
    Write-Host 'Tunnel closed. The phone link no longer works; the Sky server window is still open.'
}
