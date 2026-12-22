$ErrorActionPreference='Stop'
# AI Workflow 4 installation check. Read-only except the test run in a temporary folder and doctor.json.
$root=Split-Path (Split-Path $PSScriptRoot)
$py='C:\ProgramData\miniconda3\python.exe'
Push-Location $root
try {
  $checks=[ordered]@{}
  $expected=Get-Content -LiteralPath "$PSScriptRoot\Directory_List.txt"
  $checks['layout']=!@($expected | Where-Object {!(Test-Path -LiteralPath (Join-Path $root $_) -PathType Container)}).Count
  & $py -I -B '00_Platform\06_Python_Workers\pipeline.py' validate | Out-Null
  $checks['registry']=($LASTEXITCODE -eq 0)
  $reg=Get-Content "$PSScriptRoot\agents.json" -Raw -Encoding utf8 | ConvertFrom-Json
  $checks['roles']=$reg.roles.Count
  $checks['roleCards']=@(Get-ChildItem -Recurse -Filter '*.md' -Path '01_Research\00_Management\01_Agent_Roles','02_Software\00_Management\01_Agent_Roles','03_Education\00_Management\01_Agent_Roles','05_Management\01_Agent_Registry\roles').Count -eq $reg.roles.Count
  $ErrorActionPreference='Continue'
  $runs=foreach($f in 'test_pipeline','test_publisher','test_downloader','test_gitsync','test_services'){ [pscustomobject]@{name=$f;p=(Start-Process $py "-I -B 00_Platform\06_Python_Workers\$f.py" -WindowStyle Hidden -PassThru)} }
  foreach($r in $runs){ $null=$r.p.Handle; $r.p.WaitForExit(); $checks[$r.name]=($r.p.ExitCode -eq 0) }
  $ErrorActionPreference='Stop'
  $checks['desktop']=(Test-Path "$PSScriptRoot\Desktop\AI_Workflow.exe") -and (Get-Content "$PSScriptRoot\Desktop\ui-test.json" -Raw | ConvertFrom-Json).passed
  $doctor=& $py -I -B '00_Platform\06_Python_Workers\pipeline.py' doctor | Out-String | ConvertFrom-Json
  $svc=& $py -I -B '00_Platform\06_Python_Workers\services.py' status | ConvertFrom-Json
  foreach($n in $svc.PSObject.Properties){ $checks['service_'+$n.Name]=$n.Value }
  $flows=& $py -I -B '00_Platform\07_System_Configuration\n8n_flows.py' status | ConvertFrom-Json
  $checks['n8nFlowsActive']=@($flows.PSObject.Properties | Where-Object Value).Count
  $checks['claudeLogin']=$doctor.auth.claude.ok
  $checks['codexLogin']=$doctor.auth.codex.ok
  foreach($t in $doctor.tools.PSObject.Properties){ $checks['tool_'+$t.Name]=[bool]$t.Value }
  [pscustomobject]$checks | ConvertTo-Json
} finally { Pop-Location }
