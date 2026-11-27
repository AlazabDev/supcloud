#!/usr/bin/env python3
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: run_with_env.py ENV_FILE COMMAND [ARGS...]", file=sys.stderr)
        return 2
    env_file = Path(sys.argv[1])
    if not env_file.is_file():
        print(f"environment file not found: {env_file}", file=sys.stderr)
        return 2
    env = os.environ.copy()
    for key, value in dotenv_values(env_file).items():
        if key and value is not None and key not in env:
            env[key] = value
    completed = subprocess.run(sys.argv[2:], env=env, check=False)
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
