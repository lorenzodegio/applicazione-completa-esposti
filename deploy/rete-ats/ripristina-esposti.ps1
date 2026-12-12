# ripristina-esposti.ps1 - controlla che Gestione Esposti ATS sia raggiungibile e, se non lo e', rimette a posto tutto:
# WSL, Docker, contenitori (applicazione e motore), inoltro delle porte e firewall. Se e' tutto a posto non fa nulla.
# Lo lanciano le attivita' pianificate create da installa-ripristino.ps1 (all'avvio, al risveglio, ogni 5 minuti);
# si puo' lanciare anche a mano in PowerShell come amministratore (con -Forza ripara comunque).
# Solo caratteri ASCII: PowerShell 5.1.
param(
    [int]$Porta = 8002,
    [int]$PortaHttps = 8443,
    [switch]$Https,
    [string]$Rete = 'LocalSubnet',
    [string]$Distro = '',
    [string]$CartellaMotore = '',   # vuoto: cerca "classificatore-esposti-v2" accanto alla cartella dell'applicazione
    [switch]$Forza
)
$ErrorActionPreference = 'Continue'
$LogDir = Join-Path $env:ProgramData 'EspostiATS'
$Log = Join-Path $LogDir 'ripristino.log'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
if ((Test-Path $Log) -and ((Get-Item $Log).Length -gt 2MB)) { Move-Item $Log "$Log.old" -Force }
function Scrivi($m) { Add-Content -Path $Log -Value ("{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) }

# una sola esecuzione alla volta
$mutex = New-Object System.Threading.Mutex($false, 'Global\EspostiRipristino')
if (-not $mutex.WaitOne(0)) { return }
try {
    $proto = if ($Https) { 'https' } else { 'http' }
    $pp = if ($Https) { $PortaHttps } else { $Porta }
    $repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    if (-not $CartellaMotore) {
        $c = Join-Path (Split-Path $repo -Parent) 'classificatore-esposti-v2'
        if (Test-Path (Join-Path $c 'docker-compose.yml')) { $CartellaMotore = $c }
    }

    function Test-Salute {
        try {
            [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
            $r = Invoke-WebRequest "${proto}://127.0.0.1:${pp}/api/v1/salute" -UseBasicParsing -TimeoutSec 8
            return ($r.StatusCode -eq 200)
        } catch { return $false }
    }
    function Get-Distro {
        if ($Distro) { return $Distro }
        $k = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss'
        $def = (Get-ItemProperty $k -ErrorAction SilentlyContinue).DefaultDistribution
        if ($def) { return (Get-ItemProperty (Join-Path $k $def)).DistributionName }
        return 'Ubuntu'
    }
    function Get-IpWsl([string]$d) {
        $o = (& wsl.exe -d $d hostname -I 2>$null) -join ' '
        $ip = ("$o" -replace "`0", '').Trim().Split(' ')[0]
        if ($ip -match '^\d+\.\d+\.\d+\.\d+$') { return $ip } else { return $null }
    }
    function Get-InoltroCorrente {
        $o = (& netsh interface portproxy show v4tov4) -join "`n"
        $m = [regex]::Match($o, "0\.0\.0\.0\s+$Porta\s+(\d+\.\d+\.\d+\.\d+)\s+$Porta")
        if ($m.Success) { return $m.Groups[1].Value } else { return $null }
    }
    function ToWslPath([string]$d, [string]$p) { ((& wsl.exe -d $d wslpath -a "$p" 2>$null) -join '').Trim() }

    $d = Get-Distro
    $ipNow = Get-IpWsl $d   # nota: se WSL era spento, questa chiamata lo avvia
    $firewallOk = [bool](Get-NetFirewallRule -DisplayName 'Esposti ATS (rete locale)*' -ErrorAction SilentlyContinue)
    $inoltroOk = $true
    $mirrored = $false
    $cfg = Join-Path $env:USERPROFILE '.wslconfig'
    if ((Test-Path $cfg) -and ((Get-Content $cfg -Raw) -match '(?im)^\s*networkingMode\s*=\s*mirrored')) { $mirrored = $true }
    if (-not $mirrored -and $ipNow) { $inoltroOk = ((Get-InoltroCorrente) -eq $ipNow) }

    if (-not $Forza -and (Test-Salute) -and $firewallOk -and $inoltroOk) { return }   # tutto a posto

    Scrivi "Problema rilevato (salute=$(Test-Salute) firewall=$firewallOk inoltro=$inoltroOk): ripristino in corso"

    # 1. WSL: un processo che lo tiene acceso anche senza nessuno collegato
    $viva = Get-CimInstance Win32_Process -Filter "Name='wsl.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match 'sleep infinity' }
    if (-not $viva) {
        Start-Process wsl.exe -ArgumentList @('-d', $d, '--exec', 'sleep', 'infinity') -WindowStyle Hidden
        Scrivi "WSL ($d) tenuto acceso"
        Start-Sleep 3
    }

    # 2. Docker
    function Docker-Pronto { (& wsl.exe -d $d -- docker info 2>&1 | Out-Null); return ($LASTEXITCODE -eq 0) }
    if (-not (Docker-Pronto)) {
        $dd = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
        if (Test-Path $dd) {
            Scrivi 'Docker non risponde: avvio Docker Desktop'
            & docker.exe desktop start 2>&1 | Out-Null
            if (-not (Get-Process 'Docker Desktop' -ErrorAction SilentlyContinue)) { Start-Process $dd }
        } else {
            Scrivi 'Docker non risponde: avvio il servizio docker in WSL'
            & wsl.exe -d $d -u root -- service docker start 2>&1 | Out-Null
        }
        for ($i = 0; $i -lt 60 -and -not (Docker-Pronto); $i++) { Start-Sleep 3 }
        if (-not (Docker-Pronto)) { Scrivi 'ERRORE: Docker non parte (vedi LEGGIMI-RETE.md, sezione Ripristino automatico)'; exit 1 }
        Scrivi 'Docker pronto'
    }

    # 3. contenitori (motore e applicazione)
    if ($CartellaMotore) {
        $pm = ToWslPath $d $CartellaMotore
        $r = & wsl.exe -d $d --cd $pm -- docker compose up -d 2>&1 | Out-String
        Scrivi "Motore: docker compose up -d in $CartellaMotore ($(($r -split "`n" | Select-Object -Last 1).Trim()))"
    } else { Scrivi 'Motore: cartella non trovata, non avviato (parametro -CartellaMotore)' }
    $pa = ToWslPath $d $PSScriptRoot
    $profilo = ''
    if ((Get-Content (Join-Path $PSScriptRoot '.env') -ErrorAction SilentlyContinue) -match 'motore-finto') { $profilo = '--profile finto' }
    $cmd = "docker network inspect esposti_interna >/dev/null 2>&1 || docker network create --internal esposti_interna >/dev/null; docker compose --env-file .env $profilo up -d"
    $r = & wsl.exe -d $d --cd $pa -- sh -c $cmd 2>&1 | Out-String
    Scrivi "Applicazione: docker compose up -d ($(($r -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 1).Trim()))"

    # 4. inoltro delle porte e firewall
    $args2 = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot 'abilita-rete-ats.ps1'), '-Porta', $Porta, '-PortaHttps', $PortaHttps, '-Rete', $Rete)
    if ($Https) { $args2 += '-Https' }
    $o = & powershell.exe @args2 2>&1 | Out-String
    Scrivi 'Inoltro porte e firewall riallineati'

    # 5. verifica finale
    $ok = $false
    for ($i = 0; $i -lt 40 -and -not $ok; $i++) { $ok = Test-Salute; if (-not $ok) { Start-Sleep 3 } }
    if ($ok) { Scrivi 'RIPRISTINATO: l''applicazione risponde' } else { Scrivi 'ERRORE: l''applicazione non risponde dopo il ripristino (controlla ./stato.sh in WSL)'; exit 1 }
} finally {
    $mutex.ReleaseMutex()
}
