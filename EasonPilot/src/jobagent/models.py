from __future__ import annotations

from dataclasses import dataclass, field


NO_TERM = "N/A"  # a list entry that doesn't say which term it is for (Simplify's own label)


@dataclass
class Posting:
    """One job listing as read from a source list."""

    source: str                 # "Simplify" | "SpeedyApply" | "CoAwp" | "Notify" | "Manual"
    company: str
    title: str
    url: str
    locations: list[str] = field(default_factory=list)
    category: str = ""          # Simplify's names, plus "Finance" and "Business"
    date_posted: int = 0        # epoch seconds
    active: bool = True
    sponsorship: str = ""       # Simplify only
    degrees: list[str] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)  # [NO_TERM]: the list gives none, the LLM decides from the JD
