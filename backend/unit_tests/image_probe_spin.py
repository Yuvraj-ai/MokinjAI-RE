"""Test helper worker: spins forever (CPU limit probe for test_image_processing.py)."""

from app.services.limited_worker import worker_entry


def main(data: bytes, argv) -> bytes:
    while True:
        pass


if __name__ == "__main__":
    worker_entry(main)
