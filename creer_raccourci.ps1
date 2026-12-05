# Crée un raccourci « theShorter » sur le Bureau : double-clic = ouverture du logiciel, sans console.
$root = $PSScriptRoot
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut([Environment]::GetFolderPath("Desktop") + "\theShorter.lnk")
$lnk.TargetPath = "$root\.venv\Scripts\pythonw.exe"
$lnk.Arguments = "-m app.desktop"
$lnk.WorkingDirectory = $root
$lnk.Description = "theShorter — clips courts par IA"
$lnk.Save()
Write-Host "Raccourci créé sur le Bureau."
