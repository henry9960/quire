# Downloads Quire into your user folder and starts it. Run it again to update.
#   irm https://raw.githubusercontent.com/henry9960/quire/main/install.ps1 | iex
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # the bar makes a download many times slower
    $from = if ($env:QUIRE_ZIP) { $env:QUIRE_ZIP } else { 'https://github.com/henry9960/quire/releases/latest/download/quire.zip' }
    $to = if ($env:QUIRE_DIR) { $env:QUIRE_DIR } else { Join-Path $env:USERPROFILE 'quire' }
    $start = Join-Path $to 'Start Quire.cmd'
    $new = Join-Path ([IO.Path]::GetTempPath()) ('quire-' + [guid]::NewGuid().ToString('N'))
    try {
        $there = Test-Path -LiteralPath $to
        if ($there -and (Test-Path -LiteralPath (Join-Path $to '.git'))) { throw "$to is a git copy. Update it with git pull." }
        if ($there -and -not (Test-Path -LiteralPath $start) -and (Get-ChildItem -LiteralPath $to -Force)) { throw "$to has something else in it. Rename that folder, or set QUIRE_DIR to another one." }
        New-Item -ItemType Directory -Path $new | Out-Null
        Write-Host 'Downloading Quire.'
        $zip = Join-Path $new 'quire.zip'
        if (Test-Path -LiteralPath $from) { Copy-Item -LiteralPath $from $zip } else {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -UseBasicParsing -Uri $from -OutFile $zip
        }
        Expand-Archive -LiteralPath $zip -DestinationPath $new
        $made = Join-Path $new 'quire'
        if (-not (Test-Path -LiteralPath (Join-Path $made 'Start Quire.cmd'))) { throw 'The download was not complete. Run this again.' }
        # Sources somebody has set up stay as they are, and so does a .env file, which is never in the download.
        if (Test-Path -LiteralPath (Join-Path $to 'quire_sources.json')) { Remove-Item -LiteralPath (Join-Path $made 'quire_sources.json') }
        New-Item -ItemType Directory -Force -Path $to | Out-Null
        Get-ChildItem -LiteralPath $made -Force | Copy-Item -Destination $to -Recurse -Force
        Write-Host "Quire is in $to"
        if (-not $env:QUIRE_NO_START) {
            $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'Quire.lnk'))
            $link.TargetPath = $start; $link.WorkingDirectory = $to; $link.WindowStyle = 7; $link.IconLocation = Join-Path $to 'quire\static\quire.ico'
            $link.Save()
            Write-Host 'From now on, open it from the Start menu.'
            if ($there) { Write-Host 'If Quire was open, close it and open it again to get the new version.' }
            & $start
        }
    } catch {
        Write-Host "Quire wasn't installed. $($_.Exception.Message)" -ForegroundColor Red
    } finally {
        if (Test-Path -LiteralPath $new) { Remove-Item -LiteralPath $new -Recurse -Force }
    }
}
