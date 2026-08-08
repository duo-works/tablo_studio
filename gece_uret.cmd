@echo off
REM Gece kosusu: senaryo uret + ses + video + Drive + yerel temizlik.
REM Windows Gorev Zamanlayici bunu cagirir (bkz. kur_gece_zamanlayici.ps1).
REM
REM stok_doldur.cmd'den farki: o YALNIZCA senaryo uretir. Gece otomasyonunun
REM istenen ciktisi Drive'da video; bu betik zinciri sonuna kadar goturur.
REM
REM Kota bitmisse hata degil: senaryo yine uretilir (kota harcamaz), video
REM adimi atlanir. Boylece kota yenilendiginde raf dolu olur.

setlocal
set "TABLO_ROOT=%~dp0"
set "MPT_PYTHON=%TABLO_ROOT%..\MoneyPrinterTurbo\venv\Scripts\python.exe"
set "LOG_DIR=%TABLO_ROOT%storage\logs"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

if not exist "%MPT_PYTHON%" (
    echo [HATA] MoneyPrinterTurbo venv bulunamadi: %MPT_PYTHON%
    exit /b 1
)

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

REM Gun bazli log: bir haftalik kosum tek dosyada bogulmasin.
for /f "tokens=2 delims==" %%I in ('wmic os get localdatetime /value') do set "DT=%%I"
set "GUN=%DT:~0,8%"
set "LOG=%LOG_DIR%\gece_%GUN%.log"

cd /d "%TABLO_ROOT%"
echo. >> "%LOG%"
echo ================================================== >> "%LOG%"
echo [%date% %time%] gece kosusu basliyor >> "%LOG%"
"%MPT_PYTHON%" -m tablo.cli gece --hedef 3 --senaryo 1 --adet 1 --dil en >> "%LOG%" 2>&1
set "SONUC=%ERRORLEVEL%"
echo [%date% %time%] bitti (cikis kodu %SONUC%) >> "%LOG%"
exit /b %SONUC%
