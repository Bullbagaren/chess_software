"""Failed logins are counted per account + address, per account and per address."""

from app.services.login_limit import LoginLimiter


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make(pair=3, account=5, address=8, window=600):
    clock = Clock()
    limits = {"pair": pair, "account": account, "address": address}
    return LoginLimiter(limits, window, clock), clock


def fail(limiter, account, address, times):
    for _ in range(times):
        assert limiter.check(account, address) is None
        limiter.failed(account, address)


def test_a_few_mistakes_are_fine():
    limiter, _ = make()
    fail(limiter, "anna", "1.1.1.1", 2)
    assert limiter.check("anna", "1.1.1.1") is None


def test_locked_after_the_limit_and_free_again_after_the_window():
    limiter, clock = make()
    fail(limiter, "anna", "1.1.1.1", 3)
    blocked = limiter.check("anna", "1.1.1.1")
    assert blocked and blocked.retry_after == 600 and blocked.minutes == 10
    clock.now += 300
    assert limiter.check("anna", "1.1.1.1").retry_after == 300
    clock.now += 300
    assert limiter.check("anna", "1.1.1.1") is None


def test_others_at_the_same_address_can_still_log_in():
    limiter, _ = make()
    fail(limiter, "anna", "1.1.1.1", 3)
    assert limiter.check("bertil", "1.1.1.1") is None


def test_guessing_one_account_from_many_addresses_is_caught():
    limiter, _ = make()
    for i in range(5):
        fail(limiter, "anna", f"10.0.0.{i}", 1)
    assert limiter.check("anna", "10.0.0.99")


def test_one_address_trying_many_accounts_is_caught():
    limiter, _ = make()
    for i in range(8):
        fail(limiter, f"user{i}", "1.1.1.1", 1)
    assert limiter.check("someone-else", "1.1.1.1")
    assert limiter.check("someone-else", "2.2.2.2") is None


def test_the_right_password_forgets_own_mistakes_only():
    limiter, _ = make()
    fail(limiter, "anna", "1.1.1.1", 2)
    fail(limiter, "bertil", "1.1.1.1", 2)
    limiter.succeeded("anna", "1.1.1.1")
    fail(limiter, "anna", "1.1.1.1", 2)  # her count starts again: 2 of 3
    assert limiter.check("anna", "1.1.1.1") is None
    fail(limiter, "cecilia", "1.1.1.1", 2)  # the address count was kept: 8 of 8
    assert limiter.check("david", "1.1.1.1")
