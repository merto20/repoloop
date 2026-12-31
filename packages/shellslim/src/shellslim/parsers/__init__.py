"""Command-specific output parsers."""

from shellslim.parsers.generic import parse_generic
from shellslim.parsers.git import parse_git
from shellslim.parsers.linters import parse_linter
from shellslim.parsers.pkgmgr import parse_pkgmgr
from shellslim.parsers.pytest_parser import parse_pytest
from shellslim.parsers.test_runner import parse_test_runner

__all__ = [
    "parse_generic",
    "parse_git",
    "parse_linter",
    "parse_pkgmgr",
    "parse_pytest",
    "parse_test_runner",
]
