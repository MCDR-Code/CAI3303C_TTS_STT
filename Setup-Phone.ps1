# One-time setup for the phone app, after Setup-Demo.ps1:
#   - adds faiss-cpu, transformers, sentencepiece and qrcode to the shared TTS environment
#   - downloads the website search model (all-MiniLM-L6-v2, about 90 MB) and checks the Assignment 1 index
#   - pulls the Ollama model (qwen2.5:3b, about 2 GB) if Ollama is installed
#   - downloads the translation model and voices (about 2.8 GB) so the first translation is not a download
#     (they are only downloaded here, not loaded; -SkipTranslation skips this)
param([switch]$SkipTranslation)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_tts_env.ps1')
Push-Location $PSScriptRoot
try {
    & $TtsPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Installing the packages failed.' }

    & $TtsPython -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2', device='cpu'); print('Website search model is ready.')"
    & $TtsPython check_website.py
    if ($LASTEXITCODE -ne 0) { Write-Warning 'The website index did not load. Set SKY_WEBSITE_INDEX to the website_rag\index folder of Assignment 1.' }

    $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (!$ollama) { $ollama = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe' }
    if (Test-Path -LiteralPath $ollama) { & $ollama pull qwen2.5:3b }
    else { Write-Warning 'Ollama was not found. Install it from https://ollama.com/download, then run: ollama pull qwen2.5:3b' }

    if (!$SkipTranslation) {
        Write-Host 'Downloading NLLB-200 (600M) and the Spanish and Haitian Creole voices...'
        & $TtsPython -c @"
from transformers import AutoModelForSeq2SeqLM, AutoTokenizer, VitsModel
AutoTokenizer.from_pretrained('facebook/nllb-200-distilled-600M'); AutoModelForSeq2SeqLM.from_pretrained('facebook/nllb-200-distilled-600M')
for name in ('facebook/mms-tts-spa', 'facebook/mms-tts-hat'):
    AutoTokenizer.from_pretrained(name); VitsModel.from_pretrained(name)
print('Translation model and voices are downloaded.')
"@
        if ($LASTEXITCODE -ne 0) { Write-Warning 'The translation download failed. The Translate tab will download them on first use instead.' }
    }
    Write-Host 'Phone setup complete. Run .\Start-Phone.ps1'
} finally {
    Pop-Location
}
