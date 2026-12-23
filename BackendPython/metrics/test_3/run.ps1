$VenvPython = Join-Path $PSScriptRoot "..\..\.venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

& $PythonExe "$PSScriptRoot\analyze_scaling.py"
& $PythonExe "$PSScriptRoot\analyze_interactions.py"
& $PythonExe "$PSScriptRoot\analyze_network_dataset.py"
& $PythonExe "$PSScriptRoot\analyze_v082_vs_v092.py"
