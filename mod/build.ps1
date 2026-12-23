# Builds ControlSwitch.dll and ControlExplorer.dll next to this script. Installs nothing.
#
#   .\build.ps1 -Csc <path to csc.exe> [-GameDir <game folder>]
#
# Needs BepInEx 5 (5.4.23.5 was used) installed in the game folder, and the C# compiler from the NuGet package
# Microsoft.Net.Compilers.Toolset (4.14.0 was used): tasks\net472\csc.exe.
param(
    [Parameter(Mandatory = $true)][string]$Csc,
    [string]$GameDir = $(if ($env:NUCLEARES_DIR) { $env:NUCLEARES_DIR } else { 'C:\Program Files (x86)\Steam\steamapps\common\Nuclear Last Darkness' })
)
$ErrorActionPreference = 'Stop'

# Only Unity and .NET libraries and BepInEx. The game's own code is not referenced.
$managed = Join-Path $GameDir 'Nucleares_Data\Managed'
$references = @('mscorlib', 'netstandard', 'System', 'System.Core', 'UnityEngine', 'UnityEngine.CoreModule', 'UnityEngine.AIModule', 'UnityEngine.PhysicsModule' | ForEach-Object { "/reference:$managed\$_.dll" })
$references += "/reference:$GameDir\BepInEx\core\BepInEx.dll"

foreach ($name in 'ControlSwitch', 'ControlExplorer') {
    $sources = if ($name -eq 'ControlSwitch') { 'ControlSwitch.cs', 'AnyControl.cs', 'Walking.cs', 'ControlServer.cs' } else { "$name.cs" }
    & $Csc /nologo /noconfig /nostdlib+ /target:library /langversion:7.3 /optimize+ /warn:4 "/out:$PSScriptRoot\$name.dll" $references ($sources | ForEach-Object { "$PSScriptRoot\$_" })
    if ($LASTEXITCODE -ne 0) { throw "$name did not compile" }
    "$name.dll $((Get-FileHash "$PSScriptRoot\$name.dll").Hash)"
}
