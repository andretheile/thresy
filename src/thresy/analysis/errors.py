"""The error type of the analysis package, in a module without pandas.

:class:`AnalysisError` is also importable from :mod:`thresy.analysis.data`, where it was defined
first; commands that need no pandas (``list``, ``catalog``) catch it from here.
"""

from __future__ import annotations


class AnalysisError(RuntimeError):
    """A problem the user can fix (unknown activity, no data, bad option)."""
