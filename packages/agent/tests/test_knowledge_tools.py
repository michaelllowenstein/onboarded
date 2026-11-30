from pathlib import Path

import pytest

from onboarded_agent.guardrails import GuardrailError
from onboarded_agent.knowledge import Tenant, read_env_file, tokenize


def test_tokenize_splits_paths_and_camel_case():
    assert tokenize("src/auth/refreshTokens.service.ts") == ["src", "auth", "refresh", "token", "servic", "ts"]


def test_stems_agree_across_inflections():
    assert tokenize("create created creates") == ["creat"] * 3
    assert tokenize("delete deletes deleted") == ["delet"] * 3


def test_roots_follow_generated_zsh_rules(env):
    d = {"config": {"repos": {"app": {"env": "ACME_REPO_APP", "default": "app"}}}}
    assert Tenant.resolve_roots("acme", d, {"ACME_REPO_APP": "/x/app"})["app"] == Path("/x/app")
    assert Tenant.resolve_roots("acme", d, {"ACME_ROOT": "/ws/repos"})["app"] == Path("/ws/repos/app")
    assert Tenant.resolve_roots("acme", d, {"OB_ROOT": "/r"})["app"] == Path("/r/app")


def test_instance_env_file_is_a_fallback(env):
    inst = env["home"] / "instances"
    inst.mkdir(parents=True)
    (inst / "acme.env").write_text(f"export ACME_REPO_APP={env['clone']}\nexport OB_TENANT=acme\n")
    assert read_env_file(inst / "acme.env")["OB_TENANT"] == "acme"
    t = Tenant.load("acme", repo_root=env["repo_root"], env={}, home=env["home"])
    assert t.roots["app"] == env["clone"]


def test_unknown_tenant_lists_known(env):
    with pytest.raises(FileNotFoundError, match="acme"):
        Tenant.load("nope", repo_root=env["repo_root"], env={}, home=env["home"])


def test_search_uses_glossary_vocabulary(tenant):
    # "ERP" appears in no path or label: it reaches invoice_sync only through glossary see_also
    hits = tenant.index.search("where do we pull data from the ERP", kinds={"operation"})
    assert hits[0].key == "invoice_sync"


def test_where_prefix_and_existence(box):
    op = box.where("inv")
    assert op.key == "invoice_sync"
    exists = {f.ref: f.exists for f in op.files}
    assert exists["app:src/invoices/missing.service.ts"] is False
    assert exists["app:src/invoices/invoices.controller.ts"] is True
    assert "app:src/invoices/invoices.controller.ts" in box.seen
    assert op.queues == ["invoice-sync"] and all(f.role != "queue" for f in op.files)


def test_where_natural_language(box):
    assert box.where("refreshing oauth tokens").key == "token_refresh"


def test_not_found_is_a_guardrail_error(box):
    with pytest.raises(GuardrailError) as e:
        box.explain("zzzz-no-such-term")
    assert e.value.code == "not_found"


def test_status_and_explain(box):
    assert [s.code for s in box.status()] == ["PENDING", "FAILED"]
    assert box.status("failed")[0].code == "FAILED"
    assert box.explain("ERP").key == "erp"


def test_scan_respects_scope_and_exclude(box):
    out = box.scan("console_log", "app:src")
    assert [(f.ref, f.line) for f in out] == [("app:src/auth/refresh-tokens.service.ts", 5)]
    assert box.scan("console_log", "app:tests") == []          # **/tests/** excluded


def test_validator_accepts_operation_keys_in_see_also(env):
    """validate_domain's cross-check allows see_also → operation key (the vocabulary mechanism),
    and still flags a reference to nothing."""
    import importlib.util
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location("vd", root / "packages/core/scripts/validate_domain.py")
    vd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vd)
    dom = {"tenant": {"slug": "acme"}, "operations": {"invoice_sync": {}},
           "glossary": {"erp": {"see_also": ["invoice_sync"]}, "x": {"see_also": ["nowhere"]}}}
    warnings = vd._cross_validate(dom, "acme")
    assert warnings == ["glossary[x].see_also references 'nowhere' which is not a glossary term or operation"]