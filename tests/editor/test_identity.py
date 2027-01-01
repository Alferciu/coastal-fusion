from coastal_fusion.identity import next_test_mmsi


def test_new_test_identities_do_not_reuse_existing_values():
    assert next_test_mmsi(["224000001", "224000002"]) == "224000003"
