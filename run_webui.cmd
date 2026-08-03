@echo off
REM Tablo Modu WebUI - MoneyPrinterTurbo'nun venv'ini kullanir, MPT'ye dokunmaz.
REM Normal MoneyPrinterTurbo WebUI 8501'de calisirken bu 8510'da calisir.

setlocal
set "TABLO_ROOT=%~dp0"
set "MPT_PYTHON=%TABLO_ROOT%..\deneme1\MoneyPrinterTurbo\venv\Scripts\python.exe"

if not exist "%MPT_PYTHON%" (
    echo [HATA] MoneyPrinterTurbo venv bulunamadi:
    echo        %MPT_PYTHON%
    echo        config.toml icindeki [mpt] root ayarini kontrol edin.
    pause
    exit /b 1
)

cd /d "%TABLO_ROOT%"
REM Giris dosyasi app.py OLAMAZ - MPT'nin `app` paketini golgelerdi.
"%MPT_PYTHON%" -m streamlit run tablo\ui\tablo_app.py --server.port 8510 --browser.gatherUsageStats false
endlocal
