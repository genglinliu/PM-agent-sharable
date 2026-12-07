"""Wall-clock policy for real-time workspaces; upstream ARE remains unmodified."""
import time

from are.simulation.time_manager import TimeManager


class WallClockTimeManager(TimeManager):
    """Always read the OS clock. Processing gates live in HumanSession.

    Native applications and notifications share this same manager, so tool
    timestamps cannot drift from the clock delivered to the agent and browser.
    """

    def time(self):
        return time.time()

    def time_passed(self):
        return self.time() - self.start_time

    def pause(self):
        # Pausing processing must never freeze or offset real time.
        pass

    def resume(self):
        pass

    def reset(self, start_time=None):
        if start_time is not None:
            raise ValueError("Real-time workspaces use the system clock; no custom start time")
        super().reset()

    def add_offset(self, offset):
        if offset != 0:
            raise ValueError("Real-time workspaces cannot advance or offset the system clock")

    def set_offset(self, offset):
        self.add_offset(offset)
