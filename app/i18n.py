"""Minimal i18n for server-side messages (log, status, protocol).

The language is set from config.json ("lang": "de" | "en") and can be switched at runtime
via the language button in the dashboard.
"""
from __future__ import annotations

LANGS = ("de", "en")
_CUR = {"v": "de"}


def set_lang(lang) -> str:
    _CUR["v"] = "en" if str(lang or "").lower().startswith("en") else "de"
    return _CUR["v"]


def get_lang() -> str:
    return _CUR["v"]


def tr(de: str, en: str) -> str:
    """Return the German or English variant depending on the active language."""
    return en if _CUR["v"] == "en" else de
