"""Dispatcher WhatsApp dan webhook.

Pemilik: ST — ST-13.
Rujukan: SSOT §5.3, §9.6.
"""

from .service import Dispatcher, apply_webhook, run_dispatcher

__all__ = ["Dispatcher", "apply_webhook", "run_dispatcher"]
