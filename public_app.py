"""Safe public entry point for Streamlit Community Cloud."""
import os
import runpy
from pathlib import Path

os.environ["QUANTLAB_PUBLIC_MODE"] = "1"

# Streamlit reruns the entrypoint after user interactions. Execute app.py on
# every rerun instead of importing it once and leaving its UI cached in sys.modules.
runpy.run_path(str(Path(__file__).with_name("app.py")), run_name="__main__")