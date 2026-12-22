$ErrorActionPreference='Stop'
$base='C:\ProgramData\miniconda3'
$os=Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$details=[ordered]@{
 time=(Get-Date -Format o)
 system="$($os.ProductName) $($os.CurrentBuild).$($os.UBR)"
 cpu=(Get-ItemProperty 'HKLM:\HARDWARE\DESCRIPTION\System\CentralProcessor\0').ProcessorNameString.Trim()
 logical_threads=[Environment]::ProcessorCount
 ram_gib=[math]::Round([double](Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue).TotalPhysicalMemory/1GB,1)
 free_gib=[math]::Round((Get-PSDrive D).Free/1GB,1)
}
if(!$details.ram_gib -and $PSVersionTable.PSVersion.Major -ge 7){$details.ram_limit_gib=[math]::Round([GC]::GetGCMemoryInfo().TotalAvailableMemoryBytes/1GB,1);$details.ram_gib=$null}
$tools=[ordered]@{}
foreach($cmd in 'node','npm.cmd','pnpm.cmd','git','python','conda','claude','codex.cmd','nvidia-smi','gdalinfo','nvcc','docker','wsl'){
 $bin=Get-Command $cmd -ErrorAction SilentlyContinue | Select-Object -First 1
 if(!$bin){$tools[$cmd]=$null;continue}
 $arglist=@('--version')
 if($cmd -eq 'nvidia-smi'){$arglist=@('--query-gpu=name,driver_version,memory.total','--format=csv,noheader')}
 if($cmd -eq 'wsl'){$tools[$cmd]=@{path=$bin.Source;version='CLI only, distribution not verified'};continue}
 try{$v=@(& $bin.Source @arglist 2>$null)[0]
 if($LASTEXITCODE -ne 0){$v=$null}}catch{$v=$null}
 $tools[$cmd]=@{path=$bin.Source;version=$v}
}
$details.tools=$tools
$details.services=@(Get-Service -Name '*postgres*','*docker*','*n8n*','*paperclip*' -ErrorAction SilentlyContinue | Select-Object Name,Status)
$details.qgis=@(Get-ChildItem 'C:\Program Files\QGIS*\bin\qgis-bin.exe' -ErrorAction SilentlyContinue | ForEach-Object FullName)
$details.ffmpeg=(& "$base\envs\podcast-video\Library\bin\ffmpeg.exe" -version | Select-Object -First 1)
$inspect=@'
import sys,importlib.metadata as m,json
keep='python-pptx numpy scipy cupy torch rasterio gdal manim faster-whisper matplotlib pillow jsonschema playwright pywin32'.split()
print(json.dumps(dict(executable=sys.executable,version=sys.version.split()[0],packages={p.name:p.version for p in m.distributions() if (p.name or '').lower() in keep})))
'@
$details.runtimes=@(foreach($p in @($base)+@(Get-ChildItem "$base\envs" -Directory | ForEach-Object FullName)){
 if(Test-Path "$p\python.exe"){& "$p\python.exe" -I -B -c $inspect | ConvertFrom-Json}
})
$details | ConvertTo-Json -Depth 7

