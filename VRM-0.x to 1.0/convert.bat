@echo off
rem ============================================================
rem  VRM 0.x -> VRM 1.0 batch converter
rem  Usage:
rem    convert.bat <file.vrm>              convert one file
rem    convert.bat <folder> -r             convert a folder recursively
rem    convert.bat <folder> -o <outdir>    choose output directory
rem  Output file: <name>_vrm1.vrm (rename with -s <suffix>)
rem ============================================================
setlocal
set "BLENDER=D:\APP\steam\steamapps\common\Blender\blender.exe"
set "SCRIPT=%~dp0scripts\vrm0_to_vrm1.py"

if not exist "%BLENDER%" (
    echo ERROR: Blender not found at "%BLENDER%"
    echo Edit BLENDER path in this .bat file.
    exit /b 1
)

"%BLENDER%" --background --python "%SCRIPT%" -- %*
endlocal & exit /b %errorlevel%
