@echo off
REM Test kosumu + ortam teshisi. Cift tiklanabilir olmasi kasitli:
REM ciktilar storage\logs\test_sonuc.log dosyasina yazilir, boylece kosum
REM sonucu terminal penceresine bakmadan da okunabilir.

setlocal
set "TABLO_ROOT=%~dp0"
set "MPT_PYTHON=%TABLO_ROOT%..\MoneyPrinterTurbo\venv\Scripts\python.exe"
set "LOG_DIR=%TABLO_ROOT%storage\logs"
set "LOG=%LOG_DIR%\test_sonuc.log"
set "PYTHONIOENCODING=utf-8"

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"
cd /d "%TABLO_ROOT%"

echo [%date% %time%] test kosumu > "%LOG%"
echo. >> "%LOG%"

if not exist "%MPT_PYTHON%" (
    echo [HATA] MPT venv bulunamadi: %MPT_PYTHON% >> "%LOG%"
    type "%LOG%"
    pause
    exit /b 1
)

echo --- python surumu --- >> "%LOG%"
"%MPT_PYTHON%" -V >> "%LOG%" 2>&1

echo. >> "%LOG%"
echo --- ollama durumu (bolge tespiti icin gerekli) --- >> "%LOG%"
curl -s -m 5 http://127.0.0.1:11434/api/tags >> "%LOG%" 2>&1
if errorlevel 1 echo [UYARI] Ollama yanit vermiyor - bolge tespiti heuristic yedege duser >> "%LOG%"

echo. >> "%LOG%"
echo --- stok testleri --- >> "%LOG%"
"%MPT_PYTHON%" -m pytest tests/test_stock.py -q >> "%LOG%" 2>&1

echo. >> "%LOG%"
echo --- tum testler --- >> "%LOG%"
"%MPT_PYTHON%" -m pytest tests -q >> "%LOG%" 2>&1

echo. >> "%LOG%"
echo [%date% %time%] bitti >> "%LOG%"

type "%LOG%"
echo.
echo Sonuc dosyasi: %LOG%
pause
endlocal
