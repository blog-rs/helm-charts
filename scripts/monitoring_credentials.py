#!/usr/bin/env python3
"""Prepare files for a new monitoring Secret without logging credentials."""

import argparse
import base64
import os
import pathlib
import secrets
import subprocess
import sys


def read_metrics(stream):
    """Decode a single, nonempty Secret field without whitespace."""
    data = base64.b64decode(stream.read().strip(), validate=True)
    if not data or not all(33 <= c <= 126 for c in data):
        raise ValueError(
            "Expected a non-empty metrics token without whitespace"
        )
    return data


def write_files(folder, metrics):
    """Create a private directory exactly once; do not rotate live secrets."""
    if folder.exists():
        raise FileExistsError(folder)
    keys = {
        "grafana-secret-key": secrets.token_hex(32).encode(),
        "grafana-admin-password": secrets.token_hex(20).encode(),
    }
    for service in ("prometheus", "alertmanager"):
        password = secrets.token_hex(20).encode()
        line = subprocess.check_output(
            ["htpasswd", "-niB", "-C", "10", "monitor"], input=password + b"\n"
        ).strip()
        if not line.startswith(b"monitor:$2") or len(line.splitlines()) != 1:
            raise ValueError("htpasswd returned an invalid bcrypt record")
        digest = line.split(b":", 1)[1]
        keys[service + "-password"] = password
        keys[service + "-web.yml"] = (
            b"basic_auth_users:\n  monitor: " + digest + b"\n"
        )
    if metrics is not None:
        keys["metrics-token"] = metrics
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    for key, value in keys.items():
        with os.fdopen(
            os.open(folder / key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
            "wb",
        ) as f:
            f.write(value)


def main():
    """Read optional metrics credentials from stdin, never command arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=pathlib.Path)
    parser.add_argument(
        "--metrics-base64-stdin",
        action="store_true",
        help="Read .data.metrics-token directly from kubectl",
    )
    args = parser.parse_args()
    os.umask(0o077)
    folder = args.directory.expanduser().resolve()
    if pathlib.Path(__file__).resolve().parents[1] in folder.parents:
        parser.error("Choose a new credential directory outside the repository")
    metrics = (
        read_metrics(sys.stdin.buffer) if args.metrics_base64_stdin else None
    )
    write_files(folder, metrics)
    print("Created private monitoring files in", folder)


if __name__ == "__main__":
    main()
