"""CHERRY AI desktop executor package.

Key modules:
- executor: paired Windows task poller / dispatcher
- mouse_safety: hardened mouse click/scroll with delivery-only receipts
- receipts: shared delivery-only and observation receipt helpers
- ui_automation: UIA inspect + consent-gated click
- screen_vision: local foreground OCR
- file_access: known-folder list/preview/create
"""

from desktop.receipts import delivery_receipt, observation_receipt

__all__ = [
    "delivery_receipt",
    "observation_receipt",
]
