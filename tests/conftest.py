import sys
import os

# Ajoute src/ au PYTHONPATH pour que les imports buzz_weekly_crew et api fonctionnent
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../src"))
