import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

# config.settings가 import 시점에 요구하는 값
os.environ.setdefault("DISCORD_TOKEN", "test")
os.environ.setdefault("APPLY_CHANNEL_ID", "1")
