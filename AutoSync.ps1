Set-Location $PSScriptRoot

while ($true) {
    $changes = git status --porcelain --untracked-files=normal

    if ($LASTEXITCODE -eq 0 -and $changes) {
        git add --all -- .
        if ($LASTEXITCODE -eq 0) {
            git commit -m "Auto update $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
            if ($LASTEXITCODE -eq 0) {
                git push origin main
            }
        }
    }

    Start-Sleep -Seconds 60
}
