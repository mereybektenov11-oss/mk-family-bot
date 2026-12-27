from app.channels.limits import PER_DAY, PER_MINUTE, SenderLimit


def test_sender_limit_warns_once_and_recovers() -> None:
    now = [0.0]
    limit = SenderLimit(lambda: now[0])
    assert [limit.check("a") for _ in range(PER_MINUTE)] == ["ok"] * PER_MINUTE
    assert [limit.check("a"), limit.check("a")] == ["warn", "drop"]
    assert limit.check("b") == "ok"
    now[0] = 61
    assert limit.check("a") == "ok"


def test_daily_limit() -> None:
    now = [0.0]
    limit = SenderLimit(lambda: now[0])
    for _ in range(PER_DAY):
        assert limit.check("a") == "ok"
        now[0] += 10
    assert limit.check("a") == "warn"
    now[0] += 86_400
    assert limit.check("a") == "ok"
