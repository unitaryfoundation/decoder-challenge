"""Put verify/ on the import path, so the tests import the repository checks by name."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "verify"))
