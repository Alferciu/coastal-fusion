"""Finish the lifecycle of the Qt widgets created by Analysis tests."""

import gc

import pytest


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown():
    result = yield
    # pytest-qt has already closed the widgets. Collect remaining Python
    # cycles on the GUI thread before the next SQLite query thread starts.
    gc.collect()
    return result
