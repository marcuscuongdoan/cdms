import sys
from pathlib import Path

# CDMS package ("app") importable for unit/integration tests.
# tests/vietful/conftest.py temporarily puts the emulator's own "app" in front.
CDMS_DIR = str(Path(__file__).resolve().parents[1] / "cdms")
if CDMS_DIR not in sys.path:
    sys.path.append(CDMS_DIR)
