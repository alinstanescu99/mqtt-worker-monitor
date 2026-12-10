param(
    [string]$IdentityFile,
    [string]$Command
)

$ErrorActionPreference = "Stop"
$containerName = "kali-ssh"
$sshPort = 2222

if (-not $IdentityFile) {
    $IdentityFile = Join-Path $HOME ".ssh\kali-docker"
}

if (-not (Test-Path -LiteralPath $IdentityFile)) {
    throw "SSH private key not found: $IdentityFile"
}

$containerState = & docker inspect --format '{{.State.Status}}' $containerName 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "Docker container '$containerName' was not found. Start its existing Compose project first."
}

if ($containerState -ne "running") {
    & docker start $containerName
    if ($LASTEXITCODE -ne 0) {
        throw "Could not start Docker container '$containerName'."
    }
}

$sshArguments = @(
    "-i", $IdentityFile,
    "-o", "IdentitiesOnly=yes",
    "-p", "$sshPort",
    "dev@127.0.0.1"
)
if ($Command) {
    $sshArguments += $Command
}

& ssh.exe @sshArguments
exit $LASTEXITCODE
