"""Test configuration."""
import sys
from pathlib import Path

# Add project root to path so kernel imports work
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
