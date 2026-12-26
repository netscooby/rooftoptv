<#
Windows-only release signing. Private material stays outside the checkout.
Initialize once, then Build repeatedly. CopyPassword is an explicit manual
recovery step for saving the generated password in a password manager.
#>
[CmdletBinding(DefaultParameterSetName='Build')]
param(
    [Parameter(Mandatory,ParameterSetName='Initialize')][switch]$Initialize,
    [Parameter(ParameterSetName='Build')][switch]$Build,
    [Parameter(Mandatory,ParameterSetName='CopyPassword')][switch]$CopyPassword,
    [Parameter(Mandatory)][string]$SigningDirectory
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:OS -ne 'Windows_NT') { throw 'This helper uses Windows user-bound DPAPI.' }
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$signing = [IO.Path]::GetFullPath($SigningDirectory).TrimEnd('\')
if (-not [IO.Path]::IsPathRooted($SigningDirectory) -or
    $signing.Equals($repo,[StringComparison]::OrdinalIgnoreCase) -or
    $signing.StartsWith($repo+'\',[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Use an absolute signing directory outside the checkout.'
}
$keystore = Join-Path $signing 'rooftoptv-release.p12'
$passwordFile = Join-Path $signing 'password.dpapi'
$certificate = Join-Path $signing 'rooftoptv-release.cer'
$aliasName = 'rooftoptv-release'
$names = 'ROOFTOPTV_KEYSTORE','ROOFTOPTV_STORE_PASSWORD','ROOFTOPTV_KEY_ALIAS','ROOFTOPTV_KEY_PASSWORD'
$previous = @{}
$plain = $null
$secret = $null
foreach ($name in $names) { $previous[$name] = [Environment]::GetEnvironmentVariable($name,'Process') }
function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "External command failed: $Program (exit $LASTEXITCODE)" }
}
try {
    if ($Initialize) {
        if (Test-Path -LiteralPath $signing) { throw 'Signing directory already exists; initialization never overwrites keys.' }
        [IO.Directory]::CreateDirectory($signing) | Out-Null
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetOwner($sid)
        $acl.SetAccessRuleProtection($true,$false)
        foreach ($principal in @($sid,[Security.Principal.SecurityIdentifier]::new('S-1-5-18'))) {
            $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
                $principal,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
        }
        Set-Acl -LiteralPath $signing -AclObject $acl
        $randomBytes = [byte[]]::new(48)
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($randomBytes) } finally { $rng.Dispose() }
        $plain = [Convert]::ToBase64String($randomBytes)
        [Array]::Clear($randomBytes,0,$randomBytes.Length)
        $secret = ConvertTo-SecureString $plain -AsPlainText -Force
        ConvertFrom-SecureString $secret | Set-Content -LiteralPath $passwordFile -Encoding ascii
    } else {
        if (-not (Test-Path -LiteralPath $keystore -PathType Leaf)) { throw 'Release key not found. Initialize once, or select its existing directory.' }
        $secret = (Get-Content -LiteralPath $passwordFile -Raw).Trim() | ConvertTo-SecureString
        $plain = [Net.NetworkCredential]::new('',$secret).Password
    }
    if ($CopyPassword) {
        Set-Clipboard -Value $plain
        Write-Output 'Password copied to clipboard. Save it in your password manager, then clear the clipboard.'
        return
    }
    $env:ROOFTOPTV_KEYSTORE = $keystore
    $env:ROOFTOPTV_KEY_ALIAS = $aliasName
    $env:ROOFTOPTV_STORE_PASSWORD = $plain
    $env:ROOFTOPTV_KEY_PASSWORD = $plain
    $plain = $null
    $keytool = (Get-Command keytool -ErrorAction Stop).Source
    if ($Initialize) {
        Invoke-Checked $keytool @('-genkeypair','-keystore',$keystore,'-storetype','PKCS12',
            '-alias',$aliasName,'-keyalg','RSA','-keysize','4096','-sigalg','SHA256withRSA',
            '-validity','10950','-dname','CN=Rooftop TV',
            '-storepass:env','ROOFTOPTV_STORE_PASSWORD','-keypass:env','ROOFTOPTV_KEY_PASSWORD','-noprompt')
        Invoke-Checked $keytool @('-exportcert','-keystore',$keystore,'-alias',$aliasName,
            '-storepass:env','ROOFTOPTV_STORE_PASSWORD','-file',$certificate)
        $fingerprint = (Get-FileHash -LiteralPath $certificate -Algorithm SHA256).Hash.ToLowerInvariant()
        @{alias=$aliasName;certificateSha256=$fingerprint;algorithm='RSA-4096';subject='CN=Rooftop TV';validityDays=10950} |
            ConvertTo-Json | Set-Content -LiteralPath (Join-Path $signing 'public-identity.json') -Encoding utf8
        Write-Output "Created release key outside the repository. Certificate SHA-256: $fingerprint"
        return
    }
    if (-not $env:ANDROID_HOME) { throw 'Set ANDROID_HOME to an SDK containing build-tools 34.0.0.' }
    $buildTools = Join-Path $env:ANDROID_HOME 'build-tools/34.0.0'
    Invoke-Checked (Join-Path $repo 'android/gradlew.bat') @('-p',(Join-Path $repo 'android'),
        '--offline','--no-daemon','--no-configuration-cache',':app:assembleRelease')
    $apk = Join-Path $repo 'android/app/build/outputs/apk/release/app-release.apk'
    if (-not (Test-Path -LiteralPath $apk -PathType Leaf)) { throw 'Signed release APK was not produced.' }
    $apksigner = Join-Path $buildTools 'apksigner.bat'
    $verification = & $apksigner verify --verbose --print-certs $apk 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'APK signature verification failed.' }
    $identity = Get-Content -LiteralPath (Join-Path $signing 'public-identity.json') -Raw | ConvertFrom-Json
    $digest = ($verification | Select-String '^Signer #1 certificate SHA-256 digest: (\w+)$').Matches
    if ($digest.Count -ne 1 -or $digest[0].Groups[1].Value -ne $identity.certificateSha256) {
        throw 'APK signer does not match the permanent release certificate.'
    }
    $badging = & (Join-Path $buildTools 'aapt.exe') dump badging $apk
    if ($LASTEXITCODE -ne 0 -or -not ($badging -match "package: name='com.netscooby.rooftoptv'") -or
        ($badging -match '^application-debuggable')) { throw 'Unexpected APK identity or debuggable release.' }
    $output = Join-Path $repo 'tools/test/.work/releases'
    [IO.Directory]::CreateDirectory($output) | Out-Null
    $release = Join-Path $output 'rooftoptv-release.apk'
    Copy-Item -LiteralPath $apk -Destination $release
    Copy-Item -LiteralPath $certificate -Destination (Join-Path $output 'rooftoptv-release.cer')
    $sha = (Get-FileHash -LiteralPath $release -Algorithm SHA256).Hash.ToLowerInvariant()
    "$sha  rooftoptv-release.apk" | Set-Content -LiteralPath ($release+'.sha256') -Encoding ascii
    $verification | Set-Content -LiteralPath (Join-Path $output 'signature-verification.txt') -Encoding utf8
    $badging[0] | Set-Content -LiteralPath (Join-Path $output 'package-version.txt') -Encoding utf8
    Write-Output $verification
    Write-Output "Verified release APK: $release"
    Write-Output "APK SHA-256: $sha"
} finally {
    foreach ($name in $names) {
        if ($null -eq $previous[$name]) {
            # Passing PowerShell $null to the .NET string overload can leave an
            # empty variable. Gradle correctly rejects that partial signing set.
            Remove-Item -LiteralPath ('Env:' + $name) -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($name,$previous[$name],'Process')
        }
    }
    $plain = $null
    if ($secret) { $secret.Dispose() }
}
