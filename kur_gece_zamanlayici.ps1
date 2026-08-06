# Gece senaryo uretimi gorevini kurar: 00:00-05:00 arasi 3 kosu.
#
# Neden uc ayri tetikleyici, tek "--adet 3" kosusu degil:
#   - Bir uretim hata verirse refill() donguden cikar; tek kosuda gecenin
#     tamami bosa gider. Uc bagimsiz kosuda biri patlasa digerleri uretir.
#   - Tek kosuda uc senaryo GPU'yu ~90 dk kesintisiz kilitler.
#
# Her kosu `stok_doldur.cmd` -> `stok-doldur --hedef 3 --adet 1` cagirir.
# Raf zaten doluysa kosu hicbir sey yapmadan cikar; bu yuzden sabah rafta
# her zaman 3 senaryo bulunur, fazlasi uretilmez.
#
# Kaldirmak icin:  .\kur_gece_zamanlayici.ps1 -Kaldir

param([switch]$Kaldir)

$ErrorActionPreference = "Stop"

$Kok    = Split-Path -Parent $MyInvocation.MyCommand.Path
$Betik  = Join-Path $Kok "stok_doldur.cmd"
$Gorev  = "TabloGeceUretim"
$Eski   = "TabloStokDoldur"

if ($Kaldir) {
    try { Unregister-ScheduledTask -TaskName $Gorev -Confirm:$false; Write-Host "Gorev kaldirildi: $Gorev" }
    catch { Write-Host "Gorev zaten yok: $Gorev" }
    try { Enable-ScheduledTask -TaskName $Eski | Out-Null; Write-Host "Eski 4 saatlik gorev tekrar etkinlestirildi: $Eski" }
    catch { Write-Host "Eski gorev bulunamadi: $Eski" }
    exit 0
}

if (-not (Test-Path $Betik)) { Write-Error "stok_doldur.cmd bulunamadi: $Betik" }

$eylem = New-ScheduledTaskAction -Execute $Betik

# 00:05 / 02:00 / 03:30 - ucu de 00:00-05:00 penceresinde ve aralarinda
# bir senaryonun bitmesine yetecek kadar (~30 dk) bosluk var.
$tetikler = @(
    New-ScheduledTaskTrigger -Daily -At "00:05"
    New-ScheduledTaskTrigger -Daily -At "02:00"
    New-ScheduledTaskTrigger -Daily -At "03:30"
)

$ayarlar = New-ScheduledTaskSettingsSet `
    -WakeToRun `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $Gorev -Action $eylem -Trigger $tetikler `
    -Settings $ayarlar -Description "Tablo Modu: gece senaryo stogu uretimi (00:00-05:00)" -Force | Out-Null

Write-Host "Gorev kuruldu: $Gorev"
Write-Host "  Tetikleyiciler : her gun 00:05, 02:00, 03:30"
Write-Host "  Betik          : $Betik"
Write-Host "  Log            : $Kok\storage\logs\stok_YYYYAAGG.log"
Write-Host "  Uyandirma      : acik (uyku modundan kalkar; KAPALI bilgisayari acamaz)"

# Eski 4 saatlik gorev acik kalirsa gunduz de uretim yapar ve gece
# tetikleyicileri rafi zaten dolu bulur. Siliniyor degil, DEVRE DISI
# birakiliyor -- fikir degisirse Enable-ScheduledTask ile geri gelir.
try {
    Disable-ScheduledTask -TaskName $Eski | Out-Null
    Write-Host ""
    Write-Host "Eski gorev devre disi birakildi: $Eski (silinmedi)"
    Write-Host "  Geri almak icin: Enable-ScheduledTask -TaskName $Eski"
} catch {
    Write-Host ""
    Write-Host "Not: eski gorev bulunamadi ($Eski), devre disi birakilacak bir sey yok."
}
