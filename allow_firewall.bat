@echo off
chcp 65001 >nul
echo ================================================================
echo   فتح منفذ نظام متابعة مرضى التعهدات (8050) على الشبكة المحلية
echo ================================================================
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [تنبيه] يرجى تشغيل هذا الملف كمسؤول (Run as administrator).
    pause
    exit /b 1
)
netsh advfirewall firewall delete rule name="Undertakings Tracker LAN (8050)" >nul 2>&1
netsh advfirewall firewall add rule name="Undertakings Tracker LAN (8050)" dir=in action=allow protocol=TCP localport=8050 profile=private,domain
if %errorlevel% equ 0 (
    echo [نجاح] تم فتح المنفذ TCP 8050 بنجاح على الشبكة المحلية (Private/Domain).
    echo يمكن الآن لأي جهاز على نفس الشبكة الدخول عبر رابط LAN الظاهر داخل إعدادات المدير.
) else (
    echo [خطأ] تعذّر إضافة قاعدة جدار الحماية.
)
pause
