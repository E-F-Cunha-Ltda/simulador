<#
.SYNOPSIS
  Publica o simulador na VPS-02. É a ÚNICA forma de fazer deploy neste repositório.

.DESCRIPTION
  Roda a partir do worktree da sessão, na branch sessao/<tarefa>, com a árvore limpa.
  Aplica, nesta ordem, os itens 5 e 6 de AGENTS.md ("Sessões paralelas"):

    5a. adquire a trava atômica em <git-common-dir>/deploy-producao.lock (mkdir);
        se a trava já existir, para e avisa o usuário, sem removê-la;
    5b. git fetch e rebase sobre origin/main;
    5c. em conflito, para e mostra os arquivos; não escolhe lado nem descarta intenção;
    5d. exige a tag producao e confirma com git merge-base --is-ancestor que o commit
        em produção é ancestral do candidato; se não for, aborta;
    5e. roda build-push.ps1 (as cinco imagens do simulador) e a suíte completa do gerador;
    5f. integra na main com push normal (sem force), atualiza o worktree principal por
        fast-forward e só então executa o deploy, a partir da main limpa;
    6.  em sucesso, move a tag producao para o commit publicado, libera a trava e informa
        o que foi publicado. Em falha, libera a trava sem mover a tag.

  A trava abandonada NÃO é removida por este script: só o usuário pode autorizar a remoção.
  Este script não faz `git reset --hard`, não usa force em push e não faz checkout/restore/
  stash/clean de alterações alheias.

  Saída: 0 = publicado; 1 = falha (a trava própria é liberada); 2 = trava já existia.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$BranchPrincipal = 'main'
$TagProducao = 'producao'
$EtapasDeploy = @('Images', 'Env', 'Units', 'Up')

$script:TravaAdquirida = $false
$script:DeployRemotoConcluido = $false
$script:TagAtualizada = $false
$script:Token = [guid]::NewGuid().ToString('N')

function Write-Passo {
    param([string]$Texto)
    Write-Host ''
    Write-Host "==> $Texto"
}

function Get-GitText {
    param([string]$Diretorio, [string[]]$Argumentos)
    $bruto = & git -C $Diretorio @Argumentos 2>&1
    $codigo = $LASTEXITCODE
    $texto = (@($bruto) | ForEach-Object { "$_" }) -join "`n"
    if ($codigo -ne 0) {
        throw "git $($Argumentos -join ' ') falhou (exit $codigo): $texto"
    }
    return $texto.Trim()
}

function Invoke-Git {
    param([string]$Diretorio, [string[]]$Argumentos)
    & git -C $Diretorio @Argumentos
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Argumentos -join ' ') falhou (exit $LASTEXITCODE)"
    }
}

function Test-Ancestralidade {
    param([string]$Diretorio, [string]$Ancestral, [string]$Descendente)
    & git -C $Diretorio merge-base --is-ancestor $Ancestral $Descendente 2>$null
    $codigo = $LASTEXITCODE
    if ($codigo -eq 0) { return $true }
    if ($codigo -eq 1) { return $false }
    throw "git merge-base --is-ancestor falhou (exit $codigo)"
}

function Get-MainWorktree {
    param([string]$Diretorio, [string]$Branch)
    $linhas = @(& git -C $Diretorio worktree list --porcelain)
    if ($LASTEXITCODE -ne 0) { throw 'git worktree list falhou' }
    $caminho = $null
    $ref = $null
    foreach ($linha in ($linhas + '')) {
        $texto = [string]$linha
        if ($texto -eq '') {
            if ($caminho -and $ref -eq "refs/heads/$Branch") {
                return (Resolve-Path -LiteralPath $caminho).Path
            }
            $caminho = $null
            $ref = $null
        } elseif ($texto.StartsWith('worktree ')) {
            $caminho = $texto.Substring(9)
        } elseif ($texto.StartsWith('branch ')) {
            $ref = $texto.Substring(7)
        }
    }
    throw "nenhum worktree com a branch ${Branch}: o deploy precisa do checkout principal da $Branch"
}

