"""Run from project root: clears data/ except profile-linked files. Prints every file deleted."""
import sys
import os
# ensure project root is on path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from components.data_cleanup import clear_data_except_profile_linked

if __name__ == "__main__":
    print("Clearing data folder (keeping profile resumes & cover letters)...")
    n, d = clear_data_except_profile_linked(verbose=True)
    print(f"Done: {n} file(s) deleted, {d} dir(s) removed.")
    input("Press Enter to close.")
