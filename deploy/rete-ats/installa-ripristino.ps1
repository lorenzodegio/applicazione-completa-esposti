# installa-ripristino.ps1 - crea l'attivita' pianificata che rimette in funzione l'applicazione da sola.
# PowerShell di WINDOWS come amministratore. Chiede la password dell'utente: serve a far partire il ripristino
# anche quando nessuno e' collegato a Windows (la password non viene salvata da questo script).
#   .\installa-ripristino.ps1 -Rete 10.1.0.0/16 -DisattivaSospensione
#   .\installa-ripristino.ps1 -Rimuovi
# Solo caratteri ASCII: PowerShell 5.1.
param(
    [int]$Porta = 8002,
    [int]$PortaHttps = 8443,
    [switch]$Https,
    [string]$Rete = 'LocalSubnet',
    [string]$CartellaMotore = '',
    [switch]$DisattivaSospensione,
    [switch]$Rimuovi
)
$ErrorActionPreference = 'Stop'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Apri PowerShell come amministratore.' }
$nome = 'Esposti ATS - ripristino automatico'

if ($Rimuovi) {
    Unregister-ScheduledTask -TaskName $nome -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "  OK Attivita' '$nome' rimossa" -ForegroundColor Green
    return
}

# l'attivita' vecchia (solo inoltro, a ogni accesso) non serve piu'
Unregister-ScheduledTask -TaskName 'Esposti ATS - inoltro WSL' -Confirm:$false -ErrorAction SilentlyContinue

$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Password dell'utente che possiede WSL e Docker (serve per il ripristino anche senza accesso a Windows)"
$pw = $cred.GetNetworkCredential().Password

$script = Join-Path $PSScriptRoot 'ripristina-esposti.ps1'
$arg = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`" -Porta $Porta -PortaHttps $PortaHttps -Rete $Rete"
if ($Https) { $arg += ' -Https' }
if ($CartellaMotore) { $arg += " -CartellaMotore `"$CartellaMotore`"" }
$azione = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg

# 1) all'avvio del PC; 2) al risveglio dalla sospensione; 3) ogni 5 minuti (se qualcuno ferma qualcosa)
$t1 = New-ScheduledTaskTrigger -AtStartup
$t1.Delay = 'PT1M'
$ev = Get-CimClass -ClassName MSFT_TaskEventTrigger -Namespace Root/Microsoft/Windows/TaskScheduler
$t2 = New-CimInstance -CimClass $ev -ClientOnly
$t2.Subscription = '<QueryList><Query Id="0" Path="System"><Select Path="System">*[System[Provider[@Name=''Microsoft-Windows-Power-Troubleshooter''] and EventID=1]]</Select></Query></QueryList>'
$t2.Enabled = $true
$t3 = New-ScheduledTaskTrigger -Once -At ((Get-Date).Date) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)

$imp = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $nome -Action $azione -Trigger @($t1, $t2, $t3) -Settings $imp `
    -User $cred.UserName -Password $pw -RunLevel Highest -Force | Out-Null
$pw = $null
Write-Host "  OK Attivita' '$nome' registrata (avvio del PC, risveglio, ogni 5 minuti)" -ForegroundColor Green

if ($DisattivaSospensione) {
    & powercfg.exe /change standby-timeout-ac 0
    & powercfg.exe /change hibernate-timeout-ac 0
    Write-Host '  OK Sospensione e ibernazione disattivate (con alimentazione di rete)' -ForegroundColor Green
}

Start-ScheduledTask -TaskName $nome
Write-Host "  .. Prima esecuzione avviata. Il registro e' in $env:ProgramData\EspostiATS\ripristino.log" -ForegroundColor Cyan
