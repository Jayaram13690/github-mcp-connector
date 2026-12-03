class PolicyDenied(Exception):
    """A guard refused the action. ``safe_message`` is fit to show to the model; ``code`` goes to the audit log."""

    def __init__(self, safe_message: str, code: str) -> None:
        super().__init__(safe_message)
        self.safe_message = safe_message
        self.code = code
