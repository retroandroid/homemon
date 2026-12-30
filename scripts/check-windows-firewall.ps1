$ErrorActionPreference = 'Stop'
$state = Join-Path $env:RUNNER_TEMP ('homemon-firewall-' + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $state | Out-Null
$address = uv run --no-sync python -c "from homemon.agent.desktop_host import lan_addresses; print(lan_addresses()[0])"
if ($LASTEXITCODE -ne 0) { throw 'The runner needs a private IPv4 address.' }
$adapter = Get-NetIPAddress -AddressFamily IPv4 -IPAddress $address
$category = (Get-NetConnectionProfile -InterfaceIndex $adapter.InterfaceIndex).NetworkCategory
if ($category -notin @('Private', 'Public')) { throw "Unexpected runner network profile: $category" }
try {
    if ($category -eq 'Public') {
        Set-NetConnectionProfile -InterfaceIndex $adapter.InterfaceIndex -NetworkCategory Private
    }
    uv run --no-sync python scripts/windows-firewall-smoke.py $state $address
    if ($LASTEXITCODE -ne 0) { throw 'The Windows firewall button test failed.' }

    $expected = Get-Content -Raw (Join-Path $state 'expected.json') | ConvertFrom-Json
    $rules = @(Get-NetFirewallRule -DisplayName $expected.name)
    if ($rules.Count -ne 1) { throw "Expected one firewall rule after two clicks, got $($rules.Count)." }
    $rule = $rules[0]
    if ($rule.Profile -ne 'Private' -or $rule.Direction -ne 'Inbound' -or
        $rule.Action -ne 'Allow' -or $rule.Enabled -ne 'True' -or $rule.EdgeTraversalPolicy -ne 'Block') {
        throw 'Unexpected firewall rule action, scope, or profile.'
    }
    $addresses = $rule | Get-NetFirewallAddressFilter
    $ports = $rule | Get-NetFirewallPortFilter
    if (@($addresses.LocalAddress).Count -ne 1 -or $addresses.LocalAddress -ne $expected.address -or
        @($addresses.RemoteAddress).Count -ne 1 -or
        $addresses.RemoteAddress -notin @($expected.subnet, $expected.subnet_mask) -or
        $ports.Protocol -notin @('TCP', '6') -or $ports.LocalPort -ne [string]$expected.port) {
        throw 'The firewall filters did not match the HomeMon listener and subnet.'
    }
    Write-Host 'HomeMon button created and reused one correctly scoped Windows Firewall rule.'
} finally {
    $expectedFile = Join-Path $state 'expected.json'
    if (Test-Path $expectedFile) {
        $expected = Get-Content -Raw $expectedFile | ConvertFrom-Json
        Get-NetFirewallRule -DisplayName $expected.name -ErrorAction SilentlyContinue |
            Remove-NetFirewallRule
    }
    if ($category -eq 'Public') {
        Set-NetConnectionProfile -InterfaceIndex $adapter.InterfaceIndex -NetworkCategory Public
    }
    Remove-Item -Recurse -Force -Path $state
}
