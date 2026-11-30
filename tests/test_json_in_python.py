"""
The tests of test_json again, with what is held in Python written and read by the Python alone: as it is where
pydantic is not installed
"""

import pytest
from test_json import *

from dataclass_native import _json as codec


@pytest.fixture(autouse=True)
def in_python(monkeypatch):
    monkeypatch.setattr(codec, "_by_pydantic", lambda tp: None)
