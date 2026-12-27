import subprocess
from pathlib import Path
from typing import Tuple


WIA_JPEG_FORMAT_ID = "{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}"


def scan_from_wia(output_path: Path, preferred_names=("fi-7160", "WIAfi-7160"), dpi: int = 200, timeout: int = 90) -> Tuple[bool, str]:
    """
    Trigger a direct Windows WIA scan via built-in PowerShell COM automation.
    Searches connected WIA scanner devices for preferred_names (case-insensitive);
    if none match, opens the WIA device selector dialog.
    Returns (success, error_or_device_name).
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    out_escaped = str(output_path.resolve()).replace("'", "''")
    names_ps = ",".join(f"'{n}'" for n in preferred_names)

    ps_script = f"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$outPath = '{out_escaped}'
$preferred = @({names_ps})
$dpi = {int(dpi)}

try {{
    $dm = New-Object -ComObject WIA.DeviceManager
}} catch {{
    Write-Output "ERR:NO_WIA|تعذر تشغيل خدمة المسح الضوئي (Windows WIA) على هذا الجهاز."
    exit 1
}}

$targetInfo = $null
$count = $dm.DeviceInfos.Count
if ($count -eq 0) {{
    Write-Output "ERR:NO_DEVICE|لا يوجد أي جهاز سكانر متصل بهذا الجهاز. تأكد من تشغيل وتوصيل fi-7160."
    exit 1
}}

foreach ($info in $dm.DeviceInfos) {{
    if ($info.Type -ne 1) {{ continue }}
    $name = ""
    try {{ $name = [string]$info.Properties("Name").Value }} catch {{}}
    $desc = ""
    try {{ $desc = [string]$info.Properties("Description").Value }} catch {{}}
    foreach ($p in $preferred) {{
        if (($name -like "*$p*") -or ($desc -like "*$p*")) {{
            $targetInfo = $info
            break
        }}
    }}
    if ($targetInfo -ne $null) {{ break }}
}}

$device = $null
$devName = ""
try {{
    if ($targetInfo -ne $null) {{
        $device = $targetInfo.Connect()
        try {{ $devName = [string]$targetInfo.Properties("Name").Value }} catch {{ $devName = "fi-7160" }}
    }} else {{
        $dlg = New-Object -ComObject WIA.CommonDialog
        $device = $dlg.ShowSelectDevice(1, $false, $true)
        if ($device -eq $null) {{
            Write-Output "ERR:CANCELLED|لم يتم اختيار جهاز سكانر أو تم إلغاء العملية."
            exit 1
        }}
        try {{ $devName = [string]$device.Properties("Name").Value }} catch {{ $devName = "WIA Scanner" }}
    }}
}} catch {{
    $msg = $_.Exception.Message
    if ($msg -match "0x80210015|cancelled|canceled") {{
        Write-Output "ERR:CANCELLED|تم إلغاء اختيار السكانر."
    }} else {{
        Write-Output "ERR:CONNECT|تعذر الاتصال بجهاز السكانر: $msg"
    }}
    exit 1
}}

try {{
    $item = $device.Items(1)
    # Try setting resolution to 200 DPI (6147=Horizontal, 6148=Vertical)
    try {{ $item.Properties("6147").Value = $dpi }} catch {{}}
    try {{ $item.Properties("6148").Value = $dpi }} catch {{}}
    # Try color/grayscale intent (6146: 1=Color, 2=Grayscale)
    try {{ $item.Properties("6146").Value = 1 }} catch {{}}

    $img = $item.Transfer("{WIA_JPEG_FORMAT_ID}")
    if ($img -eq $null) {{
        Write-Output "ERR:EMPTY|لم يتم استلام أي صورة من السكانر."
        exit 1
    }}
    if (Test-Path $outPath) {{ Remove-Item $outPath -Force }}
    $img.SaveFile($outPath)
    Write-Output "OK:$devName"
    exit 0
}} catch {{
    $msg = $_.Exception.Message
    if ($msg -match "0x80210003|paper empty|feeder|no paper") {{
        Write-Output "ERR:NO_PAPER|لا توجد ورقة في درج السكانر (fi-7160 Feeder). ضع الورقة ثم أعد المحاولة."
    }} elseif ($msg -match "0x80210006|busy") {{
        Write-Output "ERR:BUSY|جهاز السكانر مشغول حالياً بعملية أخرى. انتظر قليلاً وأعد المحاولة."
    }} elseif ($msg -match "0x80210005|offline|not connected") {{
        Write-Output "ERR:OFFLINE|جهاز السكانر غير متصل أو مغلق. تأكد من تشغيل fi-7160."
    }} else {{
        Write-Output "ERR:SCAN|تعذر إتمام المسح الضوئي من ($devName): $msg"
    }}
    exit 1
}}
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (proc.stdout or "").strip()
        for line in reversed(out.splitlines()):
            line = line.strip()
            if line.startswith("OK:"):
                if output_path.exists() and output_path.stat().st_size > 0:
                    return True, line[3:].strip() or "fi-7160"
                return False, "تمت العملية لكن لم يُحفظ ملف الصورة."
            if line.startswith("ERR:") and "|" in line:
                return False, line.split("|", 1)[1].strip()
        err_text = (proc.stderr or out or "خطأ غير معروف").strip()
        return False, f"تعذر تشغيل السكانر: {err_text[:250]}"
    except subprocess.TimeoutExpired:
        return False, "انتهت مهلة انتظار السكانر (fi-7160). تأكد من وجود الورقة واستعداد الجهاز."
    except Exception as exc:
        return False, f"تعذر الاتصال بخدمة السكانر على هذا الجهاز: {exc}"
