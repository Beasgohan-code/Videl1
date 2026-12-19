"""Clone bot quota rules across free, Premium, and clone-specific plans."""
from tests.harness import run


def test_clone_limit_caps_regular_premium_below_clone_plus_and_pro(monkeypatch):
    from core import plans

    monkeypatch.setattr(plans.config, "MAX_BOTS_PER_USER", 1)
    monkeypatch.setattr(plans.config, "CLONE_PREMIUM_BOTS", 2)
    monkeypatch.setattr(plans.config, "CLONE_PLUS_BOTS", 3)
    monkeypatch.setattr(plans.config, "CLONE_PRO_BOTS", 10)
    monkeypatch.setattr(plans.config, "OWNERS", set())

    async def tier(uid):
        return {30: "cloneplus", 40: "clonepro"}.get(uid)

    async def premium(uid):
        return uid in {20, 30, 40}

    monkeypatch.setattr(plans, "clone_tier", tier)
    monkeypatch.setattr(plans, "_premium", premium)

    async def check():
        assert await plans.clone_limit(10) == 1       # no paid entitlement
        assert await plans.clone_limit(20) == 2       # regular Videl Premium
        assert await plans.clone_limit(30) == 3       # Clone Plus
        assert await plans.clone_limit(40) == 10      # Clone Pro still takes precedence

    run(check())
