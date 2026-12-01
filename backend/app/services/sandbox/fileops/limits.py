"""Constants shared by the file operations (standard library only).

The kernel cannot read application settings, so every figure the in-sandbox
code needs lives here.
"""

MIB = 2**20

LEDGER_HASH_MAX_BYTES = 64 * MIB
READ_DEFAULT_OFFSET = 1
READ_DEFAULT_LIMIT = 200
LINE_CHAR_CAP = 2000
RESULT_TEXT_MAX_CHARS = 20_000
LIST_DEFAULT_LIMIT = 200
FIND_DEFAULT_LIMIT = 100
GREP_DEFAULT_LIMIT = 100
WRITE_CONTENT_MAX_BYTES = 4 * MIB
NAME_MAX = 120
PIXEL_CAP = 40_000_000
PAGE_IMAGES_MAX_PER_CALL = 4
PAGE_IMAGE_MAX_SIDE = 2000
PAGE_IMAGE_MAX_DPI = 150
JPEG_QUALITY = 80
# Sum of base64 lengths per call; leaves 4 MiB of the 16 MiB frame.
IMAGES_TOTAL_MAX_BYTES = 12 * MIB
TABLE_CELL_CAP = 2000
VALIDATION_BUDGET_S = 8.0
# Largest input the office tools copy into a LibreOffice job.
OFFICE_INPUT_MAX_BYTES = 20 * MIB
FOOTER_PREFIX = "[fileops:"
