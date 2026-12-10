param(
    [ValidateSet('Install', 'Status', 'Remove')]
    [string]$Action = 'Status'
)
$ErrorActionPreference = 'Stop'
$startup = [Environment]::GetFolderPath('Startup')
if (-not $startup) { throw 'Windows did not return the current user Startup folder.' }
$path = Join-Path $startup 'QuantPulse Cash Observer.lnk'
$manager = Join-Path $PSScriptRoot 'manage.py'
$arguments = '"' + $manager + '" resume'
$shell = New-Object -ComObject WScript.Shell
$exists = Test-Path -LiteralPath $path
$shortcut = $shell.CreateShortcut($path)
if ($exists -and ($shortcut.Arguments -ne $arguments -or
                  [IO.Path]::GetFileName($shortcut.TargetPath) -ne 'pythonw.exe')) {
    throw 'A different shortcut already uses this name. No change was made.'
}
if ($Action -eq 'Install') {
    $interpreter = (Get-Command pythonw.exe -CommandType Application | Select-Object -First 1).Source
    $shortcut.TargetPath = $interpreter
    $shortcut.Arguments = $arguments
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.Description = 'Resume the existing QuantPulse cash paper account at user sign-in'
    $shortcut.Save()
    $shortcut = $shell.CreateShortcut($path)
    if ($shortcut.TargetPath -ne $interpreter -or $shortcut.Arguments -ne $arguments) {
        throw 'Shortcut verification failed.'
    }
}
if ($Action -eq 'Remove' -and $exists) { Remove-Item -LiteralPath $path }
[pscustomobject]@{ Installed = Test-Path -LiteralPath $path; Shortcut = $path; Arguments = $arguments }
