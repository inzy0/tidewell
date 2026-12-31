# Start the Tidewell vault each time you sign in to Windows, with no window.
#   powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1            # turn on (and start now)
#   powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Remove    # turn off
param([switch]$Remove)
$link = Join-Path ([Environment]::GetFolderPath("Startup")) "Tidewell vault.lnk"
if ($Remove) {
    if (Test-Path $link) { Remove-Item $link -Confirm:$false; "Autostart removed." } else { "Autostart was not on." }
    return
}
$vbs = Join-Path $PSScriptRoot "start-vault-hidden.vbs"
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($link)
$s.TargetPath = "$env:WINDIR\System32\wscript.exe"
$s.Arguments = "`"$vbs`""
$s.WorkingDirectory = Split-Path $PSScriptRoot
$s.Description = "Starts the Tidewell vault on 127.0.0.1:8780"
$s.Save()
Start-Process "$env:WINDIR\System32\wscript.exe" -ArgumentList "`"$vbs`""
"Autostart is on, and the vault is starting: $link"
