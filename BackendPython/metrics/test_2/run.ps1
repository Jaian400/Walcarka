$VenvPython = Join-Path $PSScriptRoot "..\..\.venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

& $PythonExe "$PSScriptRoot\analyze_steady_state.py"
& $PythonExe "$PSScriptRoot\analyze_page_switch.py"
& $PythonExe "$PSScriptRoot\analyze_network_dataset.py"
