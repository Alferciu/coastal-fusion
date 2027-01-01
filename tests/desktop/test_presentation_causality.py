"""Report evidence is disclosed only at its actual reception/decision time."""
from coastal_fusion.domain import ReportRecord
from coastal_fusion.presentation import report_at_time


def future_report():
    return ReportRecord(
        report_id="future-report", source_id="ais-one", kind="ais",
        observed_at=12.0, scheduled_send_at=13.0, requested_delay=1.0,
        sent_at=13.0, received_at=14.0, incorporated_at=20.0, decision_at=20.0,
        status="incorporated", association="updated", track_number="TR001",
        values=(99999.0, 88888.0), identity="224000001", message_text="FUTURE SAPIENT PAYLOAD")


def test_report_projection_does_not_expose_final_association():
    report = future_report()
    before_reception = report_at_time(report, 13)
    assert before_reception["values"] == []
    assert before_reception["identity"] is None
    assert before_reception["received_at"] is None
    assert before_reception["track_number"] is None
    received = report_at_time(report, 15)
    assert received["values"] == [99999.0, 88888.0]
    assert received["association"] == ""
    assert received["track_number"] is None
    assert received["status"] == "pending_fusion"
    assert report_at_time(report, 20)["track_number"] == "TR001"



def test_loss_and_rejection_reasons_appear_at_their_actual_decision_time():
    generated_loss = ReportRecord("generation", "source", "radar", 2, 8, 0,
                                  status="dropped_generation", reason="source blackout")
    assert report_at_time(generated_loss, 1)["reason"] == ""
    assert report_at_time(generated_loss, 2)["status"] == "dropped_generation"
    assert report_at_time(generated_loss, 2)["reason"] == "source blackout"
    channel_loss = ReportRecord("channel", "source", "radar", 2, 8, 0, sent_at=8,
                                status="dropped_channel", reason="channel loss")
    assert report_at_time(channel_loss, 7)["reason"] == ""
    assert report_at_time(channel_loss, 8)["status"] == "dropped_channel"
    assert report_at_time(channel_loss, 8)["reason"] == "channel loss"
    rejection = ReportRecord("rejected", "source", "radar", 2, 3, 2, sent_at=3,
                              received_at=5, decision_at=10, status="rejected_out_of_sequence",
                              reason="origin is older than the processing epoch")
    before = report_at_time(rejection, 6)
    assert before["status"] == "pending_fusion"
    assert before["reason"] == ""
    assert before["decision_at"] is None
    assert report_at_time(rejection, 10)["status"] == "rejected_out_of_sequence"
    assert report_at_time(rejection, 10)["reason"]
    source_invalid = ReportRecord("invalid-source", "source", "radar", 2, 8, 0,
                                  sent_at=8, decision_at=8, status="invalid_source", reason="negative range")
    assert report_at_time(source_invalid, 7)["reason"] == ""
    invalid = report_at_time(source_invalid, 8)
    assert invalid["status"] == "invalid_source"
    assert invalid["reason"] == "negative range"
    assert invalid["values"] == []

