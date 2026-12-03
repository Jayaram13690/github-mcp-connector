from config import READ_TOOLSETS, Risk, Toolset
from policy import DefaultPolicyEngine, Principal, PrincipalType

ALL = frozenset(Toolset)  # every toolset enabled
user = Principal(PrincipalType.USER, "t", "u")


def test_enabled_read_allowed():
    assert DefaultPolicyEngine(ALL).decide(user, Toolset.REPOS, Risk.READ).allowed


def test_disabled_toolset_denied():
    d = DefaultPolicyEngine(frozenset({Toolset.CONTEXT})).decide(user, Toolset.REPOS, Risk.READ)
    assert not d.allowed and "disabled" in d.reason


def test_write_toolsets_denied_unless_flag_enabled():
    read_only = DefaultPolicyEngine(frozenset(READ_TOOLSETS))
    assert not read_only.decide(user, Toolset.REPOS_WRITE, Risk.WRITE).allowed
    assert not read_only.decide(user, Toolset.REPOS_DESTRUCTIVE, Risk.DESTRUCTIVE).allowed
    assert DefaultPolicyEngine(ALL).decide(user, Toolset.REPOS_WRITE, Risk.WRITE).allowed


def test_machine_write_requires_explicit_grant_and_never_destructive():
    engine = DefaultPolicyEngine(ALL)
    reader = Principal(PrincipalType.MACHINE, "t", "m", toolsets=frozenset(READ_TOOLSETS))
    writer = Principal(PrincipalType.MACHINE, "t", "m", toolsets=frozenset(READ_TOOLSETS | {Toolset.ISSUES_WRITE}))
    assert not engine.decide(reader, Toolset.ISSUES_WRITE, Risk.WRITE).allowed
    assert engine.decide(writer, Toolset.ISSUES_WRITE, Risk.WRITE).allowed
    everything = Principal(PrincipalType.MACHINE, "t", "m", toolsets=frozenset(Toolset))
    assert not engine.decide(everything, Toolset.REPOS_DESTRUCTIVE, Risk.DESTRUCTIVE).allowed


def test_machine_without_grant_denied():
    p = Principal(PrincipalType.MACHINE, "t", "m")
    assert not DefaultPolicyEngine(ALL).decide(p, Toolset.REPOS, Risk.READ).allowed


def test_principal_toolset_grant_restricts():
    p = Principal(PrincipalType.MACHINE, "t", "m", toolsets=frozenset({Toolset.ISSUES}))
    engine = DefaultPolicyEngine(ALL)
    assert engine.decide(p, Toolset.ISSUES, Risk.READ).allowed
    assert not engine.decide(p, Toolset.ACTIONS, Risk.READ).allowed


def test_repo_allowlist():
    p = Principal(PrincipalType.MACHINE, "t", "m", toolsets=frozenset(READ_TOOLSETS), repo_allowlist=frozenset({"org/ok"}))
    engine = DefaultPolicyEngine(ALL)
    assert engine.decide(p, Toolset.REPOS, Risk.READ, "Org/OK").allowed
    assert not engine.decide(p, Toolset.REPOS, Risk.READ, "org/other").allowed
