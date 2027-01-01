"""New editor copies receive distinguishable names without rewriting originals."""
from copy import deepcopy
from uuid import uuid4

import pytest

from coastal_fusion.i18n import set_language
from coastal_fusion.scenario_editor import _next_copy_name
from tests.editor.test_scenario_history import editor


@pytest.mark.parametrize("code, word", [("es_ES", "copia"), ("en_GB", "copy")])
def test_copy_family_uses_next_available_name_in_interface_language(code, word):
    set_language(code, persist=False)
    base = "EO/IR Cartagena"
    occupied = [base, f"{base} {word}", f"{base} {word} 2"]
    assert _next_copy_name(base, occupied) == f"{base} {word} 3"
    assert _next_copy_name(occupied[-1], occupied) == f"{base} {word} 3"


@pytest.mark.parametrize("name", ["EO/IR Cartagena copia copia", "EO/IR Cartagena copy 3",
                                  "EO/IR Cartagena copia 2 copy 4"])
def test_existing_copy_suffixes_do_not_accumulate(name):
    occupied = ["EO/IR Cartagena", "EO/IR Cartagena copia"]
    assert _next_copy_name(name, occupied) == "EO/IR Cartagena copia 2"


def test_copy_names_reuse_an_available_gap_and_respect_existing_case_variants():
    occupied = ["Radar", "Radar COPIA", "Radar copia 3"]
    assert _next_copy_name("Radar copia 3", occupied) == "Radar copia 2"
    assert occupied == ["Radar", "Radar COPIA", "Radar copia 3"]


def test_non_suffix_words_and_source_numbers_remain_part_of_the_name():
    assert _next_copy_name("Radar 2", []) == "Radar 2 copia"
    assert _next_copy_name("Copia del puerto", []) == "Copia del puerto copia"
    assert _next_copy_name("Copycat", []) == "Copycat copia"


def test_repeated_sensor_duplication_keeps_one_name_family_and_unique_ids(editor):
    config = editor.configuration
    config.sensors[0].name = "EO/IR Cartagena"
    editor.set_configuration(config)
    original = editor.configuration
    identifiers = [editor.duplicate_sensor() for _ in range(3)]
    after = editor.configuration
    assert [sensor.name for sensor in after.sensors] == ["EO/IR Cartagena",
        "EO/IR Cartagena copia", "EO/IR Cartagena copia 2", "EO/IR Cartagena copia 3"]
    assert len(set(identifiers + [original.sensors[0].source_id])) == 4
    assert after.sensors[0] == original.sensors[0]
    after.validate()


def test_sensor_paste_uses_current_names_and_undo_redo_keeps_the_chosen_name(editor):
    sensor = editor.configuration.sensors[0]
    editor.set_editable_selection([("sensor", sensor.source_id)])
    assert editor.copy_editable_selection()
    first = editor.paste_editable_selection()
    second = editor.paste_editable_selection()
    after = editor.configuration
    assert [s.name for s in after.sensors] == ["Radar", "Radar copia", "Radar copia 2"]
    assert first != second and editor.undo_stack.count() == 2
    assert editor.undo() and [s.name for s in editor.configuration.sensors] == ["Radar", "Radar copia"]
    assert editor.redo() and editor.configuration == after


def test_copy_generation_does_not_enforce_uniqueness_of_manual_original_names(editor):
    config = editor.configuration
    another = deepcopy(config.sensors[0])
    another.node_id = str(uuid4())
    config.sensors.append(another)
    editor.set_configuration(config)
    originals = deepcopy(editor.configuration.sensors)
    editor.duplicate_sensor()
    after = editor.configuration
    assert after.sensors[:2] == originals
    assert [s.name for s in after.sensors] == ["Radar", "Radar", "Radar copia"]
    assert len({s.source_id for s in after.sensors}) == 3


def test_vessel_and_annotation_names_follow_same_copy_rules_in_one_undo_group(editor):
    config = editor.configuration
    config.vessels[0].display_name = "Embarcación Cartagena"
    config.annotations[0]["label"] = "Zona Cartagena"
    editor.set_configuration(config)
    original = editor.configuration
    editor.set_editable_selection([("vessel", original.vessels[0].truth_id),
                                  ("annotation", original.annotations[0]["id"])])
    assert editor.copy_editable_selection()
    editor.paste_editable_selection()
    editor.paste_editable_selection()
    after = editor.configuration
    assert [v.display_name for v in after.vessels] == ["Embarcación Cartagena",
        "Embarcación Cartagena copia", "Embarcación Cartagena copia 2"]
    assert [a["label"] for a in after.annotations] == ["Zona Cartagena",
        "Zona Cartagena copia", "Zona Cartagena copia 2"]
    assert len({v.truth_id for v in after.vessels}) == len({v.identity for v in after.vessels}) == 3
    assert len({a["id"] for a in after.annotations}) == 3
    assert after.vessels[0] == original.vessels[0] and after.annotations[0] == original.annotations[0]
    assert editor.undo_stack.count() == 2
    assert editor.undo() and len(editor.configuration.vessels) == 2
    assert editor.redo() and editor.configuration == after
    after.validate()


def test_duplicate_of_named_vessel_copy_does_not_repeat_copy_suffix(editor):
    config = editor.configuration
    config.vessels[0].display_name = "Barco"
    editor.set_configuration(config)
    editor.duplicate_vessel()
    editor.duplicate_vessel()
    assert [v.display_name for v in editor.configuration.vessels] == ["Barco", "Barco copia", "Barco copia 2"]


def test_unnamed_objects_use_their_visible_label_without_renaming_originals(editor):
    config = editor.configuration
    config.annotations[0]["label"] = ""
    editor.set_configuration(config)
    editor.set_display_aliases(True)
    original = editor.configuration
    editor.set_editable_selection([("vessel", original.vessels[0].truth_id),
                                  ("annotation", original.annotations[0]["id"])])
    editor.copy_editable_selection()
    editor.paste_editable_selection()
    after = editor.configuration
    assert original.vessels[0].display_name == after.vessels[0].display_name == ""
    assert after.vessels[-1].display_name == "SV001 copia"
    assert original.annotations[0]["label"] == after.annotations[0]["label"] == ""
    assert after.annotations[-1]["label"] == "Línea copia"
