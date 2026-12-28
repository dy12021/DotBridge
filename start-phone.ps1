$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
$sdk=$env:DOT_SDK
if(!$sdk){$sdk=$env:ANDROID_SDK_ROOT}
if(!$sdk){$sdk=$env:ANDROID_HOME}
if(!$sdk){$sdk=Join-Path $env:LOCALAPPDATA 'Android\Sdk'}
if(!(Test-Path -LiteralPath (Join-Path $sdk 'platform-tools\adb.exe'))){throw 'Set DOT_SDK to your Android SDK directory'}
$env:ANDROID_HOME=$env:ANDROID_SDK_ROOT=$sdk
$env:ANDROID_USER_HOME="$PSScriptRoot\runtime\user"
$env:ANDROID_AVD_HOME="$PSScriptRoot\runtime\avd"
$env:ANDROID_EMULATOR_HOME=$env:ANDROID_USER_HOME
$env:TEMP=$env:TMP="$PSScriptRoot\runtime\tmp"
$avd="$env:ANDROID_AVD_HOME\DotPhone.avd"
New-Item -ItemType Directory -Force -Path $avd,$env:ANDROID_USER_HOME,$env:TEMP | Out-Null
if(!(Test-Path "$sdk\system-images\android-30\default\x86_64\system.img")) {throw 'Missing API 30 x86_64 image'}
if(!(Test-Path "$avd\config.ini")){
@"
avd.ini.encoding=UTF-8
path=$avd
target=android-30
"@ | Set-Content "$env:ANDROID_AVD_HOME\DotPhone.ini" -Encoding ascii
@'
AvdId=DotPhone
avd.ini.displayname=DotPhone
abi.type=x86_64
hw.cpu.arch=x86_64
hw.cpu.ncore=2
hw.ramSize=2048
hw.lcd.width=720
hw.lcd.height=1280
hw.lcd.density=240
hw.gpu.enabled=yes
hw.gpu.mode=swiftshader
hw.keyboard=yes
hw.camera.back=none
hw.camera.front=none
image.sysdir.1=system-images/android-30/default/x86_64/
disk.dataPartition.size=4294967296
tag.id=default
tag.display=Default
'@ | Set-Content "$avd\config.ini" -Encoding ascii
}
$adb="$sdk\platform-tools\adb.exe"
& $adb start-server
if((& $adb devices) -match '^emulator-5584\s'){throw 'Port 5584 occupied'}
$argsList=@('-avd','DotPhone','-port','5584','-no-window','-no-snapshot','-no-audio','-no-boot-anim','-gpu','swiftshader','-no-metrics')
if($env:DOT_SOFTWARE -eq '1'){$env:ANDROID_I_WANT_MY_TCG='yes';$argsList+=@('-accel','off')}
$proc=Start-Process -FilePath "$sdk\emulator\emulator.exe" -ArgumentList $argsList -WindowStyle Hidden -RedirectStandardError "$PSScriptRoot\runtime\error.log" -RedirectStandardOutput "$PSScriptRoot\runtime\start.log" -PassThru
$proc.Id




if ($proc.WaitForExit(8000)) {throw "Emulator stopped: $($proc.ExitCode). See runtime logs."}


