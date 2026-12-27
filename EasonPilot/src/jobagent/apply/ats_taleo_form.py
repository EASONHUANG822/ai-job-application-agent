"""Taleo Enterprise's application pages, once signed in (ats_taleo.py). For the form group."""
from __future__ import annotations

from .adapters import Adapter


class TaleoForm(Adapter):
    redraws_steps = True
