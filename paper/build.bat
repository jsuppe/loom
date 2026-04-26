@echo off
REM Build paper.pdf from paper.tex using MiKTeX.
REM Runs pdflatex twice, bibtex once, then pdflatex twice more
REM to resolve all references and the bibliography.

cd /d "%~dp0"

REM MiKTeX user install (auto-detected; override MIKTEX_BIN to change).
if "%MIKTEX_BIN%"=="" set "MIKTEX_BIN=%LOCALAPPDATA%\Programs\MiKTeX\miktex\bin\x64"
set "PDFLATEX=%MIKTEX_BIN%\pdflatex.exe"
set "BIBTEX=%MIKTEX_BIN%\bibtex.exe"

if not exist "%PDFLATEX%" (
  echo pdflatex not found at %PDFLATEX%
  echo Set MIKTEX_BIN to your MiKTeX bin\x64 directory.
  exit /b 1
)

echo [1/4] pdflatex (first pass)
"%PDFLATEX%" -interaction=nonstopmode -halt-on-error paper.tex
if errorlevel 1 goto :error

echo [2/4] bibtex
"%BIBTEX%" paper
if errorlevel 1 goto :error

echo [3/4] pdflatex (second pass)
"%PDFLATEX%" -interaction=nonstopmode -halt-on-error paper.tex
if errorlevel 1 goto :error

echo [4/4] pdflatex (third pass)
"%PDFLATEX%" -interaction=nonstopmode -halt-on-error paper.tex
if errorlevel 1 goto :error

echo.
echo ===== Build complete: paper.pdf =====
exit /b 0

:error
echo.
echo ===== BUILD FAILED ??? see paper.log =====
exit /b 1
