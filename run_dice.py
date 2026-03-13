import asyncio
from agent_dice import run_dice

if __name__ == "__main__":
    print("Starting Dice bot. Edge will show all activity.")
    asyncio.run(run_dice())
    if __import__("os").name == "nt":
        input("Press Enter to close this window.")
