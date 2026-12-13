<#
.SYNOPSIS
    Stores Supabase credentials securely in Windows Credential Manager without echoing secrets.
#>
param(
    [string]$TargetPrefix = "AISoftwareHouse"
)

$ErrorActionPreference = "Stop"

function Save-CredentialSecret {
    param(
        [string]$KeyName,
        [string]$PromptLabel
    )
    $sec = Read-Host -Prompt $PromptLabel -AsSecureString
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try {
        $plain = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        if ([string]::IsNullOrWhiteSpace($plain)) {
            Write-Output "Skipped $KeyName (empty input)."
            return
        }
        $target = "$TargetPrefix/$KeyName"
        cmdkey /generic:"$target" /user:"ai-software-house" /pass:"$plain" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to save credential '$target' via cmdkey."
        }
        Write-Output "Saved credential to Windows Credential Manager target '$target'."
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

Save-CredentialSecret -KeyName "SUPABASE_URL" -PromptLabel "Enter SUPABASE_URL (https://<project>.supabase.co)"
Save-CredentialSecret -KeyName "SUPABASE_SERVICE_ROLE_KEY" -PromptLabel "Enter SUPABASE_SERVICE_ROLE_KEY (hidden)"
Save-CredentialSecret -KeyName "SUPABASE_DB_URL" -PromptLabel "Enter SUPABASE_DB_URL (postgresql://..., hidden)"
