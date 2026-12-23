$VenvPython = Join-Path $PSScriptRoot "..\..\.venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

& $PythonExe "$PSScriptRoot\analyze_stress.py"
