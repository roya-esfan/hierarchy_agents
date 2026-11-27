"""Lets the tests import the modules in the repository root (agenter, kjor, improve, ...)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
