[CmdletBinding()]
param([ValidatePattern('^[RSE][0-9]{2}$')][string]$Role)
$ErrorActionPreference='Stop'
$root=Split-Path (Split-Path $PSScriptRoot)
$id=[Security.Principal.WindowsIdentity]::GetCurrent()
$p=[Security.Principal.WindowsPrincipal]::new($id)
if(!$Role -or $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) -or ($id.Name.Split('\')[-1] -ne "WF_$Role")){
  [pscustomobject]@{verified=$false;status='NOT_TESTED';reason='Run as an approved dedicated WF_<role> identity. No permissions changed.'} | ConvertTo-Json
  return
}
$dirs=@('01_Research','02_Software','03_Education')
$own=$dirs['RSE'.IndexOf([string]$Role[0])]
$readable=@(foreach($d in $dirs){
  try{Get-ChildItem -LiteralPath (Join-Path $root $d) -ErrorAction Stop | Out-Null; $d}
  catch [UnauthorizedAccessException]{continue}
})
[pscustomobject]@{role=$Role;verified=$false;department_listing_only=($own -in $readable -and $readable.Count -eq 1);status='READ_ONLY_PRECHECK';pending='Approved per-project write, immutable input and junction probes'} | ConvertTo-Json
