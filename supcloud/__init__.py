"""SupCloud Control Plane — centralized Supabase operations and monitoring."""

from pathlib import Path

__version__ = (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()
