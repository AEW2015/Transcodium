"""The CLI, notebooks and Python callers share stable problem codes."""


class HawkEyeError(RuntimeError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class Busy(HawkEyeError):
    def __init__(self):
        super().__init__("busy", "Another job owns HawkEye. Wait for it to finish, then try again.")


class Cancelled(HawkEyeError):
    def __init__(self):
        super().__init__("cancelled", "Job cancelled. No output was published.")


def require(condition, code, message):
    if not condition:
        raise HawkEyeError(code, message)
