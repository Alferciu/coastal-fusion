"""Small adapters for native Stone Soup tracking composition.

Scientific association, filtering and initiation stay inside Stone Soup. These
adapters provide deterministic ordering, session trace numbers and an explicit
boundary at which the application asks for expiry.
"""

from stonesoup.base import Property
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.deleter.base import Deleter
from stonesoup.initiator.base import Initiator

from .track_identity import TrackNumberAllocator


def _detection_order(detection):
    return detection.metadata.get("processing_order", (True, detection.metadata["report_id"]))


class StableGNN(GNNWith2DAssignment):
    """Keep the existing assignment algorithm with reproducible input order."""

    eligible_reports = None

    def associate(self, tracks, detections, timestamp, **kwargs):
        return super().associate(
            sorted(tracks, key=lambda track: track.id),
            sorted(detections, key=_detection_order),
            timestamp,
            **kwargs,
        )

    def generate_hypotheses(self, tracks, detections, timestamp, **kwargs):
        if self.eligible_reports is None:
            return super().generate_hypotheses(tracks, detections, timestamp, **kwargs)
        hypotheses = {}
        for track in tracks:
            eligible = self.eligible_reports.get(track.id)
            reports = (detections if eligible is None else
                       [item for item in detections if item.metadata["report_id"] in eligible])
            hypotheses[track] = self.hypothesiser.hypothesise(track, reports, timestamp, **kwargs)
        return hypotheses


class NumberedInitiator(Initiator):
    """Delegate measurement initiation and assign session-owned trace codes."""

    delegate = Property(Initiator, doc="The native measurement initiator")
    allocator = Property(TrackNumberAllocator, doc="The session trace allocator")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.exhausted_report_ids = []

    def initiate(self, detections, timestamp, **kwargs):
        tracks = set()
        self.exhausted_report_ids = []
        for detection in sorted(detections, key=_detection_order):
            number = self.allocator.allocate()
            if number is None:
                self.exhausted_report_ids.append(detection.metadata["report_id"])
                continue
            track = self.delegate.initiate(
                {detection}, timestamp=timestamp, **kwargs
            ).pop()
            track.id = number
            tracks.add(track)
        return tracks


class ExternallyScheduledDeleter(Deleter):
    """Leave expiry to the coordinator after all groups in a batch are used.

    MultiTargetTracker normally checks deletion after every source group. A
    later source in the same batch may still update a trace, so FusionTracker's
    explicit expire() applies the native time deleter at the chosen boundary.
    """

    def check_for_deletion(self, track, **kwargs):
        return False
