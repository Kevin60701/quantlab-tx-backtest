"""Safe public entry point for Streamlit Community Cloud."""
import os

os.environ["QUANTLAB_PUBLIC_MODE"] = "1"

import app  # noqa: E402,F401  (app configures and renders the Streamlit page)
