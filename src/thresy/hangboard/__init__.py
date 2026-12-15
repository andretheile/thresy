"""Hangboard training: boards, grip difficulty, finger strength and climbing grades.

The library behind ``coach hangboard`` (read-only, no database):

* :mod:`~thresy.hangboard.catalogue`: the boards (TOML package data in ``boards/``), validated
  and expanded into grips (hold x finger set x grip type).
* :mod:`~thresy.hangboard.model`: the load factor of a grip relative to the reference (a 20 mm
  edge, four fingers, half crimp, both hands), and every constant of the model with its source.
* :mod:`~thresy.hangboard.strength`: the reference strength S20 and the conversion of test
  results (López and Torr style) to it.
* :mod:`~thresy.hangboard.grades`: IRCRA grades and their Font, V, French, UIAA and YDS
  labels; the fitted mapping from S20 to grade and the grade of a grip.
* :mod:`~thresy.hangboard.cli`: ``coach hangboard boards | board KEY | grips KEY --grade G``.

Standard library only (typer for the commands). docs/hangboard.md describes the board format,
the model, the grade anchors and what is assumed.
"""
