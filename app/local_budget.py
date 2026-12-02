"""Bound interactive encoding: software is exclusive; a hybrid job can join one merge."""
import threading


class LocalBudget:
    def __init__(self):
        self.lock = threading.Lock()
        self.local = 0
        self.preview = False
        self.waiting_preview = 0

    def enter_local(self):
        with self.lock:
            if self.preview or self.waiting_preview:
                return False
            self.local += 1
            return True

    def leave_local(self):
        with self.lock:
            self.local -= 1

    def enter_preview(self, hybrid=False):
        with self.lock:
            if self.preview or self.local > (1 if hybrid else 0):
                return False
            self.preview = True
            return True

    def cpu_fallback_allowed(self):
        with self.lock:
            return self.local == 0

    def leave_preview(self):
        with self.lock:
            self.preview = False

    def request_preview(self, delta):
        with self.lock:
            self.waiting_preview += delta
