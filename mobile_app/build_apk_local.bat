@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Building Ultimate Vision Android APK ===
if not exist "www" mkdir www
xcopy /E /Y /I "..\ui\mobile\*" "www\" >nul
call npm install
if errorlevel 1 goto :err
if not exist "android" call npx cap add android
call npx @capacitor/assets generate --iconBackgroundColor "#f3f6fb"
call npx cap sync android
cd android
call gradlew.bat assembleDebug
if errorlevel 1 goto :err
copy /Y "app\build\outputs\apk\debug\app-debug.apk" "..\..\release\UltimateVision-Android.apk"
echo.
echo [OK] APK built -> release\UltimateVision-Android.apk
pause
exit /b 0
:err
echo.
echo [ERROR] Can cai dat Java JDK 17 + Android Studio (ANDROID_HOME) de build APK cuc bo,
echo hoac dung GitHub Actions (.github/workflows/build-mobile.yml) de build tu dong ca APK + IPA!
pause
exit /b 1
