#!/usr/bin/env python3
"""Use the portable paced scorer from the legacy bench entry point."""

from pathlib import Path
from runpy import run_path


_scorer = run_path(str(Path(__file__).resolve().parents[2] / 'verify_paced_trace.py'))
NS_PER_SECOND = _scorer['NS_PER_SECOND']
score = _scorer['score']


if __name__ == '__main__':
    _scorer['main']()
