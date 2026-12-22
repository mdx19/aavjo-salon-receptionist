"""Single-stylist availability, half-hour starts, rolling two-week window."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import TypedDict

IST = timezone(timedelta(hours=5, minutes=30))
DURATIONS = {'haircut': 30, 'beard': 30, 'facial': 60}
OPEN, CLOSE, STEP, DAYS = 600, 1140, 30, 14


class Slot(TypedDict):
    service: str
    day: str
    minute: int


@dataclass(frozen=True)
class Clock:
    day: date
    minute: int

    @classmethod
    def now(cls):
        dt = datetime.now(IST)
        return cls(dt.date(), dt.hour * 60 + dt.minute)


def valid(slot: Slot, now: Clock, durations=None):
    durations = durations or DURATIONS
    day, minute = date.fromisoformat(slot['day']), slot['minute']
    return (now.day <= day < now.day + timedelta(days=DAYS)
            and OPEN <= minute and minute + durations[slot['service']] <= CLOSE
            and minute % STEP == 0 and (day != now.day or minute > now.minute))


def blocked_minutes(blocked, day):
    """Blocks may arrive as {day: [minutes]} or as a bare list for one day."""
    if isinstance(blocked, dict):
        return blocked.get(day, ())
    return blocked or ()


def available(slot: Slot, booked: list[Slot], now: Clock, durations=None, blocked=()):
    durations = durations or DURATIONS
    start = slot['minute']
    end = start + durations[slot['service']]
    blocked = blocked_minutes(blocked, slot['day'])
    return (valid(slot, now, durations) and not any(
        b['day'] == slot['day'] and b['minute'] < end
        and start < b['minute'] + durations.get(b['service'], STEP) for b in booked)
        and not any(b < end and start < b + STEP for b in blocked))


def nearest(slot: Slot, booked: list[Slot], now: Clock, durations=None, blocked=()):
    target = date.fromisoformat(slot['day']).toordinal() * 1440 + slot['minute']
    picked, rank = None, (float('inf'), 0)
    for offset in range(DAYS):
        day = now.day + timedelta(days=offset)
        for minute in range(OPEN, CLOSE, STEP):
            choice = {**slot, 'day': day.isoformat(), 'minute': minute}
            if available(choice, booked, now, durations, blocked):
                absolute = day.toordinal() * 1440 + minute
                score = (abs(absolute - target), -absolute)
                if score < rank:
                    picked, rank = choice, score
    return picked
