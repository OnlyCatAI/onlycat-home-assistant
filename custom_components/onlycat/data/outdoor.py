"""
Work out when the cats were outside, from what their flaps have seen.

A cat does not always use the flap: it may leave through a window and come back
through the flap. The flap then sees two entries in a row. That there was an
exit in between is certain, only its time is not. It is estimated from the share
of the time that this cat was outside in similar situations, where both ways are
known: at the same time of the year and of the day, and for a similar time.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from heapq import nsmallest
from itertools import pairwise
from math import log
from typing import TYPE_CHECKING

from .event_summary import SubEventAction, SubEventDirection

if TYPE_CHECKING:
    from collections.abc import Iterable

CROSSINGS = (SubEventAction.TRANSIT, SubEventAction.BREACH)
SIGHTINGS = (*CROSSINGS, SubEventAction.PEEK, SubEventAction.DENY)
# Contradictions within this time are misreadings, and no trip is shorter
GLITCH = timedelta(minutes=1)
# Without a sign of the cat for this time, its whereabouts are unknown
MAX_GAP = timedelta(hours=48)
# A cat that is refused tries again with the same prey, and a human at the flap
# causes several events
SAME_OCCASION = timedelta(minutes=30)
# Share of the time outside, until enough complete rounds are known
DEFAULT_SHARE = 0.4
MIN_ROUNDS = 10
# The share is taken from the rounds most alike, out of those before and after
# in the calendar
ALIKE_ROUNDS = 8
NEARBY_ROUNDS = 40


@dataclass(frozen=True)
class Sighting:
    """A cat that a flap has seen."""

    time: datetime
    rfid_code: str
    outside_before: bool
    outside_after: bool

    @property
    def is_crossing(self) -> bool:
        """Return whether the cat went through the flap."""
        return self.outside_before != self.outside_after

    @classmethod
    def from_subevent(
        cls, time: datetime, action: str, direction: str, rfid_code: str
    ) -> Sighting | None:
        """Return what a subevent tells about the whereabouts of a cat."""
        if action not in SIGHTINGS or direction not in (
            SubEventDirection.INWARD,
            SubEventDirection.OUTWARD,
        ):
            return None
        before = direction == SubEventDirection.INWARD
        after = not before if action in CROSSINGS else before
        return cls(time, rfid_code, before, after)


@dataclass(frozen=True)
class Trip:
    """A stay outside. It is estimated if the flap has missed one of its ends."""

    start: datetime
    end: datetime | None
    is_estimated: bool = False


@dataclass
class Timeline:
    """When a cat was outside, and when that is not known."""

    trips: list[Trip] = field(default_factory=list)
    unknown: list[tuple[datetime, datetime]] = field(default_factory=list)
    first: datetime | None = None
    is_outside: bool | None = None
    since: datetime | None = None


@dataclass
class Statistics:
    """The time outside within a period."""

    start: datetime
    outside: float = 0
    estimated: float = 0
    covered: float = 0
    trips: int = 0


@dataclass
class Occasion:
    """Events that belong together, like the tries to bring in a prey."""

    time: datetime
    last_time: datetime
    events: int = 1


def group_occasions(times: Iterable[datetime]) -> list[Occasion]:
    """Join the events that follow each other closely."""
    occasions: list[Occasion] = []
    for time in sorted(times):
        if occasions and time - occasions[-1].last_time < SAME_OCCASION:
            occasions[-1].last_time = time
            occasions[-1].events += 1
        else:
            occasions.append(Occasion(time, time))
    return occasions


def build_timelines(
    sightings: Iterable[Sighting], now: datetime
) -> dict[str, Timeline]:
    """Return the timeline of every cat that has gone through a flap."""
    by_cat: dict[str, list[Sighting]] = defaultdict(list)
    for sighting in sorted(sightings, key=lambda item: item.time):
        by_cat[sighting.rfid_code].append(sighting)
    cats = {
        rfid_code: _without_misreadings(seen)
        for rfid_code, seen in by_cat.items()
        if any(sighting.is_crossing for sighting in seen)
    }
    return {rfid_code: _build_timeline(seen, now) for rfid_code, seen in cats.items()}


def _fits(before: Sighting, after: Sighting) -> bool:
    """Return whether the cat is still where the sighting before has left it."""
    return before.outside_after == after.outside_before


def _without_misreadings(seen: list[Sighting]) -> list[Sighting]:
    """Leave out sightings that contradict the others."""
    kept: list[Sighting] = []
    for sighting in seen:
        while (
            kept
            and not _fits(kept[-1], sighting)
            and sighting.time - kept[-1].time < GLITCH
            and sighting.is_crossing
            and not kept[-1].is_crossing
        ):
            kept.pop()
        if (
            kept
            and not _fits(kept[-1], sighting)
            and sighting.time - kept[-1].time < GLITCH
        ):
            continue
        # A look through the flap that would need two missed ways
        if (
            len(kept) > 1
            and not kept[-1].is_crossing
            and not _fits(kept[-2], kept[-1])
            and not _fits(kept[-1], sighting)
        ):
            kept.pop()
        kept.append(sighting)
    return kept


@dataclass(frozen=True)
class _Round:
    """The time between two entries, or two exits, and how much was outside."""

    start: datetime
    whole: timedelta
    away: timedelta = timedelta()

    @property
    def day_of_year(self) -> int:
        """Return the day of the year, from 0 to 364."""
        return min(self.start.timetuple().tm_yday, 365) - 1

    def difference(self, other: _Round) -> float:
        """Return how much the season, the time of day and the length differ."""
        days = abs(self.day_of_year - other.day_of_year)
        years = round(abs(self.start - other.start) / timedelta(days=365))
        return (
            min(days, 365 - days) / 20
            # Habits change over the years
            + years / 2
            + _clock_difference(self.start, other.start) / 4
            + _clock_difference(self.start + self.whole, other.start + other.whole) / 4
            + abs(log(self.whole / other.whole))
        )


def _clock_difference(first: datetime, second: datetime) -> float:
    """Return the hours between two times of day."""
    hours = abs(first - second) / timedelta(hours=1) % 24
    return min(hours, 24 - hours)


class _Habits:
    """How much of the time a cat is outside, where both ways are known."""

    def __init__(self, seen: list[Sighting]) -> None:
        """Collect the rounds that the flap has seen completely."""
        crossings = [sighting for sighting in seen if sighting.is_crossing]
        # By whether they start with an exit
        self._rounds: dict[bool, list[_Round]] = {False: [], True: []}
        for first, second, third in zip(
            crossings, crossings[1:], crossings[2:], strict=False
        ):
            whole = third.time - first.time
            if (
                _fits(first, second)
                and _fits(second, third)
                and GLITCH < whole <= MAX_GAP
            ):
                away = (
                    second.time - first.time
                    if first.outside_after
                    else third.time - second.time
                )
                self._rounds[first.outside_after].append(
                    _Round(first.time, whole, away)
                )
        for rounds in self._rounds.values():
            rounds.sort(key=lambda item: item.day_of_year)

    def share(self, before: Sighting, after: Sighting) -> float:
        """
        Return the share outside in the known rounds that are most alike.

        Cats go out less in winter, and some only at night. The same season of
        other years counts, too, so the estimates get better over time.
        """
        rounds = self._rounds[before.outside_after]
        gap = _Round(before.time, after.time - before.time)
        if len(rounds) < MIN_ROUNDS or not gap.whole:
            return DEFAULT_SHARE
        index = bisect_left(rounds, gap.day_of_year, key=lambda item: item.day_of_year)
        # The end of December is next to the start of January
        nearby = [
            rounds[position % len(rounds)]
            for position in range(
                index - NEARBY_ROUNDS,
                min(index + NEARBY_ROUNDS, index - NEARBY_ROUNDS + len(rounds)),
            )
        ]
        alike = nsmallest(ALIKE_ROUNDS, nearby, key=gap.difference)
        return sum((item.away for item in alike), timedelta()) / sum(
            (item.whole for item in alike), timedelta()
        )


class _TimelineBuilder:
    """Turns the sightings of a cat into trips."""

    def __init__(self, first: Sighting, habits: _Habits) -> None:
        """Start with the first sighting."""
        self.timeline = Timeline(first=first.time)
        self.since = first.time
        self._habits = habits
        # When the cat went out, and whether that is estimated
        self._left = (first.time, True) if first.outside_before else None

    def come_back(self, time: datetime, *, is_estimated: bool) -> None:
        """End the current trip."""
        if self._left is not None and time - self._left[0] >= GLITCH:
            self.timeline.trips.append(
                Trip(self._left[0], time, self._left[1] or is_estimated)
            )
        self._left = None
        self.since = time

    def leave(self, time: datetime, *, is_estimated: bool) -> None:
        """Start a trip."""
        self._left = (time, is_estimated)
        self.since = time

    def bridge(self, before: Sighting, after: Sighting) -> None:
        """Add what the flap has missed between two sightings."""
        gap = after.time - before.time
        fits = _fits(before, after)
        # A cat that was seen leaving and coming back may be away for long
        if gap > MAX_GAP and not (fits and before.outside_after):
            self.timeline.unknown.append((before.time, after.time))
        if fits:
            return
        share = 0 if gap > MAX_GAP else self._habits.share(before, after)
        if before.outside_after:
            self.come_back(before.time + gap * share, is_estimated=True)
        else:
            self.leave(after.time - gap * share, is_estimated=True)

    def cross(self, sighting: Sighting) -> None:
        """Add a crossing that the flap has seen."""
        if sighting.outside_after:
            self.leave(sighting.time, is_estimated=False)
        else:
            self.come_back(sighting.time, is_estimated=False)

    def finish(self, last: Sighting, now: datetime) -> Timeline:
        """Add the current state."""
        if now - last.time > MAX_GAP:
            self.timeline.unknown.append((last.time, now))
            self.come_back(last.time, is_estimated=True)
            return self.timeline
        if self._left is not None:
            self.timeline.trips.append(Trip(self._left[0], None, self._left[1]))
        self.timeline.is_outside = last.outside_after
        self.timeline.since = self.since
        return self.timeline


def _build_timeline(seen: list[Sighting], now: datetime) -> Timeline:
    """Turn the sightings of a cat into trips."""
    builder = _TimelineBuilder(seen[0], _Habits(seen))
    for index, sighting in enumerate(seen):
        if index:
            builder.bridge(seen[index - 1], sighting)
        if sighting.is_crossing:
            builder.cross(sighting)
    return builder.finish(seen[-1], now)


def _overlap(
    start: datetime, end: datetime, other_start: datetime, other_end: datetime
) -> float:
    """Return the common seconds of two periods."""
    return max(0.0, (min(end, other_end) - max(start, other_start)).total_seconds())


def count_periods(
    timeline: Timeline, bounds: list[datetime], now: datetime
) -> list[Statistics]:
    """Return the statistics of the periods between the bounds."""
    result = []
    for start, end in pairwise(bounds):
        period = Statistics(start)
        if timeline.first is not None:
            period.covered = _overlap(start, end, timeline.first, now) - sum(
                _overlap(start, min(end, now), *span) for span in timeline.unknown
            )
        for trip in timeline.trips:
            seconds = _overlap(start, end, trip.start, trip.end or now)
            period.outside += seconds
            if trip.is_estimated:
                period.estimated += seconds
            period.trips += start <= trip.start < end
        result.append(period)
    return result
