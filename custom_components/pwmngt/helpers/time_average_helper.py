"""A time-weighted average of a sensor over the last short while."""

from collections import deque


class TimeAverage:
    """The time-weighted average of a value over the last window_seconds
    -- each reading counts for as long as it was the current one, so it
    doesn't matter how often the sensor reports. Right after a start it is
    the average of what has been read so far."""

    def __init__(self, window_seconds: float) -> None:
        self._window = window_seconds
        self._readings: deque[tuple[float, float]] = deque()

    def add(self, now: float, value: float | None) -> None:
        """A new reading (now: epoch seconds). None (unavailable) starts
        over: an old reading must not fill the gap."""
        if value is None:
            self._readings.clear()
            return
        self._readings.append((now, value))
        # Keep the one reading that was current when the window began.
        while len(self._readings) > 1 and self._readings[1][0] <= now - self._window:
            self._readings.popleft()

    def average(self, now: float) -> float | None:
        """The average up to now, or None without a reading."""
        if not self._readings:
            return None
        begin = now - self._window
        total = weight = 0.0
        readings = list(self._readings)
        ends = [time for time, _ in readings[1:]] + [now]
        for (time, value), end in zip(readings, ends):
            seconds = end - max(time, begin)
            if seconds > 0:
                total += value * seconds
                weight += seconds
        return total / weight if weight else readings[-1][1]
