"""Verify the frozen Windows layout without needing a Visual Studio installation."""

import pytest

pytest.importorskip("pefile")
from scripts.stage_msvc_runtime import runtime_layout


ALIAS = "msvcp140-" + "0" * 32 + ".dll"
CONSUMER = "_internal/numpy/_core/array.pyd"


def layout():
    files = [f"_internal/{folder}{dll}.dll"
             for folder in ("", "PySide6/", "shiboken6/")
             for dll in ("VCRUNTIME140", "VCRUNTIME140_1")]
    files += ["_internal/PySide6/MSVCP140.dll", "_internal/PySide6/MSVCP140_1.dll",
              "_internal/PySide6/MSVCP140_2.dll", "_internal/shiboken6/MSVCP140.dll",
              "_internal/numpy.libs/" + ALIAS]
    return files


def test_private_alias_required_by_numpy_only():
    files = layout()
    result = runtime_layout(files, {ALIAS: {CONSUMER: {1}}})
    assert len(result) == len(files)
    assert result[files[-1]] == "msvcp140.dll"
    with pytest.raises(ValueError):
        runtime_layout(files, {ALIAS: {"_internal/other/module.pyd": {1}}})


def test_missing_moved_or_extra_runtime_is_rejected():
    files = layout()
    extra = "_internal/other.libs/" + ALIAS
    for bad in (files[1:], files[:-1] + [extra], files + [extra]):
        with pytest.raises(ValueError):
            runtime_layout(bad, {ALIAS: {CONSUMER: {1}}})
