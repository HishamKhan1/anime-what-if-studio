# Opens the desktop app. The Desktop and Start Menu shortcuts do the same thing.
Start-Process -FilePath (Join-Path $PSScriptRoot 'Anime What If Studio.exe') -WorkingDirectory $PSScriptRoot
