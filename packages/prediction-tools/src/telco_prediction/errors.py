from __future__ import annotations


class PredictionError(RuntimeError):
    retryable: bool = False


class InferenceError(PredictionError):
    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class ChurnPredictionError(PredictionError):
    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class FraudPredictionError(PredictionError):
    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class QoePredictionError(PredictionError):
    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable
