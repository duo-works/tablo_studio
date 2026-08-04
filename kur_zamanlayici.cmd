@echo off
REM Windows Gorev Zamanlayici'ya "TabloStokDoldur" gorevini kurar.
REM Bir kere calistirmak yeterli. Kaldirmak icin: kur_zamanlayici.cmd /kaldir
REM
REM Neden 4 saatte bir: tek kosuda tek senaryo uretilir (~30 dk). 4 saatlik
REM araliK bos stogu bir gun icinde 3'e cikarir ve GPU'yu surekli mesgul etmez.

setlocal
set "TABLO_ROOT=%~dp0"
set "GOREV=TabloStokDoldur"
set "BETIK=%TABLO_ROOT%stok_doldur.cmd"

if /i "%~1"=="/kaldir" (
    schtasks /Delete /TN "%GOREV%" /F
    echo Gorev kaldirildi.
    goto :son
)

if not exist "%BETIK%" (
    echo [HATA] stok_doldur.cmd bulunamadi: %BETIK%
    exit /b 1
)

schtasks /Create ^
    /TN "%GOREV%" ^
    /TR "\"%BETIK%\"" ^
    /SC HOURLY ^
    /MO 4 ^
    /ST 09:00 ^
    /F

if errorlevel 1 (
    echo.
    echo [HATA] Gorev olusturulamadi. Bu dosyayi YONETICI olarak calistirin.
    exit /b 1
)

echo.
echo Gorev kuruldu: %GOREV%
echo   Sıklık   : 4 saatte bir, 09:00'dan itibaren
echo   Betik    : %BETIK%
echo   Log      : %TABLO_ROOT%storage\logs\stok_YYYYAAGG.log
echo.
echo Hemen bir kez calistirmak icin:
echo   schtasks /Run /TN "%GOREV%"
echo Durumu gormek icin:
echo   schtasks /Query /TN "%GOREV%"

:son
endlocal
