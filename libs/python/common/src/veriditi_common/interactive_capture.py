"""Limites de transporte do registro interativo."""

from typing import Final

MAX_INTERACTIVE_MEDIA_BYTES: Final = 16 * 1024 * 1024
MAX_INTERACTIVE_BODY_BYTES: Final = MAX_INTERACTIVE_MEDIA_BYTES + 32 * 1024
MAX_INTERACTIVE_SECONDS: Final = 60
