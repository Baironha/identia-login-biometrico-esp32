# Abre el túnel de cloudflared hacia el backend (127.0.0.1:8000) y guarda la URL en tools\tunnel_url.txt.
# Si Cloudflare responde "429" (demasiados túneles seguidos), reintenta solo cada 60 s.
# Uso (desde la carpeta BioAcceso):   powershell -ExecutionPolicy Bypass -File tools\tunel.ps1
# NO cierres esta ventana mientras pruebas: si se cierra, la URL deja de existir.
$env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User")
$log = Join-Path $PSScriptRoot "tunnel.log"
$urlFile = Join-Path $PSScriptRoot "tunnel_url.txt"
Remove-Item $urlFile -ErrorAction SilentlyContinue
while ($true) {
  Remove-Item $log -ErrorAction SilentlyContinue
  Write-Host "Creando túnel..." -ForegroundColor Cyan
  $p = Start-Process cloudflared -ArgumentList "tunnel --url http://127.0.0.1:8000 --metrics 127.0.0.1:20241 --logfile `"$log`"" -PassThru -NoNewWindow
  $url = $null
  for ($i = 0; $i -lt 40 -and -not $url -and -not $p.HasExited; $i++) {
    Start-Sleep 1
    if (Test-Path $log) {
      $m = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1
      if ($m) { $url = $m.Matches[0].Value }
    }
  }
  if ($url) {
    Set-Content -Path $urlFile -Value $url
    Write-Host ""
    Write-Host "TUNEL LISTO: $url" -ForegroundColor Green
    Write-Host "No cierres esta ventana." -ForegroundColor Green
    $p.WaitForExit()
    Remove-Item $urlFile -ErrorAction SilentlyContinue
    Write-Host "cloudflared se cerró. Reintentando..." -ForegroundColor Yellow
  } else {
    if (-not $p.HasExited) { $p.Kill() }
    Write-Host "Cloudflare todavía no deja crear el túnel (límite temporal). Reintento en 60 s..." -ForegroundColor Yellow
    Start-Sleep 60
  }
}
