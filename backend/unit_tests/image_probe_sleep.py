"""Test helper worker: sleeps (wall-clock probe for test_image_processing.py)."""

import time

from app.services.limited_worker import worker_entry


def main(data: bytes, argv) -> bytes:
    time.sleep(60)
    return b""


if __name__ == "__main__":
    worker_entry(main)
