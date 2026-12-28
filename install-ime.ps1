$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
Set-Location $PSScriptRoot
$sdk=$env:DOT_SDK
if(!$sdk){$sdk=$env:ANDROID_SDK_ROOT}
if(!$sdk){$sdk=$env:ANDROID_HOME}
if(!$sdk){$sdk=Join-Path $env:LOCALAPPDATA 'Android\Sdk'}
if(!(Test-Path -LiteralPath (Join-Path $sdk 'platform-tools\adb.exe'))){throw 'Set DOT_SDK to your Android SDK directory'}
$adb="$sdk\platform-tools\adb.exe"
if ((& $adb -s emulator-5584 emu avd name)[0] -ne 'DotPhone'){throw 'Wrong device'}
$bt="$sdk\build-tools\34.0.0"
$api="$sdk\platforms\android-30\android.jar"
$javaHome=((javac -J-XshowSettings:properties -version 2>&1 | Out-String) -split 'java.home = ')[1].Split([char]10)[0].Trim()
$dir="$PSScriptRoot\work\ime2"
New-Item -ItemType Directory -Path "$dir\res\xml","$dir\classes" -Force | Out-Null
'<input-method xmlns:android="http://schemas.android.com/apk/res/android"/>' | Set-Content "$dir\res\xml\method.xml" -Encoding ascii
& "$bt\aapt.exe" package -0 arsc -f -M ime\AndroidManifest.xml -S "$dir\res" -I $api -F "$dir\base.apk"
javac -g:none -Xlint:-options --release 8 -classpath $api -d "$dir\classes" ime\DotIME.java
& "$javaHome\bin\jar.exe" cf "$dir\classes.jar" -C "$dir\classes" .
& java -cp "$bt\lib\d8.jar" com.android.tools.r8.D8 --lib $api --min-api 30 --output $dir "$dir\classes.jar"
Push-Location $dir
try { & "$bt\aapt.exe" add base.apk classes.dex } finally { Pop-Location }
$key="$PSScriptRoot\runtime\imei.p12"
$env:DOT_BUILD_PASS='android'
if(!(Test-Path $key)){
 & "$javaHome\bin\keytool.exe" -genkeypair -keystore $key -storepass:env DOT_BUILD_PASS -alias dot -keyalg RSA -validity 3650 -dname 'CN=DotPhone Local Debug'
}
& "$bt\zipalign.exe" -f 4 "$dir\base.apk" "$dir\aligned.apk"
& java -jar "$bt\lib\apksigner.jar" sign --ks $key --ks-pass env:DOT_BUILD_PASS --out "$dir\input.apk" "$dir\aligned.apk"
& $adb -s emulator-5584 install -r "$dir\input.apk"
Start-Sleep 1
& $adb -s emulator-5584 shell ime enable local.dotbridge.ime/.DotIME
& $adb -s emulator-5584 shell ime set local.dotbridge.ime/.DotIME



