from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    """What a target allows each day. The numbers belong to the target, not to this class."""

    searches_per_day: int
    units_per_day: int
    units_for_reads: int  # kept back so that writes cannot use up every unit
    write_cost: int
    read_cost: int
    timezone: str  # the days of the allowance start at midnight here
    list_size: int

    @property
    def writes_per_day(self) -> int:
        return (self.units_per_day - self.units_for_reads) // self.write_cost
