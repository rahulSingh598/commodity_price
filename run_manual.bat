@echo off
cd /d "%~dp0"
echo Running Commodity Price Forecast Engine...
python run_forecast.py --trigger manual
if errorlevel 1 (
  echo.
  echo Forecast run failed. Check logs\engine.log and logs\run_log.csv.
) else (
  echo.
  echo Forecast run completed successfully.
)
echo.
pause
