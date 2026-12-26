import pytest

from pytilpack import _retry


@pytest.mark.parametrize(
    ("delay", "max_delay", "expected"),
    [(10.0, 5.0, [5.0, 5.0, 5.0]), (1.0, 5.0, [1.0, 2.0, 4.0, 5.0, 5.0]), (5.0, 5.0, [5.0, 5.0])],
)
def test_backoff_is_limited_by_max_delay(delay: float, max_delay: float, expected: list[float]) -> None:
    backoff = _retry.Backoff(delay, exponential_base=2.0, max_delay=max_delay, max_jitter=0.0)
    waits = []
    for _ in expected:
        waits.append(backoff.wait(None))
        backoff.advance()
    assert waits == expected


def test_backoff_jitter_and_retry_after() -> None:
    backoff = _retry.Backoff(delay=10.0, exponential_base=2.0, max_delay=5.0, max_jitter=0.5)
    assert all(5.0 <= backoff.wait(None) <= 7.5 for _ in range(100))
    assert backoff.wait(30.0) == 30.0
