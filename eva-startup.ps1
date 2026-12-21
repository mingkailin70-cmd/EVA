[CmdletBinding()]
param(
 [ValidateSet('Status','Enable','Disable')][string]$Action='Status',
 [string]$ProjectRoot=$PSScriptRoot,
 [string]$TestShortcutDirectory
)
$ErrorActionPreference='Stop'
$root=(Resolve-Path -LiteralPath $ProjectRoot).Path
$launcher=Join-Path $root 'launch.py'
$python=Join-Path $root 'runtime\eva\Scripts\pythonw.exe'
if(-not ((Test-Path -LiteralPath $python -PathType Leaf) -and (Test-Path -LiteralPath $launcher -PathType Leaf))){
 throw 'EVA runtime or launch.py not found'
}
if($TestShortcutDirectory){
 $folder=(Resolve-Path -LiteralPath $TestShortcutDirectory).Path
 $real=[Environment]::GetFolderPath('Startup')
 if($folder -eq $real){throw 'Use the default location, not test mode, for a real startup change.'}
}else{
 $folder=[Environment]::GetFolderPath('Startup')
}
if(-not (Test-Path -LiteralPath $folder -PathType Container)){throw 'Shortcut directory missing'}
$link=Join-Path $folder 'EVA Local Background.lnk'
$args=('-X utf8 "{0}" --background-only' -f $launcher)
$shell=New-Object -ComObject WScript.Shell
$exists=Test-Path -LiteralPath $link -PathType Leaf
if($exists){
 $current=$shell.CreateShortcut($link)
 if($current.TargetPath -ne $python -or $current.Arguments -ne $args -or $current.WorkingDirectory -ne $root){
  throw 'A different shortcut uses the same name. It was not changed.'
 }
}
switch ($Action){
 'Enable' {
  if(-not $exists -and $PSCmdlet.ShouldProcess($link,'Create current-user, on-demand EVA startup shortcut')){
   $item=$shell.CreateShortcut($link)
   $item.TargetPath=$python
   $item.Arguments=$args
   $item.WorkingDirectory=$root
   $item.Description='EVA loopback only; load Qwen4 on first model request'
   $item.Save()
  }
 }
 'Disable' {
  if($exists -and $PSCmdlet.ShouldProcess($link,'Remove only the EVA background startup shortcut')){
   Remove-Item -LiteralPath $link
  }
 }
}
[PSCustomObject]@{Enabled=(Test-Path -LiteralPath $link -PathType Leaf);Test=[bool]$TestShortcutDirectory;StartsModel=$false}
