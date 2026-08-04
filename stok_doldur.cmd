@echo off
REM Senaryo stogunu doldurur. Windows Gorev Zamanlayici bunu cagirir.
REM Elle de calistirilabilir - stok yeterliyse hicbir sey yapmadan cikar.
REM
REM Ollama'nin acik olmasi beklenir; degilse bolge tespiti heuristic yedege
REM duser (config.toml -> [vision] allow_fallback) ve senaryo yine uretilir.

setlocal
set "TABLO_ROOT=%~dp0"
set "MPT_PYTHON=%TABLO_ROOT%..\MoneyPrinterTurbo\venv\Scripts\python.exe"
set "LOG_DIR=%TABLO_ROOT%storage\logs"
set "PYTHONIOENCODING=utf-8"

if not exist "%MPT_PYTHON%" (
    echo [HATA] MoneyPrinterTurbo venv bulunamadi: %MPT_PYTHON%
    exit /b 1
)

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

REM Gun bazli log: bir haftalik kosum tek dosyada bogulmasin.
for /f "tokens=2 delims==" %%I in ('wmic os get localdatetime /value') do set "DT=%%I"
set "GUN=%DT:~0,8%"
set "LOG=%LOG_DIR%\stok_%GUN%.log"

cd /d "%TABLO_ROOT%"
echo. >> "%LOG%"
echo ================================================== >> "%LOG%"
echo [%date% %time%] stok-doldur basliyor >> "%LOG%"
"%MPT_PYTHON%" -m tablo.cli stok-doldur --hedef 3 --adet 1 >> "%LOG%" 2>&1
set "SONUC=%ERRORLEVEL%"
echo [%date% %time%] bitti (cikis kodu %SONUC%) >> "%LOG%"
exit /b %SONUC%
