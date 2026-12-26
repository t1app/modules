"""The module's limits, one constant each. What a form itself asks for (required, least, most) is
the browser's kindness: the server doesn't know it (texts.py)."""

HOUR, DAY = 60 * 60, 24 * 60 * 60

# --- one form -------------------------------------------------------------------------------
ANSWERS_MAX = 60  # answers of a form, and of one row in it
ROWS_MAX = 50  # rows of a repeated group, and texts of an answer that is a list
TEXT_MAX = 5000  # characters of one answer
WHOLE_MAX = 300_000  # characters of all of them
BODY_MAX = 1024 * 1024  # bytes of the request
KEY_MAX = 200  # characters of a form's prefix
MIN_SECONDS = 3  # a person reads the page before sending

# --- how often: (hits, seconds) --------------------------------------------------------------
ASKED_PER_VISITOR = (60, HOUR)  # tries, also those that keep nothing
ASKED_PER_SITE = (6000, HOUR)
# Those that are kept, counted only once everything about them is right.
KEPT_PER_VISITOR = (5, HOUR)  # of one form
KEPT_PER_FORM = (50, DAY)
KEPT_PER_SITE = (200, DAY)

# --- files ----------------------------------------------------------------------------------
FILE_MAX = 10 * 1024**2
FILES_MAX = 5  # a form
FILES_PER_VISITOR = (20, HOUR)
FILES_PER_SITE = (500, DAY)
FILE_BYTES = "forms.file_bytes"  # the plan's limit on what a website takes in 24 hours
DEFAULT_FILE_BYTES = 50 * 1024**2
UNNAMED_SECONDS = HOUR  # how long a file waits for its form

# --- how long answers are kept ----------------------------------------------------------------
KEEP_MONTHS = 12
KEEP_MONTHS_MAX = 60
