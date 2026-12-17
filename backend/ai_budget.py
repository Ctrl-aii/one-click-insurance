"""Per-process ceiling on accepted model-backed turns, additional to provider quotas."""
import os
import time
from collections import deque
from threading import Lock


class TurnBudget:
    def __init__(self):
        self.lock = Lock()
        self.hour = deque()
        self.minute = {}

    def admit(self, caller, now=None):
        def limit(key, default):
            try:
                return max(0, int(os.getenv(key, default)))
            except ValueError:
                return 0
        now = time.monotonic() if now is None else now
        with self.lock:
            while self.hour and self.hour[0] <= now - 3600:
                self.hour.popleft()
            if len(self.hour) >= limit("GIGACHAT_MAX_TURNS_PER_HOUR", 120):
                return False
            for key, turns in list(self.minute.items()):
                while turns and turns[0] <= now - 60:
                    turns.popleft()
                if not turns:
                    del self.minute[key]
            turns = self.minute.get(caller, deque())
            if len(turns) >= limit("GIGACHAT_MAX_TURNS_PER_MINUTE", 12):
                return False
            turns.append(now)
            self.minute[caller] = turns
            self.hour.append(now)
            return True


model_budget = TurnBudget()
