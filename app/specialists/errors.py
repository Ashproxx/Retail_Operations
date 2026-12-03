"""Lightweight route errors; importing routes must not register candidate tables."""


class CandidateChanged(ValueError):
    pass


class PrivateFieldsUnavailable(ValueError):
    pass
