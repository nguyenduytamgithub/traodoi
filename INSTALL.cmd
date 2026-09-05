@echo off
chcp 65001 >nul
setlocal
set "PYEXE="
call py -0p 2>nul | findstr /L /C:"-V:3." >nul
if not errorlevel 1 call py -V:PythonCore/3 -c "import tomllib" 2>nul && set "PYEXE=py -V:PythonCore/3"
if defined PYEXE goto run
for /f "delims=" %%P in ('where python 2^>nul ^| findstr /V /I /L /C:"\WindowsApps"') do call :try "%%P"
if defined PYEXE goto run
echo Không tìm thấy Python 3.11+ hợp lệ; hãy cài Python chính thức, thêm vào PATH rồi chạy lại.
pause
exit /b 1
:try
if defined PYEXE exit /b
call "%~1" -c "import tomllib" 2>nul && set "PYEXE="%~1""
exit /b
:run
call %PYEXE% "%~dp0install.py" %*
set "RC=%errorlevel%"
pause & exit /b %RC%
