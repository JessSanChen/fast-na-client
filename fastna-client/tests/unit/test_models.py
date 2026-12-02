from fastna_client import parse_usage
from fastna_client.models import parse_request_state, parse_scan_result
from tests.conftest import RECORDED, SYNTHETIC, load_json


def test_recorded_scan_result():
    result = parse_scan_result(load_json(RECORDED / "scan_result_two_harmless_sequences.json"))
    assert result.status == "complete" and result.results_status == "completed"
    assert result.rule_set_version == "manifest-20260702.txt"
    assert [v.query_id for v in result.verdicts] == [
        "gfp_backtranslated",
        "random_1000_seed20261128",
    ]
    assert result.all_screened and not result.flagged


def test_recorded_usage_dict_shape():
    report = parse_usage(load_json(RECORDED / "usage_new_format.json"))
    weekly = report.find("sequences", "weekly")
    assert report.plan == "Basic"
    assert (weekly.limit, weekly.used, weekly.remaining) == (50, 2, 48)
    assert report.find("bases", "per-request").limit == 2000


def test_old_list_shape_gives_the_same_answers():
    old = parse_usage(load_json(SYNTHETIC / "usage_old_list_shape.json"))
    new = parse_usage(load_json(RECORDED / "usage_new_format.json"))
    assert old.find("sequences", "weekly") == new.find("sequences", "weekly").__class__(
        category="sequences",
        period="weekly",
        limit=50,
        used=2,
        reset_at="2026-11-29T00:00:00+00:00",
    )
    assert old.find("bases", "per-request").limit == new.find("bases", "per-request").limit


def test_unexpected_usage_shapes_never_raise():
    for payload in (
        None,
        [],
        "text",
        {"plan": 5, "sequences": "x", "bases": [1, None, {"limit": "many"}]},
    ):
        report = parse_usage(payload)
        assert report.plan is None or isinstance(report.plan, str)


def test_complete_status_without_results_is_not_done():
    state = parse_request_state({"request_id": "r", "status": "complete"})
    assert not state.done


def test_a_sequence_error_is_not_a_clean_result():
    payload = load_json(RECORDED / "scan_result_two_harmless_sequences.json")
    payload["results"]["query_summaries"][0].update(status="error", error_message="boom")
    result = parse_scan_result(payload)
    assert not result.flagged
    assert not result.all_screened


def test_results_status_error_is_not_a_clean_result():
    payload = load_json(RECORDED / "scan_result_two_harmless_sequences.json")
    payload["results"]["status"] = "error"
    assert not parse_scan_result(payload).all_screened
