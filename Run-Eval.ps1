# Evaluate the Sky demo (see evaluate.py for details).
#   .\Run-Eval.ps1                          matching only, from the written questions (quick, no audio)
#   .\Run-Eval.ps1 record -Speaker mariela  record the test questions with your microphone
#   .\Run-Eval.ps1 run                      full test on the recordings, with background noise levels
#   .\Run-Eval.ps1 run -Tts                 also time F5-TTS (start the TTS server first)
# Results: eval\results\<date-time>\summary.md
param(
    [ValidateSet('text', 'record', 'run')] [string]$Mode = 'text',
    [string]$Speaker = '',
    [string]$Languages = 'en,es,ht',
    [string]$Snr = 'clean,20,10,5,0',
    [string]$Noise = 'babble',
    [string]$Whisper = 'base',
    [double]$Seconds = 4,
    [switch]$Tts,
    [switch]$Overwrite
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_tts_env.ps1')
$evalArgs = @((Join-Path $PSScriptRoot 'evaluate.py'), $Mode, '--languages', $Languages)
if ($Mode -eq 'record') {
    if (!$Speaker) { $Speaker = Read-Host 'Your first name (keeps each teammate''s recordings separate)' }
    $evalArgs += @('--speaker', $Speaker, '--seconds', "$Seconds")
    if ($Overwrite) { $evalArgs += '--overwrite' }
}
if ($Mode -eq 'run') {
    $evalArgs += @('--snr', $Snr, '--noise', $Noise, '--whisper', $Whisper)
    if ($Tts) {
        if (!(Test-TtsServer)) { throw 'Start the TTS server first (Start-TTS.ps1 or Start-Demo.ps1), or leave out -Tts.' }
        $evalArgs += '--tts'
    }
}
Push-Location $PSScriptRoot
try {
    & $TtsPython @evalArgs
    if ($LASTEXITCODE -ne 0) { throw 'The evaluation stopped with an error. See the message above.' }
} finally {
    Pop-Location
}
