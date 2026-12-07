from services.natico_lanes.gate import RecordError, parse_frontmatter, route_record, can_promote, approve

GOOD = {"id": "r1", "lane": "USER-001", "type": "note", "status": "staging",
        "source_uri": "gdrive:x", "created": "2026-12-07", "human_verified": False}


def raises(fn, *args):
    try:
        fn(*args)
    except RecordError:
        return True
    return False


def test_parse_frontmatter_reads_booleans():
    text = "---\nid: r1\nhuman_verified: false\n---\nbody"
    assert parse_frontmatter(text)["human_verified"] is False


def test_unverified_record_cannot_promote():
    assert can_promote(GOOD) is False


def test_approve_then_promote():
    approved = approve(GOOD, "Matthew")
    assert approved["human_verified"] is True
    assert can_promote(approved) is True


def test_approve_needs_a_name():
    assert raises(approve, GOOD, "  ")


def test_multi_lane_record_is_refused():
    assert raises(route_record, {**GOOD, "lane": "USER-001,USER-002"})


def test_unknown_lane_is_refused():
    assert raises(route_record, {**GOOD, "lane": "USER-009"})


def test_missing_keys_are_refused():
    bad = dict(GOOD)
    del bad["source_uri"]
    assert raises(route_record, bad)


def test_libby_lane_is_a_valid_lane():
    assert route_record({**GOOD, "lane": "USER-000"}) == "USER-000"
