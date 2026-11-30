import json

import pytest

from onboarded_agent.guardrails import GuardrailError, Policy, redact


@pytest.mark.parametrize("ref,code", [
    ("app:.env", "denied_path"),
    ("app:id_rsa", "denied_path"),
    ("app:src/../../outside.txt", "outside_root"),
    ("app:/etc/passwd", "outside_root"),
    ("app:src/escape.ts", "outside_root"),          # symlink resolving outside the clone
    ("other:src/x.ts", "unknown_repo"),
    ("no-colon", "bad_ref"),
])
def test_read_refusals(box, ref, code):
    with pytest.raises(GuardrailError) as e:
        box.read_file(ref)
    assert e.value.code == code


def test_env_examples_are_allowed(env, tenant):
    (env["clone"] / ".env.example").write_text("API_KEY=\n")
    p = Policy(roots=dict(tenant.roots))
    assert p.denied(".env.example") is None
    assert p.denied("config/.env.production") == ".env.*"


def test_read_redacts_and_marks_seen(box):
    s = box.read_file("app:./src/auth/refresh-tokens.service.ts")
    assert s.ref == "app:src/auth/refresh-tokens.service.ts"
    assert "Zx9kq2Lm8vBn4Rt7" not in s.text and "[REDACTED:quoted-secret]" in s.text
    assert s.redactions == 1
    assert s.ref in box.seen


def test_redact_patterns():
    text, n = redact("k=AKIAIOSFODNN7EXAMPLE u=postgres://app:s3cretpass@db/x t=ghp_" + "a" * 36)
    assert n == 3 and "AKIA" not in text and "s3cretpass" not in text and "ghp_" not in text


def test_budget(box):
    box.policy.max_tool_calls = 2
    box.list_operations()
    box.list_operations()
    with pytest.raises(GuardrailError) as e:
        box.list_operations()
    assert e.value.code == "budget_exceeded"


def test_audit_log_records_refusals_without_secrets(box, env):
    box.read_file("app:src/auth/msal-error.util.ts")
    with pytest.raises(GuardrailError):
        box.read_file("app:.env")
    assert box.grep("sk-ant-REALLYSECRETKEYVALUE12345678").hits == []   # .env is never searched
    rows = [json.loads(x) for x in (env["home"] / "audit.jsonl").read_text().splitlines()]
    assert [r["ok"] for r in rows] == [True, False, True]
    assert rows[1]["error"] == "denied_path"
    assert "REALLYSECRET" not in (env["home"] / "audit.jsonl").read_text()


def test_grep_skips_denied_files_and_redacts(box):
    r = box.grep("API_KEY")
    assert all(not h.ref.endswith(".env") for h in r.hits)
    r = box.grep("invalid_grant")
    assert {h.ref for h in r.hits} == {"app:src/auth/refresh-tokens.service.ts", "app:src/auth/msal-error.util.ts"}