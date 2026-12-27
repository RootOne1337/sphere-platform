[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Work,
    [Parameter(Mandatory)][string]$TemplateFile,
    [Parameter(Mandatory, ParameterSetName = "Observer")][string]$MapFile,
    [Parameter(ParameterSetName = "Observer")][switch]$Sandbox,
    [Parameter(Mandatory, ParameterSetName = "Stride")][switch]$Stride,
    [string]$Sdk = $env:ANDROID_SDK_ROOT,
    [string]$Jdk = $env:JAVA_HOME,
    [string]$BuildTools = "34.0.0"
)
# PowerShell 7. A new private folder, one test-only certificate and no installation.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$base = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "../../..")).Path
$workPath = [IO.Path]::GetFullPath($Work)
if ($workPath.StartsWith($base,[StringComparison]::OrdinalIgnoreCase) -or
    (Test-Path -LiteralPath $workPath)) {throw 'Use a new private output folder outside the repository'}
$platform = Join-Path $Sdk 'platforms/android-35/android.jar'
$tools = Join-Path $Sdk "build-tools/$BuildTools"
$java = Join-Path $Jdk 'bin/java.exe'
New-Item -ItemType Directory -Path $workPath | Out-Null
foreach ($d in @('assets','bin','dex')) {
    New-Item -ItemType Directory -Path (Join-Path $workPath $d) | Out-Null
}
Copy-Item -LiteralPath $TemplateFile -Destination "$workPath/assets/samples.brv"
if ($Stride) {
    $items = @('ScreenBank.java','stride/Stride.java','stride/Pedals.java','stride/ThrottleGuard.java','stride/ContactOrder.java','stride/StickOrigin.java')
    $manifest = "$PSScriptRoot/stride/AndroidManifest.xml"
    $apk = Join-Path $workPath 'SphereStride-1.3.6-test.apk'
} else {
    Copy-Item -LiteralPath $MapFile -Destination "$workPath/assets/locations.brm"
    $items = @('ScreenBank.java','MapLocator.java','LandmarkFit.java','Observer.java')
    $manifest = "$PSScriptRoot/AndroidManifest.xml"
    $apk = Join-Path $workPath 'SphereScreenQA-1.1.1-test.apk'
    if ($Sandbox) {
        $manifest = "$PSScriptRoot/AndroidManifest-sandbox.xml"
        $apk = Join-Path $workPath 'SphereSandboxQA-1.1.1-20261226-test.apk'
    }
}
$items += 'GameBuild.java'
$source = $items | ForEach-Object {Join-Path $PSScriptRoot $_}
& "$Jdk/bin/javac.exe" -J-Xmx128m -encoding UTF-8 -source 8 -target 8 -Xlint:-options -d "$workPath/bin" -classpath $platform @source
$classes = @(Get-ChildItem -LiteralPath "$workPath/bin" -Recurse -File -Filter '*.class' | ForEach-Object {$_.FullName})
& $java -Xmx192m -classpath "$tools/lib/d8.jar" com.android.tools.r8.D8 --min-api 24 --lib $platform --output "$workPath/dex" @classes
& "$tools/aapt2.exe" link -I $platform --manifest $manifest -A "$workPath/assets" -o "$workPath/unsigned.apk"
$archive = [IO.Compression.ZipFile]::Open("$workPath/unsigned.apk",'Update')
try {
    [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,"$workPath/dex/classes.dex",'classes.dex') | Out-Null
} finally { $archive.Dispose() }
& "$tools/zipalign.exe" -f 4 "$workPath/unsigned.apk" "$workPath/aligned.apk"
$cert = Join-Path $workPath 'temporary-qa.p12'
$env:BR_QA_EPHEMERAL = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
try {
    & "$Jdk/bin/keytool.exe" -genkeypair -noprompt -storetype PKCS12 -keyalg RSA -keysize 2048 -validity 365 -alias qa -dname "CN=Local UI test" -keystore $cert -storepass:env BR_QA_EPHEMERAL
    & $java -Xmx128m -jar "$tools/lib/apksigner.jar" sign --ks $cert --ks-pass env:BR_QA_EPHEMERAL --out $apk "$workPath/aligned.apk"
    & $java -Xmx128m -jar "$tools/lib/apksigner.jar" verify --verbose $apk
    & "$tools/aapt.exe" dump permissions $apk
    Get-Item -LiteralPath $apk | Select-Object Name,Length
} finally {
    $env:BR_QA_EPHEMERAL = $null
    if (Test-Path -LiteralPath $cert) {Remove-Item -LiteralPath $cert}
}
