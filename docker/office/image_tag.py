"""The version-bearing tag of the office image (stdlib only).

    python3 docker/office/image_tag.py 1 4:25.2.3-2+deb13u12   ->   1-lo25.2.3-2-deb13u12

The Debian epoch (`4:`) is dropped and every character a Docker tag does not allow
becomes `-`.
"""

from __future__ import annotations

import re
import sys


def image_tag(version: str, n: int | str) -> str:
    without_epoch = version.split(":", 1)[1] if ":" in version else version
    safe = re.sub(r"[^A-Za-z0-9_.-]", "-", without_epoch)
    return f"{n}-lo{safe}"


if __name__ == "__main__":
    print(image_tag(sys.argv[2], sys.argv[1]))
