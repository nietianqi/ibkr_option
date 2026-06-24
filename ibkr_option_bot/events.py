from __future__ import annotations

from datetime import datetime, timezone

from .models import EventConfig, FilterConfig


class EventFilter:
    def __init__(self, config: EventConfig, filters: FilterConfig):
        self.config = config
        self.filters = filters

    def is_opening_blocked(self, now: datetime | None = None) -> tuple[bool, str]:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)

        current_date = current.date()
        if current_date in self.config.blackout_dates:
            return True, f"manual blackout date: {current_date.isoformat()}"

        before_seconds = self.filters.no_trade_before_event_hours * 3600
        for event_time in self.config.event_datetimes:
            event_utc = event_time.astimezone(timezone.utc)
            seconds_until_event = (event_utc - current.astimezone(timezone.utc)).total_seconds()
            if 0 <= seconds_until_event <= before_seconds:
                return True, f"within {self.filters.no_trade_before_event_hours}h of event {event_time.isoformat()}"
            if current_date == event_utc.date():
                return True, f"event day blackout: {event_time.isoformat()}"

        return False, "no event blackout"

