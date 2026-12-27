"""UKG Pro Recruiting's application pages, once signed in (ats_ukg.py). For the form group."""
from __future__ import annotations

from .adapters import Adapter


class UKGForm(Adapter):
    redraws_steps = True
