import sys
from pathlib import Path

# Scripts run as files and import each other flatly; tests import them the same way.
sys.path.insert(0, str(Path(__file__).resolve().parent))