function Invoke-Externo {
    param([string]$Descricao, [string]$Executavel, [string[]]$Argumentos, [string]$Diretorio)
    Write-Host "==> $Descricao"
    Push-Location -LiteralPath $Diretorio
    try {
        & $Executavel @Argumentos
        $codigo = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($codigo -ne 0) { throw "$Descricao falhou (exit $codigo)" }
}

function Enter-DeployLock {
    param([string]$Branch, [string]$Commit)
    try {
        # mkdir é atômico no sistema de arquivos: um segundo processo recebe EEXIST.
        # Sem -Force: New-Item falha se o diretório já existir.
        New-Item -ItemType Directory -Path $script:LockDir -ErrorAction Stop | Out-Null
    } catch {
        if (Test-Path -LiteralPath $script:LockDir -PathType Container) {
            Write-Host ''
            Write-Host "TRAVA DE DEPLOY OCUPADA: $($script:LockDir)" -ForegroundColor Yellow
            $dono = Join-Path $script:LockDir 'dono.json'
            if (Test-Path -LiteralPath $dono -PathType Leaf) {
                try { Write-Host (Get-Content -LiteralPath $dono -Raw) }
                catch { Write-Host '(dono.json ilegível)' }
            }
            Write-Host 'Pare aqui e avise o usuário. A trava pode ser de outra sessão ou estar abandonada.'
            Write-Host 'Este script NÃO remove trava existente: a remoção de trava abandonada só pode ser feita com autorização do usuário.'
            return $false
        }
        throw
    }
    $script:TravaAdquirida = $true
    $dono = [ordered]@{
        token      = $script:Token
        worktree   = $script:Worktree
        branch     = $Branch
        commit     = $Commit
        host       = $env:COMPUTERNAME
        pid        = $PID
        started_at = (Get-Date).ToUniversalTime().ToString('o')
    }
    Set-Content -LiteralPath (Join-Path $script:LockDir 'dono.json') -Value ($dono | ConvertTo-Json) -Encoding utf8
    return $true
}

function Exit-DeployLock {
    if (-not $script:TravaAdquirida) { return }
    $dono = Join-Path $script:LockDir 'dono.json'
    try {
        if (-not (Test-Path -LiteralPath $dono -PathType Leaf)) {
            Write-Warning "trava sem dono.json; NÃO será removida: $($script:LockDir)"
            return
        }
        $meta = Get-Content -LiteralPath $dono -Raw | ConvertFrom-Json
        if ($meta.token -ne $script:Token) {
            Write-Warning "a trava mudou de dono; NÃO será removida: $($script:LockDir)"
            return
        }
        Remove-Item -LiteralPath $script:LockDir -Recurse -Force
        $script:TravaAdquirida = $false
        Write-Host "==> trava liberada: $($script:LockDir)"
    } catch {
        Write-Warning "NÃO foi possível liberar a trava $($script:LockDir): $($_.Exception.Message). Só remova com autorização do usuário."
    }
}

# --- localizar o repositório e validar a sessão (leitura apenas) --------------------------------

$topoBruto = & git rev-parse --show-toplevel 2>$null
if ($LASTEXITCODE -ne 0 -or -not $topoBruto) {
    Write-Host 'ERRO: este script precisa ser executado dentro de um worktree git.'
    exit 1
}
$script:Worktree = (Resolve-Path -LiteralPath (($topoBruto | Select-Object -First 1).Trim())).Path

$comumBruto = & git -C $script:Worktree rev-parse --path-format=absolute --git-common-dir
if ($LASTEXITCODE -ne 0 -or -not $comumBruto) {
    Write-Host 'ERRO: não foi possível descobrir o git-common-dir.'
    exit 1
}
$script:CommonDir = (Resolve-Path -LiteralPath (($comumBruto | Select-Object -First 1).Trim())).Path
$script:LockDir = Join-Path $script:CommonDir 'deploy-producao.lock'

$branchBruto = & git -C $script:Worktree symbolic-ref --quiet --short HEAD 2>$null
if ($LASTEXITCODE -ne 0 -or -not $branchBruto) {
    Write-Host 'ERRO: HEAD destacado. O deploy parte de um worktree na branch sessao/<tarefa>.'
    exit 1
}
$branch = (($branchBruto | Select-Object -First 1) + '').Trim()
if ($branch -notmatch '^sessao/[A-Za-z0-9][A-Za-z0-9._-]*$') {
    Write-Host "ERRO: a sessão está na branch '$branch'. Cada sessão trabalha em sessao/<tarefa>; a $BranchPrincipal é só integração/deploy."
    exit 1
}

$commitInicial = (& git -C $script:Worktree rev-parse HEAD).Trim()
if (-not (Enter-DeployLock -Branch $branch -Commit $commitInicial)) { exit 2 }

$codigo = 1
$resumo = $null
try {
    Write-Passo "trava de deploy obtida: $($script:LockDir)"

    $sujo = Get-GitText $script:Worktree @('status', '--porcelain=v1')
    if ($sujo) {
        throw "o worktree tem alterações pendentes; faça commit apenas dos arquivos da tarefa antes de publicar:`n$sujo"
    }

    # --- 5b: fetch e rebase sobre a branch principal atualizada --------------------------------
    Write-Passo "git fetch --prune origin e rebase de $branch sobre origin/$BranchPrincipal"
    Invoke-Git $script:Worktree @('fetch', '--prune', 'origin')
    & git -C $script:Worktree rebase "origin/$BranchPrincipal"
    $rebaseCodigo = $LASTEXITCODE
    if ($rebaseCodigo -ne 0) {
        $conflitos = @(& git -C $script:Worktree diff --name-only --diff-filter=U)
        if ($conflitos.Count -gt 0) {
            Write-Host ''
            Write-Host 'CONFLITO DE REBASE:'
            $conflitos | ForEach-Object { Write-Host "  $_" }
            throw ("o rebase parou em conflito. Ele foi deixado em curso de propósito. " +
                "Preserve as duas intenções; se houver dúvida, pergunte ao usuário antes de escolher. " +
                "Depois de resolver: git add <arquivos>; git rebase --continue; e rode este script de novo.")
        }
        throw "git rebase origin/$BranchPrincipal falhou (exit $rebaseCodigo); o estado foi deixado como está."
    }

    $candidato = Get-GitText $script:Worktree @('rev-parse', 'HEAD')

    # --- 5d: o que está em produção é ancestral do candidato? ---------------------------------
    & git -C $script:Worktree rev-parse --verify --quiet "refs/tags/$TagProducao" 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw ("a tag $TagProducao não existe. Sem ela não há como confirmar que o commit em produção é ancestral do candidato. " +
            "Peça ao usuário para estabelecer a linha de base (tag $TagProducao) do commit que está em produção; não a invente.")
    }
    $tagAnteriorObj = Get-GitText $script:Worktree @('rev-parse', "refs/tags/$TagProducao")
    $producao = Get-GitText $script:Worktree @('rev-parse', "refs/tags/$TagProducao^{commit}")
    if (-not (Test-Ancestralidade -Diretorio $script:Worktree -Ancestral $producao -Descendente $candidato)) {
        throw "o commit em produção ($producao) NÃO é ancestral do candidato ($candidato): deploy abortado; a tag $TagProducao não foi movida."
    }
    Write-Passo "produção ($TagProducao $($producao.Substring(0, [Math]::Min(12, $producao.Length)))) é ancestral do candidato $candidato"

    $sujo = Get-GitText $script:Worktree @('status', '--porcelain=v1')
    if ($sujo) { throw "o worktree não está limpo depois do rebase:`n$sujo" }

    # --- 5e: build e testes -------------------------------------------------------------------
    $python = Join-Path $script:Worktree '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw "falta .venv no worktree da sessão. Crie a junção (diretório ignorado pelo git): New-Item -ItemType Junction -Path '$($script:Worktree)\.venv' -Target <worktree-principal>\.venv"
    }
    $pwsh = (Get-Process -Id $PID).Path
    Invoke-Externo -Descricao 'build das imagens do simulador (build-push.ps1)' -Executavel $pwsh `
        -Argumentos @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', (Join-Path $script:Worktree 'deploy\vps02\scripts\build-push.ps1')) `
        -Diretorio $script:Worktree
    Invoke-Externo -Descricao 'testes completos do gerador (pytest tools\synthetic_clouds\tests)' -Executavel $python `
        -Argumentos @('-m', 'pytest', 'tools\synthetic_clouds\tests', '-p', 'no:cacheprovider', '-q') `
        -Diretorio $script:Worktree

    $sujo = Get-GitText $script:Worktree @('status', '--porcelain=v1')
    if ($sujo) { throw "build/testes deixaram alterações no worktree; nada será integrado nem publicado:`n$sujo" }

    # --- 5f: integrar na main e só então fazer deploy, a partir dela e sem pendências ----------
    Invoke-Git $script:Worktree @('fetch', '--prune', 'origin', $BranchPrincipal)
    $remoteMain = Get-GitText $script:Worktree @('rev-parse', "refs/remotes/origin/$BranchPrincipal")
    if (-not (Test-Ancestralidade -Diretorio $script:Worktree -Ancestral $remoteMain -Descendente $candidato)) {
        throw "origin/$BranchPrincipal avançou durante o build/testes. Nada foi integrado nem publicado; rode de novo para refazer o rebase sobre a main atual."
    }

    $mainPath = Get-MainWorktree -Diretorio $script:Worktree -Branch $BranchPrincipal
    if ($mainPath -eq $script:Worktree) { throw "o worktree principal da $BranchPrincipal não pode ser o worktree da sessão" }
    $branchMain = (& git -C $mainPath symbolic-ref --quiet --short HEAD 2>$null)
    if ($LASTEXITCODE -ne 0 -or "$branchMain".Trim() -ne $BranchPrincipal) {
        throw "o worktree $mainPath não está na branch $BranchPrincipal; nada foi integrado nem publicado."
    }
    $sujoMain = Get-GitText $mainPath @('status', '--porcelain=v1')
    if ($sujoMain) {
        throw "o worktree principal $mainPath tem alterações pendentes; NÃO toque nelas. Nada foi integrado nem publicado:`n$sujoMain"
    }
    $mainHead = Get-GitText $mainPath @('rev-parse', 'HEAD')
    if (-not (Test-Ancestralidade -Diretorio $mainPath -Ancestral $mainHead -Descendente $candidato)) {
        throw "a $BranchPrincipal local ($mainHead) tem trabalho que não está no candidato $candidato; integração manual necessária; nada foi publicado."
    }

    Write-Passo "integrar $($candidato.Substring(0, 12)) na $BranchPrincipal (push normal, sem force)"
    $refspec = '{0}:refs/heads/{1}' -f $candidato, $BranchPrincipal
    & git -C $script:Worktree push origin $refspec
    if ($LASTEXITCODE -ne 0) { throw "o push normal para $BranchPrincipal foi rejeitado (exit $LASTEXITCODE); nada foi publicado e a tag $TagProducao não foi movida." }
    Invoke-Git $script:Worktree @('fetch', '--prune', 'origin', $BranchPrincipal)
    $remoteDepois = Get-GitText $script:Worktree @('rev-parse', "refs/remotes/origin/$BranchPrincipal")
    if ($remoteDepois -ne $candidato) { throw "origin/$BranchPrincipal não aponta para o candidato depois do push; nada foi publicado." }

    Write-Passo "fast-forward do worktree principal da ${BranchPrincipal}: $mainPath"
    & git -C $mainPath merge --ff-only $candidato
    if ($LASTEXITCODE -ne 0) { throw "não foi possível fazer fast-forward da $BranchPrincipal em $mainPath; o push já ocorreu, mas o deploy NÃO foi feito e a tag $TagProducao não foi movida." }
    if ((Get-GitText $mainPath @('rev-parse', 'HEAD')) -ne $candidato) { throw "a $BranchPrincipal não está no commit candidato; deploy abortado." }
    $sujoMain = Get-GitText $mainPath @('status', '--porcelain=v1')
    if ($sujoMain) { throw "a $BranchPrincipal ficou com alterações pendentes; o deploy não será feito a partir dela. Nada foi publicado:`n$sujoMain" }

    $tagCurto = Get-GitText $mainPath @('rev-parse', '--short=8', $candidato)
    Write-Passo "deploy a partir da $BranchPrincipal limpa, commit $candidato (tag das imagens: $tagCurto)"

    $deployPs1 = Join-Path $mainPath 'deploy\vps02\scripts\deploy.ps1'
    foreach ($acao in $EtapasDeploy) {
        $argumentos = @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $deployPs1, '-Action', $acao, '-SimTag', $tagCurto)
        if ($acao -eq 'Images') { $argumentos += '-OnlySimulatorImages' }
        Invoke-Externo -Descricao "deploy.ps1 -Action $acao (a partir da $BranchPrincipal)" -Executavel $pwsh -Argumentos $argumentos -Diretorio $mainPath
    }
    $script:DeployRemotoConcluido = $true

    if ((Get-GitText $mainPath @('rev-parse', 'HEAD')) -ne $candidato) { throw "a $BranchPrincipal mudou durante o deploy; o commit publicado não é mais o HEAD. A tag $TagProducao NÃO foi movida." }
    $sujoMain = Get-GitText $mainPath @('status', '--porcelain=v1')
    if ($sujoMain) { throw "a $BranchPrincipal deixou de estar limpa durante o deploy; a tag $TagProducao NÃO foi movida:`n$sujoMain" }

    # --- 6: registrar o commit publicado (só depois do sucesso do deploy) ---------------------
    Write-Passo "registrar a tag $TagProducao em $candidato"
    # update-ref com o valor antigo esperado: atômico e recusa se a tag tiver mudado de dono.
    & git -C $mainPath update-ref "refs/tags/$TagProducao" $candidato $tagAnteriorObj
    if ($LASTEXITCODE -ne 0) { throw "não foi possível mover a tag $TagProducao; o deploy remoto terminou, mas o registro falhou." }
    if ((Get-GitText $mainPath @('rev-parse', "refs/tags/$TagProducao^{commit}")) -ne $candidato) { throw "a tag $TagProducao não aponta para $candidato depois da atualização." }
    $script:TagAtualizada = $true

    $resumo = "PUBLICADO: $tagCurto ($candidato) na $BranchPrincipal; tag $TagProducao registrada neste commit; etapas: $($EtapasDeploy -join ', ')."
    $codigo = 0
} catch {
    Write-Host ''
    Write-Host "FALHA: $($_.Exception.Message)" -ForegroundColor Red
    if ($script:DeployRemotoConcluido -and -not $script:TagAtualizada) {
        Write-Host "ATENÇÃO: o deploy remoto terminou, mas o registro da tag $TagProducao falhou. Verifique refs/tags/$TagProducao antes de qualquer nova tentativa." -ForegroundColor Yellow
    } elseif (-not $script:DeployRemotoConcluido) {
        Write-Host "O deploy NÃO foi concluído: a tag $TagProducao NÃO foi movida. A trava própria será liberada agora."
    }
    $codigo = 1
} finally {
    Exit-DeployLock
}

if ($codigo -eq 0 -and $resumo) {
    Write-Host ''
    Write-Host $resumo -ForegroundColor Green
}
exit $codigo
