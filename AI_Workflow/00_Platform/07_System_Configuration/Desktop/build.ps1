$ErrorActionPreference='Stop'
Push-Location $PSScriptRoot
try {
 & "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /win32icon:AI_Workflow.ico /platform:x64 /codepage:65001 /out:AI_Workflow.exe /reference:Microsoft.Web.WebView2.Core.dll /reference:Microsoft.Web.WebView2.WinForms.dll Studio.cs
 if($LASTEXITCODE){throw 'Build failed'}
} finally {Pop-Location}
