import logging
from logging.handlers import RotatingFileHandler
import os
import sys

from .config import BASE_DIR, USER_DIR

log_file = os.path.join(USER_DIR, "shellsense.log")

handlers = []
try:
    os.makedirs(USER_DIR, exist_ok=True)
    handlers.append(
        RotatingFileHandler(
            log_file,
            maxBytes=1024 * 1024,
            backupCount=2,
            encoding='utf-8',
        )
    )
except Exception:
    pass

if sys.stderr is not None:
    handlers.append(logging.StreamHandler(sys.stderr))

if not handlers:
    handlers.append(logging.NullHandler())

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=handlers
)

logger = logging.getLogger("shellsense")
