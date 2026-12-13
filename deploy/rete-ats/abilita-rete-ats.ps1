# abilita-rete-ats.ps1 - rende raggiungibile dalla rete ATS l'applicazione che gira in Docker dentro WSL.
# Da lanciare in PowerShell di WINDOWS come amministratore (solo caratteri ASCII: PowerShell 5.1).
#   .\abilita-rete-ats.ps1                       HTTP, porta 8002, solo la sottorete locale del PC
#   .\abilita-rete-ats.ps1 -Https                HTTPS, porta 8443 (e 8002 che reindirizza)
#   .\abilita-rete-ats.ps1 -Rete 10.1.0.0/16     limita l'accesso a quella rete (consigliato)
#   .\abilita-rete-ats.ps1 -SoloInoltro          riallinea solo l'inoltro verso WSL (dopo un riavvio di WSL)
#   .\abilita-rete-ats.ps1 -InstallaAttivita     come sopra e riallinea l'inoltro a ogni accesso a Windows
#   .\abilita-rete-ats.ps1 -Rimuovi              toglie regole firewall, inoltro e attivita'
param(
    [int]$Porta = 8002,
    [int]$PortaHttps = 8443,
    [switch]$Https,
    [string]$Rete = 'LocalSubnet',
    [switch]$SoloInoltro,
    [switch]$InstallaAttivita,
    [switch]$Rimuovi
)
$ErrorActionPreference = 'Stop'
function Info($m) { Write-Host "  .. $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "  OK $m" -ForegroundColor Green }
function Warn($m) { Write-Host "  !! $m" -ForegroundColor Yellow }

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Apri PowerShell come amministratore.' }

$porte = @($Porta)
if ($Https) { $porte += $PortaHttps }
$nomeRegola = 'Esposti ATS (rete locale)'
$nomeAttivita = 'Esposti ATS - inoltro WSL'

if ($Rimuovi) {
    Get-NetFirewallRule -DisplayName "$nomeRegola*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    foreach ($p in @($Porta, $PortaHttps)) { [void](& netsh interface portproxy delete v4tov4 listenport=$p listenaddress=0.0.0.0 2>&1) }
    Unregister-ScheduledTask -TaskName $nomeAttivita -Confirm:$false -ErrorAction SilentlyContinue
    Ok 'Regole firewall, inoltro e attivita'' rimossi'
    return
}

# --- 1. WSL: modalita' di rete ---
$cfg = Join-Path $env:USERPROFILE '.wslconfig'
$mirrored = (Test-Path $cfg) -and ((Get-Content $cfg -Raw) -match '(?im)^\s*networkingMode\s*=\s*mirrored')
if ($mirrored) {
    Ok 'WSL in modalita'' "mirrored": le porte di Docker sono gia'' quelle di Windows (nessun inoltro da configurare)'
    try {
        Set-NetFirewallHyperVVMSetting -Name '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -DefaultInboundAction Allow
        Ok 'Firewall Hyper-V: connessioni in ingresso verso WSL consentite'
    } catch { Warn "Firewall Hyper-V non configurato ($($_.Exception.Message)): se i colleghi non si collegano, vedi LEGGIMI-RETE.md" }
} else {
    $out = (& wsl.exe hostname -I) 2>&1
    $ip = ("$out" -replace "`0", '').Trim().Split(' ')[0]
    if ($ip -notmatch '^\d+\.\d+\.\d+\.\d+$') { throw "Non riesco a leggere l'indirizzo di WSL (risposta: '$out'). WSL e Docker sono avviati?" }
    foreach ($p in $porte) {
        [void](& netsh interface portproxy delete v4tov4 listenport=$p listenaddress=0.0.0.0 2>&1)
        $r = & netsh interface portproxy add v4tov4 listenport=$p listenaddress=0.0.0.0 connectport=$p connectaddress=$ip 2>&1
        if ($LASTEXITCODE -ne 0) { throw "inoltro della porta $p non riuscito: $r" }
        Ok "Inoltro 0.0.0.0:$p -> WSL $ip`:$p"
    }
    Warn 'L''indirizzo di WSL cambia ogni volta che WSL si riavvia: se i colleghi non si collegano piu'', rilancia con -SoloInoltro (o usa -InstallaAttivita).'
}

if ($SoloInoltro) { return }

# --- 2. firewall di Windows ---
Get-NetFirewallRule -DisplayName "$nomeRegola*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
foreach ($p in $porte) {
    [void](New-NetFirewallRule -DisplayName "$nomeRegola - porta $p" -Direction Inbound -Protocol TCP -LocalPort $p `
        -Action Allow -Profile Domain, Private -RemoteAddress $Rete)
    Ok "Firewall: porta $p aperta in ingresso ($Rete, profili Dominio e Privato)"
}
Warn 'Se la rete di questo PC e'' classificata "Pubblica" il firewall non la apre: cambiala in "Privata" o "Dominio".'

# --- 3. attivita' pianificata per riallineare l'inoltro ---
if ($InstallaAttivita) {
    if ($mirrored) { Info 'Modalita'' mirrored: l''attivita'' non serve.' }
    else {
        $script = $MyInvocation.MyCommand.Path
        $azione = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -SoloInoltro -Porta $Porta -PortaHttps $PortaHttps $(if ($Https) { '-Https' })"
        $trigger = New-ScheduledTaskTrigger -AtLogOn
        $princ = New-ScheduledTaskPrincipal -UserId $env:USERNAME -RunLevel Highest
        Register-ScheduledTask -TaskName $nomeAttivita -Action $azione -Trigger $trigger -Principal $princ -Force | Out-Null
        Ok "Attivita' '$nomeAttivita' registrata (a ogni accesso a Windows)"
    }
}

# --- 4. indirizzi da dare ai colleghi ---
$proto = if ($Https) { 'https' } else { 'http' }
$pp = if ($Https) { $PortaHttps } else { $Porta }
$nome = [System.Net.Dns]::GetHostEntry('').HostName
Write-Host ''
Write-Host 'Indirizzi da comunicare ai colleghi (stessa rete ATS o VPN):' -ForegroundColor Green
Write-Host "  ${proto}://${nome}:${pp}/   (accesso: ${proto}://${nome}:${pp}/login)"
Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' -and $_.InterfaceAlias -notmatch 'WSL|vEthernet|Loopback|Docker' } |
    ForEach-Object { Write-Host "  ${proto}://$($_.IPAddress):${pp}/" }
