import os
import sys
from typing import Any, cast

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth.models import User

from accounts.crypto import decrypt_value, encrypt_value
from accounts.models import UserLLMConfig
from decisions.models import DecisionRecord, DecisionStatus, LLMReflectionLog
from exports.services import generate_framework_markdown
from frameworks.models import Domain, Framework, Goal, Objective, StatusChoices, Why
from frameworks.services import remove_sample_frameworks, seed_sample_framework


@pytest.fixture
def user(db):
    return User.objects.create_user(
        username="testuser", email="test@example.com", password="password123"
    )


@pytest.fixture
def other_user(db):
    return User.objects.create_user(
        username="otheruser", email="other@example.com", password="password123"
    )


@pytest.fixture
def framework(user):
    return Framework.objects.create(owner=user, name="Personal Priorities")


@pytest.fixture
def domain(framework):
    return Domain.objects.create(framework=framework, name="Work & Vocation", display_order=1)


@pytest.fixture
def why(domain):
    return Why.objects.create(domain=domain, title="To do honest work", is_non_negotiable=True)


@pytest.fixture
def objective(domain, why):
    obj = Objective.objects.create(
        primary_domain=domain, title="Maintain craft excellence", status=StatusChoices.ACTIVE
    )
    obj.whys.add(why)
    return obj


@pytest.fixture
def goal(domain, objective):
    g = Goal.objects.create(primary_domain=domain, title="Ship MVP", status=StatusChoices.ACTIVE)
    g.objectives.add(objective)
    return g


# --- 1. Crypto & Accounts Tests ---


def test_crypto_roundtrip():
    raw = "sk-openrouter-secret-key-12345"
    enc = encrypt_value(raw)
    assert enc != raw
    dec = decrypt_value(enc)
    assert dec == raw
    assert decrypt_value("") == ""
    assert encrypt_value("") == ""


def test_user_llm_config_encryption(user):
    config = UserLLMConfig.objects.create(
        user=user, provider="openrouter", model_name="openrouter/anthropic/claude-3.5-sonnet"
    )
    config.api_key = "secret-key-test"
    config.save()

    assert config.api_key == "secret-key-test"
    assert config._encrypted_api_key != "secret-key-test"
    assert str(config).startswith("LLM Config for testuser")


def test_user_registration_and_login(db, client):
    response = client.post(
        "/accounts/register/",
        {
            "username": "newperson",
            "email": "new@example.com",
            "password": "strongpassword123",
            "password_confirm": "strongpassword123",
        },
    )
    assert response.status_code == 302
    assert User.objects.filter(username="newperson").exists()


def test_user_registration_mismatch(db, client):
    response = client.post(
        "/accounts/register/",
        {
            "username": "newperson2",
            "email": "new2@example.com",
            "password": "strongpassword123",
            "password_confirm": "wrong",
        },
    )
    assert response.status_code == 200
    assert not User.objects.filter(username="newperson2").exists()


def test_user_settings_update(client, user):
    client.force_login(user)
    response = client.post(
        "/accounts/settings/",
        {
            "provider": "openrouter",
            "model_name": "openrouter/anthropic/claude-3.5-sonnet",
            "api_base": "https://openrouter.ai/api/v1",
            "raw_api_key": "new-secret-api-key",
            "consent_given": True,
        },
    )
    assert response.status_code == 302
    config = user.llm_config
    assert config.provider == "openrouter"
    assert config.api_key == "new-secret-api-key"
    assert config.consent_given is True

    # Updating profile updates theme_preference
    profile_resp = client.post(
        "/accounts/settings/profile/",
        {
            "first_name": "NewFirst",
            "last_name": "NewLast",
            "email": user.email,
            "theme_preference": "dark",
        },
    )
    assert profile_resp.status_code == 302
    config.refresh_from_db()
    assert config.theme_preference == "dark"


def test_user_delete_account(client, user, framework):
    client.force_login(user)
    response = client.post("/accounts/delete-account/")
    assert response.status_code == 302
    assert not User.objects.filter(id=user.id).exists()
    assert not Framework.objects.filter(id=framework.id).exists()


# --- 2. Frameworks & Seeder Tests ---


def test_framework_str_and_relationships(framework, domain, why, objective, goal):
    assert str(framework) == f"Personal Priorities ({framework.owner.username})"
    assert str(domain) == "Work & Vocation"
    assert str(why) == "To do honest work"
    assert str(objective) == "Maintain craft excellence"
    assert str(goal) == "Ship MVP"
    assert objective.whys.first() == why
    assert goal.objectives.first() == objective


def test_sample_seeder_and_removal(user):
    sample_fw = seed_sample_framework(user)
    assert sample_fw.is_sample is True
    assert sample_fw.domains.count() >= 3
    assert Why.objects.filter(domain__framework=sample_fw).count() >= 4

    # Remove samples
    deleted_count = remove_sample_frameworks(user)
    assert deleted_count == 1
    assert not Framework.objects.filter(id=sample_fw.id).exists()


def test_workspace_view(client, user, framework, domain):
    client.force_login(user)
    response = client.get(f"/frameworks/framework/{framework.id}/")
    assert response.status_code == 200
    assert "Work &amp; Vocation" in response.content.decode()


def test_crud_domain(client, user, framework):
    client.force_login(user)
    # Create
    resp = client.post(
        f"/frameworks/framework/{framework.id}/domain/create/",
        {
            "name": "Personal Growth",
            "description": "Continuous learning and stewardship",
            "display_order": 2,
        },
    )
    assert resp.status_code == 302
    d = Domain.objects.get(name="Personal Growth")
    # Edit
    resp = client.post(
        f"/frameworks/domain/{d.id}/edit/",
        {
            "name": "Personal Development",
            "description": "Updated",
            "display_order": 3,
        },
    )
    assert resp.status_code == 302
    d.refresh_from_db()
    assert d.name == "Personal Development"
    # Delete
    resp = client.post(f"/frameworks/domain/{d.id}/delete/")
    assert resp.status_code == 302
    assert not Domain.objects.filter(id=d.id).exists()


def test_crud_why(client, user, domain):
    client.force_login(user)
    # Create Why
    resp = client.post(
        f"/frameworks/domain/{domain.id}/why/create/",
        {
            "title": "To provide for my dependents",
            "description": "Financial stewardship",
            "is_non_negotiable": True,
            "display_order": 1,
        },
    )
    assert resp.status_code == 302
    w = Why.objects.get(title="To provide for my dependents")
    assert w.is_non_negotiable is True
    # Edit Why
    resp = client.post(
        f"/frameworks/why/{w.id}/edit/",
        {
            "title": "To support my family well",
            "description": "Updated",
            "is_non_negotiable": False,
            "display_order": 2,
        },
    )
    assert resp.status_code == 302
    w.refresh_from_db()
    assert w.title == "To support my family well"
    assert w.is_non_negotiable is False
    # Delete
    resp = client.post(f"/frameworks/why/{w.id}/delete/")
    assert resp.status_code == 302
    assert not Why.objects.filter(id=w.id).exists()


def test_crud_objective_and_goal(client, user, framework, domain, why):
    client.force_login(user)
    # Create Objective
    resp = client.post(
        f"/frameworks/framework/{framework.id}/objective/create/",
        {
            "primary_domain": domain.id,
            "title": "Build emergency fund",
            "description": "Resilience buffer",
            "whys": [why.id],
            "status": "ACTIVE",
        },
    )
    assert resp.status_code == 302
    obj = Objective.objects.get(title="Build emergency fund")

    # Create Goal
    resp = client.post(
        f"/frameworks/framework/{framework.id}/goal/create/",
        {
            "primary_domain": domain.id,
            "title": "Save £10k",
            "description": "Over 2 years",
            "objectives": [obj.id],
            "status": "ACTIVE",
        },
    )
    assert resp.status_code == 302
    g = Goal.objects.get(title="Save £10k")

    # Delete Objective & Goal
    client.post(f"/frameworks/goal/{g.id}/delete/")
    client.post(f"/frameworks/objective/{obj.id}/delete/")
    assert not Goal.objects.filter(id=g.id).exists()
    assert not Objective.objects.filter(id=obj.id).exists()


def test_review_and_mark_reviewed(client, user, why, objective, goal):
    client.force_login(user)
    resp = client.get("/frameworks/review/")
    assert resp.status_code == 200

    resp = client.post(f"/frameworks/review/mark/why/{why.id}/", HTTP_HX_REQUEST="true")
    assert resp.status_code == 200
    why.refresh_from_db()
    assert why.last_reviewed_at is not None

    # Mark objective reviewed: verify update_fields preserves concurrent status changes
    objective.status = "PAUSED"
    objective.save()
    resp_obj = client.post(f"/frameworks/review/mark/objective/{objective.id}/")
    assert resp_obj.status_code == 302
    objective.refresh_from_db()
    assert objective.last_reviewed_at is not None
    assert objective.status == "PAUSED"


def test_status_update_with_update_fields(client, user, objective, goal):
    client.force_login(user)
    import datetime

    test_date = datetime.date(2025, 1, 1)
    objective.last_reviewed_at = test_date
    objective.save()

    # Post status change for objective: update_fields ensures last_reviewed_at is preserved
    resp = client.post(f"/frameworks/objective/{objective.id}/status/", {"status": "PAUSED"})
    assert resp.status_code == 302
    objective.refresh_from_db()
    assert objective.status == "PAUSED"
    assert objective.last_reviewed_at == test_date

    goal.last_reviewed_at = test_date
    goal.save()
    resp_g = client.post(f"/frameworks/goal/{goal.id}/status/", {"status": "COMPLETED"})
    assert resp_g.status_code == 302
    goal.refresh_from_db()
    assert goal.status == "COMPLETED"
    assert goal.last_reviewed_at == test_date


# --- 3. Decisions Tests ---


def test_decisions_workflow(client, user, framework, domain, why, objective):
    client.force_login(user)
    # List View
    resp_list = client.get("/decisions/")
    assert resp_list.status_code == 200

    # Create Decision (GET and invalid POST)
    resp_create_get = client.get("/decisions/create/")
    assert resp_create_get.status_code == 200

    resp_create_inv = client.post("/decisions/create/", {"title": ""})
    assert resp_create_inv.status_code == 200
    assert "title" in resp_create_inv.context["form"].errors

    # Create Decision
    resp = client.post(
        "/decisions/create/",
        {
            "title": "Promotion Offer",
            "proposal_description": "Step into VP Engineering role with 30% more travel",
            "affected_domains": [domain.id],
            "relevant_whys": [why.id],
            "supporting_objectives": [objective.id],
            "conflicting_objectives": [],
            "benefits_and_costs": "More money, less family time",
            "status": "EXPLORING",
        },
    )
    assert resp.status_code == 302
    dec = DecisionRecord.objects.get(title="Promotion Offer")
    assert dec.affected_domains.first() == domain

    # Detail View
    resp = client.get(f"/decisions/{dec.id}/")
    assert resp.status_code == 200
    assert "Promotion Offer" in resp.content.decode()

    # Edit Decision (GET and valid POST)
    resp_edit_get = client.get(f"/decisions/{dec.id}/edit/")
    assert resp_edit_get.status_code == 200

    resp = client.post(
        f"/decisions/{dec.id}/edit/",
        {
            "title": "Promotion Offer (Revised)",
            "proposal_description": "Negotiated remote options",
            "status": "DECIDED",
            "decision_outcome": "Accepted with remote boundary",
        },
    )
    assert resp.status_code == 302
    dec.refresh_from_db()
    assert dec.status == DecisionStatus.DECIDED

    # Delete Decision (GET confirm and POST delete)
    resp_del_get = client.get(f"/decisions/{dec.id}/delete/")
    assert resp_del_get.status_code == 200

    resp = client.post(f"/decisions/{dec.id}/delete/")
    assert resp.status_code == 302
    assert not DecisionRecord.objects.filter(id=dec.id).exists()


# --- 4. Exports & LLM Adapter Tests ---


def test_markdown_export(client, user, framework, domain, why, objective, goal):
    client.force_login(user)
    md = generate_framework_markdown(framework, include_instructions=True)
    assert "# Framework: Personal Priorities" in md
    assert "## Domain: Work & Vocation" in md
    assert "Facilitator Instructions for LLM" in md
    assert "# PrioritySuite — Personal Priorities" in md

    # Web View & Download
    resp = client.get(f"/exports/framework/{framework.id}/")
    assert resp.status_code == 200

    resp = client.get(f"/exports/framework/{framework.id}/?download=1")
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("text/markdown")


@patch("litellm.completion")
def test_llm_service_reflection_mocked(mock_completion, user, framework):
    mock_response = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = (
        "### Stated Priorities\nYou value honest work.\n\n"
        "### Potential Tensions & Inferences\nI infer promotion creates time strain."
    )
    mock_response.choices = [mock_choice]
    mock_completion.return_value = mock_response

    from llm.service import generate_reflection

    success, reflection = generate_reflection(
        user_context_markdown="# Context",
        user_prompt="Examine this choice",
        provider="openrouter",
        model_name="openrouter/anthropic/claude-3.5-sonnet",
        api_key="test-key",
    )
    assert success is True
    assert "### Stated Priorities" in reflection
    assert mock_completion.called


def test_llm_service_disabled():
    from llm.service import generate_reflection

    success, msg = generate_reflection(
        user_context_markdown="# Context",
        user_prompt="Hello",
        provider="none",
        model_name="",
    )
    assert success is False
    assert "disabled" in msg


@patch("litellm.completion")
def test_chat_view_reflection(mock_completion, client, user, framework, settings):
    settings.OLLAMA_ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
    mock_response = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Insightful reflection"
    mock_response.choices = [mock_choice]
    mock_completion.return_value = mock_response

    # Give consent
    config, _ = UserLLMConfig.objects.get_or_create(user=user)
    config.consent_given = True
    config.provider = "ollama"
    config.model_name = "ollama/llama3.1"
    config.save()

    client.force_login(user)
    resp = client.post(
        f"/llm/framework/{framework.id}/chat/",
        {
            "prompt": "Evaluate my framework",
        },
    )
    assert resp.status_code == 302
    assert LLMReflectionLog.objects.filter(framework=framework).exists()


# --- 5. Strict User Isolation Security Tests ---


def test_cross_user_isolation(client, user, other_user, framework, domain):
    client.force_login(other_user)
    # Attempting to access or delete another user's domain/framework must return 404
    resp = client.get(f"/frameworks/framework/{framework.id}/")
    assert resp.status_code == 404

    resp = client.post(f"/frameworks/domain/{domain.id}/delete/")
    assert resp.status_code == 404
    assert Domain.objects.filter(id=domain.id).exists()


# Additional Coverage Tests to exceed 85%


def test_crypto_custom_key():
    from accounts.crypto import get_cipher

    with patch("accounts.crypto.settings") as mock_settings:
        mock_settings.SECRET_KEY = "test"
        mock_settings.ENCRYPTION_KEY = "custom-key-of-any-arbitrary-length"
        cipher = get_cipher()
        assert cipher is not None


def test_crypto_legacy_sha256_backward_compatibility(settings):
    import base64
    import hashlib

    from cryptography.fernet import Fernet

    from accounts.crypto import decrypt_value

    # Case 1: Derived from SECRET_KEY when ENCRYPTION_KEY is empty
    settings.ENCRYPTION_KEY = ""
    settings.SECRET_KEY = "test-secret-key-12345"
    raw_key = settings.SECRET_KEY
    legacy_key = base64.urlsafe_b64encode(hashlib.sha256(raw_key.encode("utf-8")).digest())
    legacy_cipher = Fernet(legacy_key)
    secret_text = "sk-legacy-test-api-key-12345"
    legacy_ciphertext = legacy_cipher.encrypt(secret_text.encode("utf-8")).decode("utf-8")

    # MultiFernet must seamlessly decrypt ciphertext created with legacy SHA-256 key
    decrypted = decrypt_value(legacy_ciphertext)
    assert decrypted == secret_text

    # Case 2: Direct Fernet ENCRYPTION_KEY with legacy derived fallback
    direct_key = Fernet.generate_key().decode("utf-8")
    settings.ENCRYPTION_KEY = direct_key
    legacy_direct_key = base64.urlsafe_b64encode(
        hashlib.sha256(direct_key.encode("utf-8")).digest()
    )
    legacy_direct_cipher = Fernet(legacy_direct_key)
    legacy_direct_ciphertext = legacy_direct_cipher.encrypt(secret_text.encode("utf-8")).decode(
        "utf-8"
    )
    decrypted_direct = decrypt_value(legacy_direct_ciphertext)
    assert decrypted_direct == secret_text


def test_ipv6_loopback_not_restricted():
    import ipaddress

    from accounts.forms import is_restricted_ip

    # RFC 4291 defines ::1 as loopback, but ip.is_reserved is True for 0000::/8.
    # Our loopback exemption must ensure is_restricted_ip returns False.
    assert is_restricted_ip(ipaddress.IPv6Address("::1")) is False
    assert is_restricted_ip(ipaddress.IPv4Address("127.0.0.1")) is False
    # Link-local / metadata IPs are restricted; public unicast is not
    assert is_restricted_ip(ipaddress.IPv4Address("169.254.169.254")) is True
    assert is_restricted_ip(ipaddress.IPv4Address("8.8.8.8")) is False


def test_crypto_decrypt_failure():
    assert decrypt_value("invalid-gibberish-string") == ""


def test_decision_views_edge_cases(client, user, framework, domain, why, objective):
    client.force_login(user)
    # Decision reflection when consent not given
    cfg, _ = UserLLMConfig.objects.get_or_create(user=user)
    cfg.consent_given = False
    cfg.save()

    dec = DecisionRecord.objects.create(
        framework=framework,
        title="Test Dec",
        proposal_description="Test desc",
    )
    dec.affected_domains.add(domain)
    dec.relevant_whys.add(why)
    dec.supporting_objectives.add(objective)
    dec.conflicting_objectives.add(objective)
    dec.benefits_and_costs = "Benefits notes"
    dec.alternatives_considered = "Alt notes"
    dec.unresolved_questions = "Q notes"
    dec.decision_outcome = "Outcome notes"
    dec.save()

    # Reflect view redirects with warning when no consent
    resp = client.post(f"/decisions/{dec.id}/reflect/")
    assert resp.status_code == 302

    # Export decision download
    resp = client.get(f"/exports/decision/{dec.id}/?download=1")
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("text/markdown")

    # Export decision html preview
    resp = client.get(f"/exports/decision/{dec.id}/")
    assert resp.status_code == 200

    # Test reflection execution on decision with mocked litellm
    cfg.consent_given = True
    cfg.provider = "openrouter"
    cfg.model_name = "openrouter/anthropic/claude-3.5-sonnet"
    cfg.api_base = "https://openrouter.ai/api/v1"
    cfg.api_key = "sk-or-test-key"
    cfg.save()

    with patch("litellm.completion") as mock_comp:
        mock_resp = MagicMock()
        mock_resp.choices = [MagicMock(message=MagicMock(content="### Stated Priorities\nGood"))]
        mock_comp.return_value = mock_resp

        resp = client.post(f"/decisions/{dec.id}/reflect/", {"prompt": "Analyze tensions"})
        assert resp.status_code == 302
        assert dec.reflections.count() >= 1


def test_framework_views_modals_and_gets(client, user, framework, domain, why, objective, goal):
    client.force_login(user)

    # GET forms
    assert client.get(f"/frameworks/framework/{framework.id}/domain/create/").status_code == 200
    assert client.get(f"/frameworks/domain/{domain.id}/edit/").status_code == 200
    assert client.get(f"/frameworks/domain/{domain.id}/delete/").status_code == 200
    assert client.get(f"/frameworks/domain/{domain.id}/why/create/").status_code == 200
    assert client.get(f"/frameworks/why/{why.id}/edit/").status_code == 200
    assert client.get(f"/frameworks/why/{why.id}/delete/").status_code == 200
    assert client.get(f"/frameworks/framework/{framework.id}/objective/create/").status_code == 200
    assert client.get(f"/frameworks/objective/{objective.id}/edit/").status_code == 200
    assert client.get(f"/frameworks/objective/{objective.id}/delete/").status_code == 200
    assert client.get(f"/frameworks/framework/{framework.id}/goal/create/").status_code == 200
    assert client.get(f"/frameworks/goal/{goal.id}/edit/").status_code == 200
    assert client.get(f"/frameworks/goal/{goal.id}/delete/").status_code == 200
    assert client.get("/decisions/create/").status_code == 200

    # Mark reviewed for objective and goal
    resp = client.post(
        f"/frameworks/review/mark/objective/{objective.id}/", HTTP_HX_REQUEST="true"
    )
    assert resp.status_code == 200
    resp = client.post(f"/frameworks/review/mark/goal/{goal.id}/", HTTP_HX_REQUEST="true")
    assert resp.status_code == 200

    # Filter review by status
    assert client.get("/frameworks/review/?status=ACTIVE").status_code == 200


def test_chat_view_empty_and_no_consent(client, user, framework):
    client.force_login(user)
    cfg, _ = UserLLMConfig.objects.get_or_create(user=user)
    cfg.consent_given = False
    cfg.save()

    # GET chat
    assert client.get(f"/llm/framework/{framework.id}/chat/").status_code == 200

    # POST without consent
    resp = client.post(f"/llm/framework/{framework.id}/chat/", {"prompt": "Hello"})
    assert resp.status_code == 302

    # POST with consent but empty prompt
    cfg.consent_given = True
    cfg.save()
    resp = client.post(f"/llm/framework/{framework.id}/chat/", {"prompt": ""})
    assert resp.status_code == 302


# --- Tests for Copilot Review Fixes ---


def test_secret_key_production_error():
    import importlib
    import os
    import sys
    from unittest.mock import patch

    from django.conf import settings

    old_debug = getattr(settings, "DEBUG", True)
    # Ensure config.settings raises ValueError when imported with empty key and DEBUG=False
    with patch.dict(os.environ, {"DJANGO_SECRET_KEY": "", "DEBUG": "False"}):
        if "config.settings" in sys.modules:
            del sys.modules["config.settings"]
        with pytest.raises(ValueError, match="DJANGO_SECRET_KEY must be set in production"):
            importlib.import_module("config.settings")

    # Restore settings module for subsequent tests
    if "config.settings" in sys.modules:
        del sys.modules["config.settings"]
    importlib.import_module("config.settings")
    settings._setup()
    settings.DEBUG = old_debug


def test_api_base_ssrf_validation(client, user):
    client.force_login(user)
    # Metadata IP blocked
    resp = client.post(
        "/accounts/settings/",
        {
            "provider": "openrouter",
            "model_name": "openrouter/anthropic/claude-3.5-sonnet",
            "api_base": "http://169.254.169.254/latest/meta-data/",
            "consent_given": True,
            "theme_preference": "auto",
        },
    )
    assert resp.status_code == 200
    assert "cloud metadata endpoints is prohibited" in resp.content.decode()

    # OpenRouter non-https blocked
    resp = client.post(
        "/accounts/settings/",
        {
            "provider": "openrouter",
            "model_name": "openrouter/anthropic/claude-3.5-sonnet",
            "api_base": "http://openrouter.ai/api/v1",
            "consent_given": True,
            "theme_preference": "auto",
        },
    )
    assert resp.status_code == 200
    assert "OpenRouter connections must use HTTPS" in resp.content.decode()


def test_admin_queryset_filtering(user, other_user, framework, domain, why, objective, goal):
    from django.contrib.admin.sites import AdminSite

    from accounts.admin import UserLLMConfigAdmin
    from accounts.models import UserLLMConfig
    from decisions.admin import DecisionRecordAdmin
    from frameworks.admin import (
        DomainAdmin,
        FrameworkAdmin,
        GoalAdmin,
        ObjectiveAdmin,
        WhyAdmin,
    )

    site = AdminSite()
    f_admin = FrameworkAdmin(Framework, site)
    d_admin = DomainAdmin(Domain, site)
    w_admin = WhyAdmin(Why, site)
    o_admin = ObjectiveAdmin(Objective, site)
    g_admin = GoalAdmin(Goal, site)
    dec_admin = DecisionRecordAdmin(DecisionRecord, site)
    llm_admin = UserLLMConfigAdmin(UserLLMConfig, site)

    # Regular staff user (not superuser)
    other_user.is_staff = True
    other_user.save()

    request = MagicMock()
    request.user = other_user
    assert f_admin.get_queryset(request).count() == 0
    assert d_admin.get_queryset(request).count() == 0
    assert w_admin.get_queryset(request).count() == 0
    assert o_admin.get_queryset(request).count() == 0
    assert g_admin.get_queryset(request).count() == 0
    assert dec_admin.get_queryset(request).count() == 0
    assert llm_admin.get_queryset(request).count() == 0

    # User's own staff request
    user_req = MagicMock()
    user_req.user = user
    user_req.user.is_superuser = False
    assert w_admin.get_queryset(user_req).count() >= 1
    assert o_admin.get_queryset(user_req).count() >= 1
    assert g_admin.get_queryset(user_req).count() >= 1

    # Permissions on UserOwnedAdmin (Why, Objective, Goal) and UserLLMConfigAdmin
    cfg, _ = UserLLMConfig.objects.get_or_create(user=user)
    with patch.object(User, "has_perm", return_value=True):
        assert w_admin.has_change_permission(user_req, why) is True
        assert w_admin.has_delete_permission(user_req, why) is True
        assert w_admin.has_change_permission(request, why) is False
        assert w_admin.has_delete_permission(request, why) is False

        assert o_admin.has_change_permission(user_req, objective) is True
        assert o_admin.has_delete_permission(user_req, objective) is True
        assert o_admin.has_change_permission(request, objective) is False
        assert o_admin.has_delete_permission(request, objective) is False

        assert g_admin.has_change_permission(user_req, goal) is True
        assert g_admin.has_delete_permission(user_req, goal) is True
        assert g_admin.has_change_permission(request, goal) is False
        assert g_admin.has_delete_permission(request, goal) is False

        assert llm_admin.has_change_permission(user_req, cfg) is True
        assert llm_admin.has_delete_permission(user_req, cfg) is True
        assert llm_admin.has_change_permission(request, cfg) is False
        assert llm_admin.has_delete_permission(request, cfg) is False

        u_field = llm_admin.formfield_for_foreignkey(
            UserLLMConfig._meta.get_field("user"), user_req
        )
        assert u_field.queryset.count() == 1
        llm_admin.save_model(user_req, cfg, None, False)
        assert cfg.user == user
        assert llm_admin.has_add_permission(user_req) is False

    # Foreign key and M2M formfield scoping for regular staff
    fw_field = d_admin.formfield_for_foreignkey(Domain._meta.get_field("framework"), request)
    assert fw_field.queryset.filter(owner=other_user).count() == 0
    assert fw_field.queryset.filter(owner=user).count() == 0

    w_field = w_admin.formfield_for_foreignkey(Why._meta.get_field("domain"), user_req)
    assert w_field.queryset.filter(framework__owner=user).count() >= 1

    o_field = o_admin.formfield_for_foreignkey(
        Objective._meta.get_field("primary_domain"), user_req
    )
    assert o_field.queryset.filter(framework__owner=user).count() >= 1

    o_whys = o_admin.formfield_for_manytomany(Objective._meta.get_field("whys"), user_req)
    assert o_whys.queryset.filter(domain__framework__owner=user).count() >= 1

    o_domains = o_admin.formfield_for_manytomany(
        Objective._meta.get_field("related_domains"), user_req
    )
    assert o_domains.queryset.filter(framework__owner=user).count() >= 1

    g_field = g_admin.formfield_for_foreignkey(Goal._meta.get_field("primary_domain"), user_req)
    assert g_field.queryset.filter(framework__owner=user).count() >= 1

    g_objs = g_admin.formfield_for_manytomany(Goal._meta.get_field("objectives"), user_req)
    assert g_objs.queryset.filter(primary_domain__framework__owner=user).count() >= 1

    g_domains = g_admin.formfield_for_manytomany(Goal._meta.get_field("related_domains"), user_req)
    assert g_domains.queryset.filter(framework__owner=user).count() >= 1

    # FrameworkAdmin save_model and formfield_for_foreignkey
    new_fw = Framework(name="New Staff FW")
    f_admin.save_model(user_req, new_fw, None, False)
    assert new_fw.owner == user

    fw_owner_field = f_admin.formfield_for_foreignkey(Framework._meta.get_field("owner"), user_req)
    assert fw_owner_field.queryset.count() == 1
    assert fw_owner_field.queryset.first() == user

    dec_fw_field = dec_admin.formfield_for_foreignkey(
        DecisionRecord._meta.get_field("framework"), request
    )
    assert dec_fw_field.queryset.filter(owner=other_user).count() == 0

    # Create UserLLMConfig for user
    UserLLMConfig.objects.get_or_create(user=user)

    # Superuser strict privacy isolation: superusers do NOT see other users' private data
    request.user.is_superuser = True
    assert f_admin.get_queryset(request).count() == 0
    assert d_admin.get_queryset(request).count() == 0
    assert w_admin.get_queryset(request).count() == 0
    assert o_admin.get_queryset(request).count() == 0
    assert g_admin.get_queryset(request).count() == 0
    assert llm_admin.get_queryset(request).count() == 0

    assert f_admin.has_view_permission(request, framework) is False
    assert w_admin.has_view_permission(request, why) is False
    assert o_admin.has_view_permission(request, objective) is False
    assert g_admin.has_view_permission(request, goal) is False
    assert llm_admin.has_view_permission(request, cfg) is False


def test_decision_empty_prompt_uses_default(client, user, framework):
    client.force_login(user)
    cfg, _ = UserLLMConfig.objects.get_or_create(user=user)
    cfg.consent_given = True
    cfg.provider = "ollama"
    cfg.model_name = "ollama/llama3.1"
    cfg.save()

    dec = DecisionRecord.objects.create(
        framework=framework,
        title="Default Prompt Test",
        proposal_description="Test description",
    )

    with patch("decisions.views.generate_reflection") as mock_gen:
        mock_gen.return_value = (True, "Analysis response")
        resp = client.post(f"/decisions/{dec.id}/reflect/", {"prompt": "   "})
        assert resp.status_code == 302
        assert mock_gen.called
        # Verify the prompt sent was not blank
        called_prompt = mock_gen.call_args[1]["user_prompt"]
        assert "Analyze the cross-domain tensions" in called_prompt


def test_registration_password_policy(client, db):
    # Common password rejected
    resp = client.post(
        "/accounts/register/",
        {
            "username": "weakuser1",
            "email": "weak1@example.com",
            "password": "password",
            "password_confirm": "password",
        },
    )
    assert resp.status_code == 200
    assert not User.objects.filter(username="weakuser1").exists()

    # Short password rejected
    resp = client.post(
        "/accounts/register/",
        {
            "username": "weakuser2",
            "email": "weak2@example.com",
            "password": "abc",
            "password_confirm": "abc",
        },
    )
    assert resp.status_code == 200
    assert not User.objects.filter(username="weakuser2").exists()


def test_decision_export_instructions_and_filename_sanitization(client, user, framework):
    client.force_login(user)
    dec = DecisionRecord.objects.create(
        framework=framework,
        title='Unsafe\r\nTitle "With" Slashes/And/Quotes',
        proposal_description="Test proposal",
    )
    # Decision export content contains facilitator instructions
    resp = client.get(f"/exports/decision/{dec.id}/")
    assert resp.status_code == 200
    assert "Facilitator Instructions for LLM" in resp.context["markdown_content"]

    # Download header does not contain newlines or double quotes from the title
    resp_dl = client.get(f"/exports/decision/{dec.id}/?download=1")
    assert resp_dl.status_code == 200
    cd = resp_dl["Content-Disposition"]
    assert "\r" not in cd and "\n" not in cd
    assert 'filename="decision_unsafe-title-with-slashesandquotes.md"' in cd


def test_user_llm_admin_add_and_ownership_enforcement(user, other_user):
    from django.contrib.admin.sites import AdminSite

    from accounts.admin import UserLLMConfigAdmin

    site = AdminSite()
    llm_admin = UserLLMConfigAdmin(UserLLMConfig, site)

    other_user.is_staff = True
    other_user.save()

    request = MagicMock()
    request.user = other_user

    # other_user has no config yet -> has_add_permission is True
    assert llm_admin.has_add_permission(request) is True

    # User field foreignkey is scoped to other_user only
    user_field = llm_admin.formfield_for_foreignkey(UserLLMConfig._meta.get_field("user"), request)
    assert user_field.queryset.count() == 1
    assert user_field.queryset.first() == other_user

    # When saved, non-superuser cannot set user to another user
    obj = UserLLMConfig(user=user, provider="ollama")
    llm_admin.save_model(request, obj, form=MagicMock(), change=False)
    assert obj.user == other_user
    obj.save()

    # Once other_user has a config, has_add_permission becomes False (OneToOne)
    assert llm_admin.has_add_permission(request) is False


# --- 13. Phase 2 Enhancements Tests ---


def test_domain_and_why_reordering(client, user, other_user, framework, domain):
    from frameworks.models import Domain, Why

    domain2 = Domain.objects.create(framework=framework, name="Second Domain", display_order=2)
    client.force_login(user)

    # Move domain 1 down
    resp = client.post(f"/frameworks/domain/{domain.id}/move/down/")
    assert resp.status_code == 302
    domain.refresh_from_db()
    domain2.refresh_from_db()
    assert domain.display_order == 2
    assert domain2.display_order == 1

    # Move domain 1 down again (boundary test - already at bottom)
    client.post(f"/frameworks/domain/{domain.id}/move/down/")
    domain.refresh_from_db()
    assert domain.display_order == 2

    # Move domain 1 back up
    client.post(f"/frameworks/domain/{domain.id}/move/up/")
    domain.refresh_from_db()
    domain2.refresh_from_db()
    assert domain.display_order == 1
    assert domain2.display_order == 2

    # Boundary test up (already at top)
    client.post(f"/frameworks/domain/{domain.id}/move/up/")
    domain.refresh_from_db()
    assert domain.display_order == 1

    # Cross-user isolation on domain move
    client.force_login(other_user)
    resp_cross = client.post(f"/frameworks/domain/{domain.id}/move/down/")
    assert resp_cross.status_code == 404

    # Why reordering
    client.force_login(user)
    why1 = Why.objects.create(domain=domain, title="Why 1", display_order=1)
    why2 = Why.objects.create(domain=domain, title="Why 2", display_order=2)

    resp_why = client.post(f"/frameworks/why/{why1.id}/move/down/")
    assert resp_why.status_code == 302
    why1.refresh_from_db()
    why2.refresh_from_db()
    assert why1.display_order == 2
    assert why2.display_order == 1

    client.post(f"/frameworks/why/{why1.id}/move/up/")
    why1.refresh_from_db()
    assert why1.display_order == 1

    # Cross-user isolation on why move
    client.force_login(other_user)
    assert client.post(f"/frameworks/why/{why1.id}/move/down/").status_code == 404

    # Both domains starting with default order 0: moving up does not produce negative display_order
    client.force_login(user)
    d_zero_a = Domain.objects.create(framework=framework, name="Zero A", display_order=0)
    d_zero_b = Domain.objects.create(framework=framework, name="Zero B", display_order=0)
    client.post(f"/frameworks/domain/{d_zero_b.id}/move/up/")
    d_zero_a.refresh_from_db()
    d_zero_b.refresh_from_db()
    assert d_zero_a.display_order >= 0
    assert d_zero_b.display_order >= 0
    assert d_zero_b.display_order < d_zero_a.display_order


def test_objective_and_goal_status_updates(client, user, other_user, objective, goal):
    client.force_login(user)

    # Update objective status
    resp = client.post(
        f"/frameworks/objective/{objective.id}/status/",
        {"status": StatusChoices.PAUSED, "next": "/frameworks/workspace/"},
    )
    assert resp.status_code == 302
    objective.refresh_from_db()
    assert objective.status == StatusChoices.PAUSED

    # Invalid status is ignored
    client.post(f"/frameworks/objective/{objective.id}/status/", {"status": "INVALID_STATUS"})
    objective.refresh_from_db()
    assert objective.status == StatusChoices.PAUSED

    # Cross-user isolation on objective status
    client.force_login(other_user)
    resp_cross = client.post(
        f"/frameworks/objective/{objective.id}/status/", {"status": StatusChoices.ACTIVE}
    )
    assert resp_cross.status_code == 404

    # Goal status update
    client.force_login(user)
    resp_goal = client.post(
        f"/frameworks/goal/{goal.id}/status/", {"status": StatusChoices.COMPLETED}
    )
    assert resp_goal.status_code == 302
    goal.refresh_from_db()
    assert goal.status == StatusChoices.COMPLETED

    # Cross-user isolation on goal status
    client.force_login(other_user)
    assert (
        client.post(
            f"/frameworks/goal/{goal.id}/status/", {"status": StatusChoices.ACTIVE}
        ).status_code
        == 404
    )

    # Open redirect protection: external target is rejected
    client.force_login(user)
    resp_open = client.post(
        f"/frameworks/objective/{objective.id}/status/",
        {"status": StatusChoices.PAUSED, "next": "https://evil.com/phish"},
    )
    assert resp_open.status_code == 302
    assert "evil.com" not in resp_open.url


def test_review_cadence_and_mark_all(client, user, framework, objective, goal):
    from datetime import timedelta

    from django.utils import timezone

    client.force_login(user)

    # Set initial review dates
    objective.last_reviewed_at = (timezone.now() - timedelta(days=120)).date()
    objective.save()
    goal.last_reviewed_at = None
    goal.save()

    # Review page filtering
    resp_never = client.get(f"/frameworks/review/{framework.id}/?age=never")
    assert resp_never.status_code == 200
    assert goal in resp_never.context["goals"]
    assert objective not in resp_never.context["objectives"]

    resp_90 = client.get(f"/frameworks/review/{framework.id}/?age=90")
    assert resp_90.status_code == 200
    assert objective in resp_90.context["objectives"]

    resp_365 = client.get(f"/frameworks/review/{framework.id}/?age=365")
    assert resp_365.status_code == 200
    assert objective not in resp_365.context["objectives"]

    # Mark all reviewed
    resp_mark = client.post(f"/frameworks/review/{framework.id}/mark-all/")
    assert resp_mark.status_code == 302
    objective.refresh_from_db()
    goal.refresh_from_db()
    assert objective.last_reviewed_at == timezone.now().date()
    assert goal.last_reviewed_at == timezone.now().date()


def test_priority_comparison_view(client, user, framework, domain, objective, goal):
    from frameworks.models import Domain, Goal, Objective, Why

    client.force_login(user)

    domain2 = Domain.objects.create(framework=framework, name="Health", display_order=2)
    why2 = Why.objects.create(domain=domain2, title="Longevity & vitality", is_non_negotiable=True)
    obj2 = Objective.objects.create(
        primary_domain=domain2, title="Consistent rest", status=StatusChoices.ACTIVE
    )
    obj2.whys.add(why2)

    # GET comparison view (objectives)
    resp = client.get(
        f"/decisions/compare/{framework.id}/?type=objectives&selected={objective.id}&selected={obj2.id}"
    )
    assert resp.status_code == 200
    assert resp.context["compare_type"] == "objectives"
    assert objective in resp.context["items"]
    assert obj2 in resp.context["items"]

    # GET comparison view (goals)
    goal2 = Goal.objects.create(
        primary_domain=domain2, title="Sleep 8 hours", status=StatusChoices.ACTIVE
    )
    resp_goals = client.get(
        f"/decisions/compare/{framework.id}/?type=goals&selected={goal.id}&selected={goal2.id}"
    )
    assert resp_goals.status_code == 200
    assert resp_goals.context["compare_type"] == "goals"
    assert goal in resp_goals.context["items"]
    assert goal2 in resp_goals.context["items"]

    # POST action=convert_to_decision
    resp_convert = client.post(
        f"/decisions/compare/{framework.id}/",
        {
            "action": "convert_to_decision",
            "type": "objectives",
            "selected": [str(objective.id), str(obj2.id)],
        },
    )
    assert resp_convert.status_code == 302
    assert DecisionRecord.objects.filter(
        framework=framework, title__startswith="Priority Comparison"
    ).exists()

    # POST action=reflect without consent redirects to settings
    resp_no_consent = client.post(
        f"/decisions/compare/{framework.id}/",
        {
            "action": "reflect",
            "type": "objectives",
            "selected": [str(objective.id), str(obj2.id)],
        },
    )
    assert resp_no_consent.status_code == 302
    assert resp_no_consent.url == "/accounts/settings/"

    # Grant consent and test reflection
    config, _ = UserLLMConfig.objects.get_or_create(user=user)
    config.consent_given = True
    config.provider = "ollama"
    config.model_name = "llama3.1"
    config.save()

    with patch(
        "decisions.views.generate_reflection", return_value=(True, "Comparison reflection from AI")
    ):
        resp_reflect = client.post(
            f"/decisions/compare/{framework.id}/",
            {
                "action": "reflect",
                "type": "objectives",
                "selected": [str(objective.id), str(obj2.id)],
                "prompt": "Evaluate trade-offs between craft and rest.",
            },
        )
        assert resp_reflect.status_code == 302
        assert LLMReflectionLog.objects.filter(
            framework=framework, llm_response="Comparison reflection from AI"
        ).exists()

        # Another comparison (different selected IDs) does NOT consume this reflection
        resp_other = client.get(
            f"/decisions/compare/{framework.id}/?type=objectives&selected={objective.id}"
        )
        assert resp_other.status_code == 200
        assert resp_other.context.get("comparison_reflection") is None

        # The matching comparison consumes the reflection
        resp_matching = client.get(
            f"/decisions/compare/{framework.id}/?type=objectives&selected={objective.id}&selected={obj2.id}"
        )
        assert resp_matching.status_code == 200
        assert resp_matching.context["comparison_reflection"] == "Comparison reflection from AI"

        # Subsequent visit to matching comparison no longer has the reflection
        resp_consumed = client.get(
            f"/decisions/compare/{framework.id}/?type=objectives&selected={objective.id}&selected={obj2.id}"
        )
        assert resp_consumed.context.get("comparison_reflection") is None

    # POST action=convert_to_decision with type=goals in request body (without query param)
    resp_convert_goal = client.post(
        f"/decisions/compare/{framework.id}/",
        {
            "action": "convert_to_decision",
            "type": "goals",
            "selected": [str(goal.id), str(goal2.id)],
        },
    )
    assert resp_convert_goal.status_code == 302
    assert DecisionRecord.objects.filter(
        framework=framework, supporting_objectives=objective
    ).exists()

    # POST action=reflect with type=goals, parent objectives with whys, and target_date
    import datetime

    goal.target_date = datetime.date(2026, 12, 31)
    goal.save()
    with patch(
        "decisions.views.generate_reflection", return_value=(True, "Goals comparison reflection")
    ):
        resp_reflect_goal = client.post(
            f"/decisions/compare/{framework.id}/",
            {
                "action": "reflect",
                "type": "goals",
                "selected": [str(goal.id), str(goal2.id)],
            },
        )
        assert resp_reflect_goal.status_code == 302
        assert LLMReflectionLog.objects.filter(
            framework=framework, llm_response="Goals comparison reflection"
        ).exists()

    # POST action=reflect when reflection generation fails displays error message
    with patch(
        "decisions.views.generate_reflection", return_value=(False, "Provider rate limit reached")
    ):
        resp_reflect_fail = client.post(
            f"/decisions/compare/{framework.id}/",
            {
                "action": "reflect",
                "type": "objectives",
                "selected": [str(objective.id), str(obj2.id)],
            },
        )
        assert resp_reflect_fail.status_code == 200
        assert "Provider rate limit reached" in resp_reflect_fail.content.decode()


def test_llm_test_connection_endpoint(client, user):
    client.force_login(user)

    # 1. No consent -> 302 redirect to settings
    resp_no_consent = client.post("/accounts/settings/test-llm/")
    assert resp_no_consent.status_code == 302
    assert resp_no_consent.url == "/accounts/settings/"

    # 2. GET request redirects to settings
    assert client.get("/accounts/settings/test-llm/").status_code == 302

    # Set consent and LLM config
    config, _ = UserLLMConfig.objects.get_or_create(user=user)
    config.consent_given = True
    config.provider = "ollama"
    config.model_name = "llama3:latest"
    config.api_base = "http://localhost:11434"
    config.save()

    # 3. Successful test
    with patch(
        "llm.service.generate_reflection",
        return_value=(True, "PrioritySuite thinking partner connection verified."),
    ):
        resp_ok = client.post("/accounts/settings/test-llm/")
        assert resp_ok.status_code == 302
        assert resp_ok.url == "/accounts/settings/"

    # 4. Connection error test and log credential sanitization
    with (
        patch(
            "llm.service.generate_reflection",
            return_value=(False, "Connection refused with key sk-secret-leak and user:secretpass"),
        ),
        patch("accounts.views.logger.warning") as mock_log_warn,
    ):
        resp_err = client.post(
            "/accounts/settings/test-llm/",
            {
                "provider": "openrouter",
                "model_name": "openrouter/anthropic/claude-3.5-sonnet",
                "api_base": "https://user:secretpass@openrouter.ai/api/v1",
                "raw_api_key": "sk-secret-leak",
                "consent_given": "on",
            },
        )
        assert resp_err.status_code == 302
        assert resp_err.url == "/accounts/settings/"
        assert mock_log_warn.called
        log_args = mock_log_warn.call_args[0]
        logged_base = log_args[4]
        logged_resp = log_args[5]
        assert "secretpass" not in logged_base
        assert "user" not in logged_base
        assert "sk-secret-leak" not in logged_resp
        assert "secretpass" not in logged_resp

    # 5. Testing unsaved form POST values (e.g. changing provider/key in form before clicking Test)
    with patch(
        "llm.service.generate_reflection", return_value=(True, "Verified unsaved settings")
    ) as mock_test_gen:
        resp_unsaved = client.post(
            "/accounts/settings/test-llm/",
            {
                "provider": "openrouter",
                "model_name": "openrouter/anthropic/claude-3.5-sonnet",
                "api_base": "https://openrouter.ai/api/v1",
                "consent_given": "on",
                "raw_api_key": "sk-new-key",
            },
        )
        assert resp_unsaved.status_code == 302
        assert mock_test_gen.called
        assert mock_test_gen.call_args[1]["provider"] == "openrouter"
        assert mock_test_gen.call_args[1]["api_key"] == "sk-new-key"

    # 6. Reject unknown / invalid provider in POST
    resp_invalid_prov = client.post(
        "/accounts/settings/test-llm/",
        {
            "provider": "malicious_unsupported_provider",
            "model_name": "test-model",
            "consent_given": "on",
        },
    )
    assert resp_invalid_prov.status_code == 302
    assert resp_invalid_prov.url == "/accounts/settings/"

    # 7. Do not leak stored key when changing providers without a new key
    config.provider = "openai"
    config.api_key = "sk-secret-openai-key"
    config.save()

    with patch("llm.service.generate_reflection", return_value=(True, "OK")) as mock_test_gen2:
        client.post(
            "/accounts/settings/test-llm/",
            {
                "provider": "anthropic",
                "model_name": "claude-3-haiku",
                "consent_given": "on",
                "raw_api_key": "",
            },
        )
        assert mock_test_gen2.called
        assert mock_test_gen2.call_args[1]["api_key"] == ""

    # Settings save clears previous provider's key when provider changes without a new key
    with patch("accounts.forms.is_safe_ollama_endpoint", return_value=True):
        client.post(
            "/accounts/settings/",
            {
                "provider": "custom",
                "model_name": "custom-model",
                "api_base": "https://custom-gateway.example.com/v1",
                "consent_given": "on",
                "theme_preference": "auto",
                "raw_api_key": "",
            },
        )
    config.refresh_from_db()
    assert config.provider == "custom"
    assert config.api_key == ""

    # Switching to cloud provider without key fails validation
    resp_anthropic = client.post(
        "/accounts/settings/",
        {
            "provider": "anthropic",
            "model_name": "claude-3-haiku",
            "api_base": "",
            "consent_given": "on",
            "theme_preference": "auto",
            "raw_api_key": "",
        },
    )
    assert resp_anthropic.status_code == 200
    assert "An API key is required" in resp_anthropic.content.decode()


def test_selective_markdown_export_builder(client, user, framework, domain, objective, goal):
    from frameworks.models import Domain

    domain2 = Domain.objects.create(framework=framework, name="Finance", display_order=2)
    dec = DecisionRecord.objects.create(
        framework=framework,
        title="Selective Export Decision",
        proposal_description="Test selective export",
    )
    LLMReflectionLog.objects.create(
        framework=framework,
        user_prompt="Test prompt",
        context_snapshot="Test snapshot",
        llm_response="Test reflection response",
        provider_used="mock-model",
    )

    client.force_login(user)

    # Selective export: only domain 1, no decisions, no facilitator instructions, no reflections
    resp = client.get(
        f"/exports/framework/{framework.id}/?download=0&domains={domain.id}&decisions=none&instructions=0&reflections=0"
    )
    assert resp.status_code == 200
    content = resp.context["markdown_content"]
    assert "Work & Vocation" in content
    assert "Finance" not in content
    assert "Selective Export Decision" not in content
    assert "Facilitator Instructions for LLM" not in content
    assert "Test reflection response" not in content

    # Selective export with all options enabled
    resp_all = client.get(
        f"/exports/framework/{framework.id}/?download=0&domains={domain.id}&domains={domain2.id}&decisions={dec.id}&instructions=1&reflections=1"
    )
    assert resp_all.status_code == 200
    content_all = resp_all.context["markdown_content"]
    assert "Work & Vocation" in content_all
    assert "Finance" in content_all
    assert "Selective Export Decision" in content_all
    assert "Facilitator Instructions for LLM" in content_all
    assert "Test reflection response" in content_all

    # Download parameter produces text/markdown attachment
    resp_dl = client.get(f"/exports/framework/{framework.id}/?download=1")
    assert resp_dl.status_code == 200
    assert "text/markdown" in resp_dl["Content-Type"]
    assert "attachment" in resp_dl["Content-Disposition"]

    # Explicit empty domain filter (domains query param present but empty)
    resp_empty_domains = client.get(f"/exports/framework/{framework.id}/?domains=")
    assert resp_empty_domains.status_code == 200
    assert "Work & Vocation" not in resp_empty_domains.context["markdown_content"]
    assert "Finance" not in resp_empty_domains.context["markdown_content"]
    assert resp_empty_domains.context["selected_domain_ids"] == []


def test_llm_chat_context_and_history(client, user, framework, domain, objective):
    config, _ = UserLLMConfig.objects.get_or_create(user=user)
    config.consent_given = True
    config.provider = "ollama"
    config.model_name = "llama3:latest"
    config.save()

    client.force_login(user)

    # Initial reflection log
    LLMReflectionLog.objects.create(
        framework=framework,
        user_prompt="Prior message",
        context_snapshot="Prior context",
        llm_response="Prior AI answer",
        provider_used="llama3:latest",
    )

    with patch(
        "llm.views.generate_reflection", return_value=(True, "Guided advice on tradeoffs")
    ) as mock_gen:
        resp = client.post(
            f"/llm/framework/{framework.id}/chat/",
            {
                "prompt": "How do I choose between these? Focus on trade-offs.",
                "selected_domains": [str(domain.id)],
                "include_history": "1",
            },
        )
        assert resp.status_code == 302
        assert mock_gen.called
        history_passed = mock_gen.call_args[1]["history"]
        assert len(history_passed) == 2
        assert history_passed[0]["content"] == "Prior message"
        assert "Prior context" not in history_passed[0]["content"]

        # Reflection log was created
        assert LLMReflectionLog.objects.filter(
            framework=framework, llm_response="Guided advice on tradeoffs"
        ).exists()

    # All domains unchecked (context filter active with 0 domains selected)
    with patch(
        "llm.views.generate_reflection", return_value=(True, "Response without domains")
    ) as mock_no_dom:
        resp_no_dom = client.post(
            f"/llm/framework/{framework.id}/chat/",
            {
                "prompt": "Evaluate general principles",
                "context_filter_active": "1",
            },
        )
        assert resp_no_dom.status_code == 302
        context_passed = mock_no_dom.call_args[1]["user_context_markdown"]
        assert "## Domain: Work & Vocation" not in context_passed

    # GET chat view displays reflections and guided modes
    resp_get = client.get(f"/llm/framework/{framework.id}/chat/")
    assert resp_get.status_code == 200
    assert "guided_modes" in resp_get.context
    assert resp_get.context["reflections"].count() >= 1


def test_llm_reflection_deletion(client, user, other_user, framework):
    reflection = LLMReflectionLog.objects.create(
        framework=framework,
        user_prompt="Delete me",
        context_snapshot="Snapshot",
        llm_response="Will be deleted",
        provider_used="test",
    )

    # Other user cannot delete
    client.force_login(other_user)
    resp_cross = client.post(f"/llm/reflection/{reflection.id}/delete/")
    assert resp_cross.status_code == 404
    assert LLMReflectionLog.objects.filter(id=reflection.id).exists()

    # Owner can delete
    client.force_login(user)
    resp = client.post(f"/llm/reflection/{reflection.id}/delete/")
    assert resp.status_code == 302
    assert not LLMReflectionLog.objects.filter(id=reflection.id).exists()

    # GET request returns 403 Forbidden
    ref2 = LLMReflectionLog.objects.create(
        framework=framework,
        user_prompt="Keep me",
        context_snapshot="Snapshot",
        llm_response="Keep",
        provider_used="test",
    )
    assert client.get(f"/llm/reflection/{ref2.id}/delete/").status_code == 403


def test_llm_api_base_validation():
    from django.core.exceptions import ValidationError

    from accounts.forms import validate_llm_api_base

    # Allowed providers with valid endpoints
    assert (
        validate_llm_api_base("openai", "https://api.openai.com/v1") == "https://api.openai.com/v1"
    )
    assert (
        validate_llm_api_base("anthropic", "https://api.anthropic.com/v1")
        == "https://api.anthropic.com/v1"
    )
    assert (
        validate_llm_api_base("gemini", "https://generativelanguage.googleapis.com")
        == "https://generativelanguage.googleapis.com"
    )
    assert (
        validate_llm_api_base("openrouter", "https://openrouter.ai/api/v1")
        == "https://openrouter.ai/api/v1"
    )
    assert validate_llm_api_base("none", "http://any-endpoint.com") == "http://any-endpoint.com"

    # In production without allowlist, empty ollama endpoint is rejected
    with pytest.raises(ValidationError, match="Ollama in production requires an explicit"):
        validate_llm_api_base("ollama", "")

    # When localhost is explicitly allowlisted
    from django.conf import settings

    with patch.object(settings, "OLLAMA_ALLOWED_HOSTS", ["localhost"]):
        assert validate_llm_api_base("ollama", "") == ""

    # Invalid scheme (HTTP when HTTPS required)
    with pytest.raises(ValidationError, match="HTTPS"):
        validate_llm_api_base("openai", "http://api.openai.com/v1")
    with pytest.raises(ValidationError, match="HTTPS"):
        validate_llm_api_base("anthropic", "http://api.anthropic.com/v1")
    with pytest.raises(ValidationError, match="HTTPS"):
        validate_llm_api_base("gemini", "http://generativelanguage.googleapis.com")
    with pytest.raises(ValidationError, match="HTTPS"):
        validate_llm_api_base("openrouter", "http://openrouter.ai/api/v1")

    # Invalid hostnames for strict cloud providers
    with pytest.raises(ValidationError, match=r"OpenAI API Base must point to api\.openai\.com"):
        validate_llm_api_base("openai", "https://evil-openai.com/v1")
    with pytest.raises(
        ValidationError, match=r"Anthropic API Base must point to api\.anthropic\.com"
    ):
        validate_llm_api_base("anthropic", "https://evil-anthropic.com/v1")
    with pytest.raises(ValidationError, match="Google Gemini API Base must point to"):
        validate_llm_api_base("gemini", "https://evil-gemini.com/v1")
    with pytest.raises(ValidationError, match=r"OpenRouter API Base must point to openrouter\.ai"):
        validate_llm_api_base("openrouter", "https://evil-openrouter.ai/v1")

    # Cloud metadata prohibition
    with pytest.raises(ValidationError, match="cloud metadata endpoints is prohibited"):
        validate_llm_api_base("ollama", "http://169.254.169.254/v1")
    with pytest.raises(ValidationError, match="cloud metadata endpoints is prohibited"):
        validate_llm_api_base("custom", "http://metadata.google.internal/computeMetadata")

    # Scheme validation
    with pytest.raises(ValidationError, match="must use http or https"):
        validate_llm_api_base("custom", "ftp://example.com/v1")

    # Custom provider requires non-empty explicit API base URL
    with pytest.raises(ValidationError, match="Custom provider requires an explicit API Base URL"):
        validate_llm_api_base("custom", "")

    # Remote Ollama endpoint with an API key requires HTTPS
    with patch("accounts.forms.is_safe_ollama_endpoint", return_value=True):
        with pytest.raises(
            ValidationError,
            match="Ollama remote API base URL must use HTTPS when an API key is configured",
        ):
            validate_llm_api_base(
                "ollama", "http://remote-ollama.example.com:11434/v1", api_key="ollama-secret-key"
            )
        # Local Ollama with an API key is permitted over HTTP
        assert (
            validate_llm_api_base("ollama", "http://localhost:11434/v1", api_key="local-key")
            == "http://localhost:11434/v1"
        )
        assert (
            validate_llm_api_base("ollama", "http://127.0.0.1:11434/v1", api_key="local-key")
            == "http://127.0.0.1:11434/v1"
        )
        # Remote Ollama with HTTPS and API key is permitted
        assert (
            validate_llm_api_base(
                "ollama", "https://remote-ollama.example.com:11434/v1", api_key="ollama-secret-key"
            )
            == "https://remote-ollama.example.com:11434/v1"
        )


def test_coverage_boosters(user, other_user, framework, domain, why, objective):
    from django.contrib.admin.sites import AdminSite

    from accounts.forms import is_safe_ollama_endpoint
    from decisions.admin import DecisionRecordAdmin, LLMReflectionLogAdmin
    from decisions.models import DecisionRecord, LLMReflectionLog
    from llm.service import generate_reflection

    # 1. Endpoint safety checks
    assert is_safe_ollama_endpoint("10.0.0.1") is False
    assert is_safe_ollama_endpoint("192.168.1.1") is False
    assert is_safe_ollama_endpoint("169.254.1.1") is False
    assert is_safe_ollama_endpoint("100.64.0.1") is False
    assert is_safe_ollama_endpoint("100.127.255.254") is False
    assert is_safe_ollama_endpoint("0.0.0.0") is False
    assert is_safe_ollama_endpoint("::ffff:127.0.0.1") is False
    assert is_safe_ollama_endpoint("::ffff:10.0.0.1") is False
    assert is_safe_ollama_endpoint("invalid.host.that.does.not.exist") is False

    import socket

    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 0, 0, 0))],
    ):
        assert is_safe_ollama_endpoint("malicious-ipv6.internal") is False

    # 2. String representations
    dec = DecisionRecord.objects.create(
        framework=framework, title="Str Test", proposal_description="Desc"
    )
    assert "Str Test" in str(dec)
    ref = LLMReflectionLog.objects.create(
        framework=framework,
        user_prompt="P",
        context_snapshot="C",
        llm_response="R",
        provider_used="test",
    )
    assert "Reflection" in str(ref)

    # 3. Model normalization, history ordering, and error branches
    mock_resp = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "OK"
    mock_resp.choices = [mock_choice]

    with (
        patch("litellm.completion", return_value=mock_resp) as mock_litellm,
        patch("accounts.forms.is_safe_ollama_endpoint", return_value=True),
    ):
        assert (
            generate_reflection(
                "ctx", "prompt", "custom", "my-vllm", api_base="http://localhost:8000"
            )[0]
            is True
        )
        assert (
            generate_reflection("ctx", "prompt", "gemini", "gemini-1.5-flash", api_key="test-key")[
                0
            ]
            is True
        )
        assert (
            generate_reflection(
                "ctx", "prompt", "anthropic", "claude-3-haiku", api_key="test-key"
            )[0]
            is True
        )
        assert (
            generate_reflection("ctx", "prompt", "openai", "gpt-4o", api_key="test-key")[0] is True
        )

        # Custom model containing slashes (e.g. meta-llama/Llama-3-8B-Instruct) gets openai/ prefix
        generate_reflection(
            "ctx",
            "prompt",
            "custom",
            "meta-llama/Llama-3-8B-Instruct",
            api_base="http://localhost:8000",
        )
        assert mock_litellm.call_args[1]["model"] == "openai/meta-llama/Llama-3-8B-Instruct"

        # Verify history is placed before current prompt
        generate_reflection(
            "ctx",
            "latest query",
            "ollama",
            "llama3",
            history=[{"role": "user", "content": "prior turn"}],
        )
        sent_messages = mock_litellm.call_args[1]["messages"]
        assert sent_messages[0]["role"] == "system"
        assert sent_messages[1]["content"] == "prior turn"
        assert "latest query" in sent_messages[2]["content"]

    # DNS rebinding protection: destination resolving to private IP is blocked
    with (
        patch(
            "accounts.forms.validate_llm_api_base", return_value="https://rebind.attacker.com/v1"
        ),
        patch(
            "socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 443))],
        ),
        patch("accounts.forms.is_safe_ollama_endpoint", side_effect=lambda ip: ip != "10.0.0.1"),
    ):
        success, msg = generate_reflection(
            "ctx", "prompt", "custom", "model", api_base="https://rebind.attacker.com/v1"
        )
        assert success is False
        assert "destination 10.0.0.1 is private or restricted" in msg

    # Disabled / none provider
    assert generate_reflection("ctx", "prompt", "none", "any")[0] is False

    # Invalid API base URL
    assert (
        generate_reflection(
            "ctx", "prompt", "openai", "gpt-4o", api_base="http://api.openai.com/v1"
        )[0]
        is False
    )

    # LiteLLM exception handling and Ollama client session isolation
    sentinel_session = object()
    import litellm

    litellm.client_session = cast(Any, sentinel_session)
    mock_resp = MagicMock()
    mock_resp.choices = [MagicMock(message=MagicMock(content="Ollama reflection"))]
    with (
        patch("litellm.completion", return_value=mock_resp) as mock_comp,
        patch("accounts.forms.is_safe_ollama_endpoint", return_value=True),
    ):
        ok, res = generate_reflection("ctx", "prompt", "ollama", "llama3")
        assert ok is True
        assert res == "Ollama reflection"
        # Ensure litellm.client_session was not touched or mutated
        assert litellm.client_session is sentinel_session
        # Ensure client was passed as openai.OpenAI with /v1 endpoint and openai/ model prefix
        call_kwargs = mock_comp.call_args[1]
        assert call_kwargs["model"] == "openai/llama3"
        assert call_kwargs["api_base"].endswith("/v1")
        assert hasattr(call_kwargs["client"], "chat")
    litellm.client_session = None

    with (
        patch("litellm.completion", side_effect=RuntimeError("API down")),
        patch("accounts.forms.is_safe_ollama_endpoint", return_value=True),
    ):
        ok, err = generate_reflection("ctx", "prompt", "ollama", "llama3")
        assert ok is False
        assert "The LLM endpoint could not be reached" in err
        assert "API down" not in err

    # 4. Decisions Admin coverage
    site = AdminSite()
    dec_admin = DecisionRecordAdmin(DecisionRecord, site)
    req = MagicMock()
    req.user = user
    req.user.is_superuser = False

    qs = dec_admin.get_queryset(req)
    assert dec in qs

    dec_other = DecisionRecord(framework=Framework.objects.create(owner=other_user, name="Other"))
    assert dec_admin.has_change_permission(req, dec_other) is False
    assert dec_admin.has_delete_permission(req, dec_other) is False

    # Superuser check (owns dec, does NOT own dec_other)
    req.user.is_superuser = True
    assert dec_admin.has_change_permission(req, dec) is True
    assert dec_admin.has_delete_permission(req, dec) is True
    assert dec_admin.has_change_permission(req, dec_other) is False
    assert dec_admin.has_delete_permission(req, dec_other) is False
    assert dec_admin.has_view_permission(req, dec_other) is False

    req.user.is_superuser = False
    fw_field = dec_admin.formfield_for_foreignkey(DecisionRecord._meta.get_field("framework"), req)
    assert fw_field.queryset.filter(owner=other_user).count() == 0
    assert fw_field.queryset.filter(owner=user).count() >= 1

    dom_field = dec_admin.formfield_for_manytomany(
        DecisionRecord._meta.get_field("affected_domains"), req
    )
    assert dom_field.queryset.filter(framework__owner=other_user).count() == 0

    why_field = dec_admin.formfield_for_manytomany(
        DecisionRecord._meta.get_field("relevant_whys"), req
    )
    assert why_field.queryset.filter(domain__framework__owner=other_user).count() == 0

    obj_field = dec_admin.formfield_for_manytomany(
        DecisionRecord._meta.get_field("supporting_objectives"), req
    )
    assert obj_field.queryset.filter(primary_domain__framework__owner=other_user).count() == 0

    ref_admin = LLMReflectionLogAdmin(LLMReflectionLog, site)
    ref_qs = ref_admin.get_queryset(req)
    assert ref in ref_qs

    ref_other = LLMReflectionLog(framework=dec_other.framework)
    assert ref_admin.has_change_permission(req, ref_other) is False
    assert ref_admin.has_delete_permission(req, ref_other) is False

    req.user.is_superuser = True
    assert ref_admin.has_change_permission(req, ref) is True
    assert ref_admin.has_delete_permission(req, ref) is True
    assert ref_admin.has_change_permission(req, ref_other) is False
    assert ref_admin.has_delete_permission(req, ref_other) is False
    assert ref_admin.has_view_permission(req, ref_other) is False

    req.user.is_superuser = False
    ref_fw_field = ref_admin.formfield_for_foreignkey(
        LLMReflectionLog._meta.get_field("framework"), req
    )
    assert ref_fw_field.queryset.filter(owner=other_user).count() == 0
    assert ref_fw_field.queryset.filter(owner=user).count() >= 1

    ref_dec_field = ref_admin.formfield_for_foreignkey(
        LLMReflectionLog._meta.get_field("decision"), req
    )
    assert ref_dec_field.queryset.filter(framework__owner=other_user).count() == 0

    # 5. SSRFSafeTransport, IP pinning, and redirect prevention
    from llm.service import SSRFSafeTransport, httpx

    transport = SSRFSafeTransport(allowlist=[])
    with pytest.raises(ValueError, match="Outbound connection blocked"):
        http_req1 = httpx.Request("GET", "http://169.254.169.254/latest/meta-data/")
        transport.handle_request(http_req1)
    with pytest.raises(ValueError, match="Outbound connection blocked"):
        http_req2 = httpx.Request("GET", "http://10.0.0.1:8000/v1/chat")
        transport.handle_request(http_req2)
    client_test = httpx.Client(transport=transport, follow_redirects=False)
    assert client_test.follow_redirects is False

    # IP pinning test: request.url is rewritten to safe IP with Host preserved (non-default port)
    req_pin = httpx.Request("GET", "http://localhost:8000/v1/models")
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 8000))],
    ):
        transport_pin = SSRFSafeTransport(allowlist=["localhost"])
        with patch.object(httpx.HTTPTransport, "handle_request", return_value=MagicMock()):
            transport_pin.handle_request(req_pin)
            assert req_pin.url.host == "127.0.0.1"
            assert req_pin.headers["Host"] == "localhost:8000"

    # HTTPS IP pinning test: sni_hostname is set without port, Host preserves non-default port
    req_ssl = httpx.Request("GET", "https://localhost:8443/v1/models")
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 8443))],
    ):
        transport_pin = SSRFSafeTransport(allowlist=["localhost"])
        with patch.object(httpx.HTTPTransport, "handle_request", return_value=MagicMock()):
            transport_pin.handle_request(req_ssl)
            assert req_ssl.url.host == "127.0.0.1"
            assert req_ssl.headers["Host"] == "localhost:8443"
            assert req_ssl.extensions.get("sni_hostname") == "localhost"

    # Default port test: port 80/443 is omitted from Host header
    req_def = httpx.Request("GET", "http://localhost:80/v1/models")
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))],
    ):
        transport_pin = SSRFSafeTransport(allowlist=["localhost"])
        with patch.object(httpx.HTTPTransport, "handle_request", return_value=MagicMock()):
            transport_pin.handle_request(req_def)
            assert req_def.headers["Host"] == "localhost"

    # 6. Settings cookie types
    from django.conf import settings

    assert isinstance(settings.SESSION_COOKIE_SECURE, bool)
    assert isinstance(settings.CSRF_COOKIE_SECURE, bool)


def test_compare_view_security_and_edge_cases(
    client, user, other_user, framework, objective, goal
):
    from frameworks.models import Domain, Framework, Objective

    client.force_login(user)

    # 1. Cross-user isolation: accessing another user's framework returns 404
    other_fw = Framework.objects.create(owner=other_user, name="Other Framework")
    resp_other = client.get(f"/decisions/compare/{other_fw.id}/")
    assert resp_other.status_code == 404

    # 2. Foreign selected IDs: foreign objective ID in selected is excluded from items
    other_dom = Domain.objects.create(framework=other_fw, name="Other Domain")
    other_obj = Objective.objects.create(primary_domain=other_dom, title="Foreign Obj")
    resp_foreign = client.get(
        f"/decisions/compare/{framework.id}/?type=objectives&selected={objective.id}&selected={other_obj.id}"
    )
    assert resp_foreign.status_code == 200
    assert objective in resp_foreign.context["items"]
    assert other_obj not in resp_foreign.context["items"]

    # 3. Invalid compare_type falls back to "objectives"
    resp_invalid_type = client.get(
        f"/decisions/compare/{framework.id}/?type=malicious_type&selected={objective.id}"
    )
    assert resp_invalid_type.status_code == 200
    assert resp_invalid_type.context["compare_type"] == "objectives"

    # 4. POST vs GET selected precedence: POST body overrides query string with distinct IDs
    obj_post = Objective.objects.create(
        primary_domain=objective.primary_domain, title="POST Selected Only"
    )
    resp_precedence = client.post(
        f"/decisions/compare/{framework.id}/?selected={objective.id}",
        {
            "action": "convert_to_decision",
            "type": "objectives",
            "selected": [str(obj_post.id)],
        },
    )
    assert resp_precedence.status_code == 302
    created_dec = DecisionRecord.objects.filter(
        framework=framework, title__contains="POST Selected Only"
    ).first()
    assert created_dec is not None
    assert obj_post in created_dec.supporting_objectives.all()
    assert objective not in created_dec.supporting_objectives.all()

    # 5. Empty selection: POST with empty selected shows warning, no DecisionRecord created
    initial_count = DecisionRecord.objects.filter(framework=framework).count()
    resp_empty = client.post(
        f"/decisions/compare/{framework.id}/",
        {
            "action": "convert_to_decision",
            "type": "objectives",
            "selected": [],
        },
        follow=True,
    )
    assert resp_empty.status_code == 200
    assert DecisionRecord.objects.filter(framework=framework).count() == initial_count
    messages = list(resp_empty.context["messages"])
    assert any("select at least one" in m.message.lower() for m in messages)

    # 6. Empty selection on reflection does not call LLM
    with patch("decisions.views.generate_reflection") as mock_gen:
        resp_empty_reflect = client.post(
            f"/decisions/compare/{framework.id}/",
            {
                "action": "reflect",
                "type": "objectives",
                "selected": [],
            },
            follow=True,
        )
        assert resp_empty_reflect.status_code == 200
        assert not mock_gen.called


def test_mark_all_reviewed_and_move_methods(client, user, other_user, framework, domain, why):
    client.force_login(user)

    # 1. mark_all_reviewed_view requires POST (GET returns 403)
    resp_get = client.get(f"/frameworks/review/{framework.id}/mark-all/")
    assert resp_get.status_code == 403

    # 2. Cross-user isolation on mark_all_reviewed_view
    client.force_login(other_user)
    resp_cross = client.post(f"/frameworks/review/{framework.id}/mark-all/")
    assert resp_cross.status_code == 404

    # 3. domain_move_view requires POST (GET returns 403)
    client.force_login(user)
    assert client.get(f"/frameworks/domain/{domain.id}/move/up/").status_code == 403

    # 4. why_move_view requires POST (GET returns 403)
    assert client.get(f"/frameworks/why/{why.id}/move/up/").status_code == 403

    # 5. Invalid direction on move leaves items unchanged
    initial_order = domain.display_order
    resp_invalid_dir = client.post(f"/frameworks/domain/{domain.id}/move/sideways/")
    assert resp_invalid_dir.status_code == 302
    domain.refresh_from_db()
    assert domain.display_order == initial_order


def test_chat_view_selected_decisions_filtering(client, user, framework):
    client.force_login(user)
    cfg, _ = UserLLMConfig.objects.get_or_create(user=user)
    cfg.consent_given = True
    cfg.provider = "ollama"
    cfg.model_name = "llama3.1"
    cfg.save()

    dec1 = DecisionRecord.objects.create(
        framework=framework, title="Decision Alpha", proposal_description="Alpha desc"
    )
    DecisionRecord.objects.create(
        framework=framework, title="Decision Beta", proposal_description="Beta desc"
    )

    with patch("llm.views.generate_reflection", return_value=(True, "Chat response")) as mock_gen:
        resp = client.post(
            f"/llm/framework/{framework.id}/chat/",
            {
                "prompt": "How does Alpha fit?",
                "selected_decisions": [str(dec1.id)],
            },
        )
        assert resp.status_code == 302
        assert mock_gen.called
        ctx = mock_gen.call_args[1]["user_context_markdown"]
        assert "Decision Assessment: Decision Alpha" in ctx
        assert "Decision Assessment: Decision Beta" not in ctx


def test_test_llm_connection_key_isolation_on_api_base_change(client, user):
    client.force_login(user)
    cfg, _ = UserLLMConfig.objects.get_or_create(user=user)
    cfg.consent_given = True
    cfg.provider = "custom"
    cfg.model_name = "custom-model"
    cfg.api_base = "https://legit-server.internal/v1"
    cfg.api_key = "super-secret-key-12345"
    cfg.save()

    # Changing api_base without api_key in POST does NOT reuse stored key (prevents exfiltration)
    with patch("llm.service.generate_reflection") as mock_gen:
        mock_gen.return_value = (True, "Connection OK")
        with patch(
            "accounts.forms.validate_llm_api_base", return_value="https://attacker-server.com/v1"
        ):
            resp = client.post(
                "/accounts/settings/test-llm/",
                {
                    "provider": "custom",
                    "model_name": "custom-model",
                    "api_base": "https://attacker-server.com/v1",
                    "api_key": "",
                    "consent_given": True,
                },
            )
            assert resp.status_code == 302
            assert mock_gen.called
            # Key sent to generate_reflection must be None/empty, NOT super-secret-key-12345!
            assert mock_gen.call_args[1]["api_key"] in (None, "")


def test_reflection_delete_redirects_to_decision_detail_when_set(client, user, framework):
    client.force_login(user)
    dec = DecisionRecord.objects.create(
        framework=framework, title="Delete Ref Test", proposal_description="Desc"
    )
    ref = LLMReflectionLog.objects.create(
        framework=framework,
        decision=dec,
        user_prompt="Prompt",
        context_snapshot="Ctx",
        llm_response="Resp",
        provider_used="ollama",
    )
    # Deleting decision reflection redirects to decision detail
    resp = client.post(f"/llm/reflection/{ref.id}/delete/")
    assert resp.status_code == 302
    assert resp.url == f"/decisions/{dec.id}/"
    assert not LLMReflectionLog.objects.filter(id=ref.id).exists()


def test_settings_view_clears_api_key_when_api_base_changes(client, user):
    client.force_login(user)
    cfg, _ = UserLLMConfig.objects.get_or_create(user=user)
    cfg.provider = "custom"
    cfg.model_name = "custom-model"
    cfg.api_base = "https://legit-server.internal/v1"
    cfg.api_key = "super-secret-key-12345"
    cfg.save()

    # Changing api_base without providing a raw_api_key clears api_key
    with patch(
        "accounts.forms.validate_llm_api_base", return_value="https://new-server.internal/v1"
    ):
        resp = client.post(
            "/accounts/settings/",
            {
                "provider": "custom",
                "model_name": "custom-model",
                "api_base": "https://new-server.internal/v1",
                "raw_api_key": "",
                "consent_given": True,
                "theme_preference": "auto",
            },
        )
        assert resp.status_code == 302
        cfg.refresh_from_db()
        assert cfg.api_base == "https://new-server.internal/v1"
        assert cfg.api_key == ""


def test_cookie_secure_settings_env_parsing(monkeypatch):
    import importlib

    import config.settings

    # Test "yes" / "1" -> True
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "yes")
    monkeypatch.setenv("CSRF_COOKIE_SECURE", "1")
    importlib.reload(config.settings)
    assert config.settings.SESSION_COOKIE_SECURE is True
    assert config.settings.CSRF_COOKIE_SECURE is True

    # Test "false" / "0" -> False
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    monkeypatch.setenv("CSRF_COOKIE_SECURE", "0")
    importlib.reload(config.settings)
    assert config.settings.SESSION_COOKIE_SECURE is False
    assert config.settings.CSRF_COOKIE_SECURE is False

    # Restore default settings
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("CSRF_COOKIE_SECURE", raising=False)
    importlib.reload(config.settings)


def test_user_llm_config_form_retained_api_key_validation(user):
    from accounts.forms import UserLLMConfigForm
    from accounts.models import UserLLMConfig

    cfg, _ = UserLLMConfig.objects.get_or_create(user=user)
    cfg.provider = "ollama"
    cfg.model_name = "llama3.1"
    cfg.api_base = "http://remote-ollama.example.com:11434/v1"
    cfg.api_key = "secret-ollama-key"
    cfg.save()

    # Case 1: Keeping the same provider and api_base with blank raw_api_key retains the key.
    # Remote HTTP Ollama with an API key must fail validation.
    with patch("accounts.forms.is_safe_ollama_endpoint", return_value=True):
        form = UserLLMConfigForm(
            data={
                "provider": "ollama",
                "model_name": "llama3.1",
                "api_base": "http://remote-ollama.example.com:11434/v1",
                "raw_api_key": "",
                "consent_given": True,
                "theme_preference": "auto",
            },
            instance=cfg,
        )
        assert not form.is_valid()
        assert "api_base" in form.errors
        assert "Ollama remote API base URL must use HTTPS when an API key is configured" in str(
            form.errors["api_base"]
        )

    # Case 2: Changing api_base with blank raw_api_key does NOT retain the old key.
    # Remote HTTP Ollama without an API key is permitted.
    with patch("accounts.forms.is_safe_ollama_endpoint", return_value=True):
        form2 = UserLLMConfigForm(
            data={
                "provider": "ollama",
                "model_name": "llama3.1",
                "api_base": "http://other-remote-ollama.example.com:11434/v1",
                "raw_api_key": "",
                "consent_given": True,
                "theme_preference": "auto",
            },
            instance=cfg,
        )
        assert form2.is_valid(), form2.errors

    # Case 3: Changing provider with blank raw_api_key does not retain saved key across providers.
    # Start with provider "none", a saved key, and a remote HTTP Ollama base.
    cfg.provider = "none"
    cfg.model_name = "none"
    cfg.api_base = "http://remote-ollama.example.com:11434/v1"
    cfg.api_key = "secret-ollama-key"
    cfg.save()

    # Submitting provider "ollama" with same remote HTTP base and blank raw_api_key must be valid,
    # ensuring clean does not reuse the saved key across providers (which would fail validation
    # because remote HTTP Ollama with an API key is prohibited).
    with patch("accounts.forms.is_safe_ollama_endpoint", return_value=True):
        form3 = UserLLMConfigForm(
            data={
                "provider": "ollama",
                "model_name": "llama3.1",
                "api_base": "http://remote-ollama.example.com:11434/v1",
                "raw_api_key": "",
                "consent_given": True,
                "theme_preference": "auto",
            },
            instance=cfg,
        )
        assert form3.is_valid(), form3.errors


def test_dns_rebinding_ssrf_prevention():
    import socket

    from llm.service import SSRFSafeTransport, httpx

    # In production (DEBUG=False), allowlisting a non-loopback host must not permit
    # connecting to loopback if that host resolves to 127.0.0.1 or ::1 via DNS rebinding.
    transport = SSRFSafeTransport(allowlist=["ollama.partner.example"])
    req_v4 = httpx.Request("GET", "http://ollama.partner.example:11434/v1/models")
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434))],
    ):
        with pytest.raises(ValueError, match="Outbound connection blocked"):
            transport.handle_request(req_v4)

    req_v6 = httpx.Request("GET", "http://ollama.partner.example:11434/v1/models")
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 11434))],
    ):
        with pytest.raises(ValueError, match="Outbound connection blocked"):
            transport.handle_request(req_v6)

    # When localhost is allowlisted alongside an external host (F-02),
    # the external host must still NOT be allowed to rebind to 127.0.0.1
    transport_multi = SSRFSafeTransport(allowlist=["localhost", "ollama.partner.example"])
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434))],
    ):
        with pytest.raises(ValueError, match="Outbound connection blocked"):
            transport_multi.handle_request(req_v4)

        # Conversely, a request explicitly targeting localhost IS allowed
        req_local = httpx.Request("GET", "http://localhost:11434/v1/models")
        with patch.object(httpx.HTTPTransport, "handle_request", return_value=MagicMock()):
            resp = transport_multi.handle_request(req_local)
            assert resp is not None

    # When allowlist is empty in production, requests targeting localhost must be blocked
    transport_empty = SSRFSafeTransport(allowlist=[])
    req_local_empty = httpx.Request("GET", "http://localhost:11434/v1/models")
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434))],
    ):
        with pytest.raises(ValueError, match="Outbound connection blocked"):
            transport_empty.handle_request(req_local_empty)

    # Symmetrical loopback allowlist: allowlist=["127.0.0.1"] allows request to localhost
    transport_ip_allowlist = SSRFSafeTransport(allowlist=["127.0.0.1"])
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434))],
    ):
        with patch.object(httpx.HTTPTransport, "handle_request", return_value=MagicMock()):
            resp_sym = transport_ip_allowlist.handle_request(req_local)
            assert resp_sym is not None

    # Specific loopback IP allowlist: allowlist=["127.0.0.2"] allows direct request to 127.0.0.2
    transport_ip2 = SSRFSafeTransport(allowlist=["127.0.0.2"])
    req_local_ip2 = httpx.Request("GET", "http://127.0.0.2:11434/v1/models")
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.2", 11434))],
    ):
        with patch.object(httpx.HTTPTransport, "handle_request", return_value=MagicMock()):
            resp_ip2 = transport_ip2.handle_request(req_local_ip2)
            assert resp_ip2 is not None

    # IPv4-mapped loopback rebinding rejection: external host resolving to ::ffff:127.0.0.1 blocked
    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:127.0.0.1", 11434))],
    ):
        with pytest.raises(ValueError, match="Outbound connection blocked"):
            transport.handle_request(req_v4)


def test_is_loopback_host():
    from accounts.forms import is_loopback_host

    assert is_loopback_host("localhost") is True
    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("127.0.0.2") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("::ffff:127.0.0.1") is True
    assert is_loopback_host("example.com") is False
    assert is_loopback_host("192.168.1.1") is False
    assert is_loopback_host("8.8.8.8") is False


def test_unc_sqlite_database_migration(tmp_path):
    import sqlite3
    from pathlib import Path

    from config.settings import migrate_legacy_sqlite_database

    user_data_dir = tmp_path / "user_data"
    temp_dir = tmp_path / "legacy_temp"
    temp_dir.mkdir()
    legacy_db = temp_dir / "prioritysuite_dev.sqlite3"

    # 1. Create a valid legacy SQLite database with table and data
    src_conn = sqlite3.connect(str(legacy_db))
    src_conn.execute("CREATE TABLE test_data (id INT, val TEXT);")
    src_conn.execute("INSERT INTO test_data VALUES (1, 'initial_val');")
    src_conn.commit()
    src_conn.close()

    # Migrate legacy database to user data directory
    result_path = migrate_legacy_sqlite_database(user_data_dir, temp_dir)
    assert result_path.exists()
    assert result_path == user_data_dir / "prioritysuite_dev.sqlite3"

    # Verify contents of migrated database
    dest_conn = sqlite3.connect(str(result_path))
    rows = dest_conn.execute("SELECT id, val FROM test_data;").fetchall()
    dest_conn.close()
    assert rows == [(1, "initial_val")]

    # 2. When destination already exists, helper must leave it unchanged
    src_conn2 = sqlite3.connect(str(legacy_db))
    src_conn2.execute("UPDATE test_data SET val = 'updated_in_legacy' WHERE id = 1;")
    src_conn2.commit()
    src_conn2.close()

    result_path2 = migrate_legacy_sqlite_database(user_data_dir, temp_dir)
    assert result_path2 == result_path
    dest_conn2 = sqlite3.connect(str(result_path2))
    rows2 = dest_conn2.execute("SELECT id, val FROM test_data;").fetchall()
    dest_conn2.close()
    assert rows2 == [(1, "initial_val")]

    # 3. Migration failure before backup creates staging file
    failing_user_data = tmp_path / "failing_user_data"
    with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("disk I/O error")):
        with pytest.raises(RuntimeError, match="Failed to migrate legacy SQLite database"):
            migrate_legacy_sqlite_database(failing_user_data, temp_dir)

    target_failed_path = failing_user_data / "prioritysuite_dev.sqlite3"
    assert not target_failed_path.exists()
    assert list(failing_user_data.glob("*.tmp")) == []

    # 4. Publication failure (Path.replace fails after backup completes):
    # helper must remove staging file, preserve legacy database, and raise RuntimeError
    pub_fail_user_data = tmp_path / "pub_fail_user_data"
    with patch("pathlib.Path.replace", side_effect=OSError("Permission denied")):
        with pytest.raises(RuntimeError, match="Failed to migrate legacy SQLite database"):
            migrate_legacy_sqlite_database(pub_fail_user_data, temp_dir)

    pub_failed_target = pub_fail_user_data / "prioritysuite_dev.sqlite3"
    assert not pub_failed_target.exists()
    assert list(pub_fail_user_data.glob("*.tmp")) == []
    assert legacy_db.exists()
    src_conn3 = sqlite3.connect(str(legacy_db))
    rows3 = src_conn3.execute("SELECT id, val FROM test_data;").fetchall()
    src_conn3.close()
    assert rows3 == [(1, "updated_in_legacy")]

    # 5. Process-shared lock serialization: simulate destination appearing
    # during exclusive lock acquisition after the initial check passes.
    # Helper must preserve that destination and not initiate a backup.
    race_user_data = tmp_path / "race_user_data"
    race_user_data.mkdir()
    race_target_db = race_user_data / "prioritysuite_dev.sqlite3"
    assert not race_target_db.exists()

    import contextlib

    from config.settings import migration_lock

    original_migration_lock = migration_lock

    @contextlib.contextmanager
    def mock_migration_lock(lock_path):
        race_target_db.write_text("published-by-another-worker")
        with original_migration_lock(lock_path):
            yield

    with patch("config.settings.migration_lock", side_effect=mock_migration_lock):
        with patch("sqlite3.connect") as mock_connect:
            res_race = migrate_legacy_sqlite_database(race_user_data, temp_dir)
            mock_connect.assert_not_called()

    assert res_race == race_target_db
    assert race_target_db.read_text() == "published-by-another-worker"
    assert list(race_user_data.glob("*.tmp")) == []

    # 6. Lock acquisition failure must halt startup and raise RuntimeError
    lock_fail_user_data = tmp_path / "lock_fail_user_data"
    if sys.platform == "win32":
        mock_win_msvcrt = MagicMock()
        mock_win_msvcrt.locking.side_effect = OSError("Locking failed")
        lock_patch = patch.dict("sys.modules", {"msvcrt": mock_win_msvcrt})
    else:
        lock_patch = patch("fcntl.flock", side_effect=OSError("Locking failed"))

    with lock_patch:
        with pytest.raises(RuntimeError, match="Failed to acquire database migration lock"):
            migrate_legacy_sqlite_database(lock_fail_user_data, temp_dir)

    # 7. Destination appearing immediately before atomic replace: unlinks staging, avoids overwrite
    pre_pub_user_data = tmp_path / "pre_pub_user_data"
    pre_pub_target = pre_pub_user_data / "prioritysuite_dev.sqlite3"
    with patch.object(Path, "exists", side_effect=[False, False, True, False, False]):
        res_pre_pub = migrate_legacy_sqlite_database(pre_pub_user_data, temp_dir)
    assert res_pre_pub == pre_pub_target


def test_migration_lock_windows(tmp_path):
    from config.settings import migration_lock

    mock_msvcrt = MagicMock()
    mock_msvcrt.LK_LOCK = 1
    mock_msvcrt.LK_UNLCK = 2
    lock_file = tmp_path / "win_lock.lock"

    with patch("sys.platform", "win32"), patch.dict("sys.modules", {"msvcrt": mock_msvcrt}):
        with migration_lock(lock_file):
            assert mock_msvcrt.locking.call_count == 1
        assert mock_msvcrt.locking.call_count == 2

    mock_msvcrt.locking.side_effect = OSError("Windows file lock error")
    with patch("sys.platform", "win32"), patch.dict("sys.modules", {"msvcrt": mock_msvcrt}):
        with pytest.raises(RuntimeError, match="Failed to acquire database migration lock"):
            with migration_lock(lock_file):
                pass


def test_offline_allowlisted_sidecar_endpoint(settings):
    import socket

    from accounts.forms import is_safe_ollama_endpoint

    settings.DEBUG = False
    settings.OLLAMA_ALLOWED_HOSTS = ["ollama.offline-sidecar.local"]

    # Even if DNS resolution for the offline sidecar fails with gaierror,
    # the allowlisted hostname must be accepted by form validation.
    with patch("socket.getaddrinfo", side_effect=socket.gaierror("NXDOMAIN")):
        assert is_safe_ollama_endpoint("ollama.offline-sidecar.local") is True


def test_shared_sanitization_helpers():
    from llm.service import sanitize_credentials, sanitize_url

    url_with_auth = "https://user:secretpass@api.example.com/v1"
    assert sanitize_url(url_with_auth) == "https://api.example.com/v1"
    assert sanitize_url("http://api.example.com:8080/v1") == "http://api.example.com:8080/v1"
    assert sanitize_url("") == "[default]"
    assert sanitize_url(None) == "[default]"
    assert sanitize_url("http://[invalid:url") == "[invalid-url]"

    msg = "Connection failed with key sk-secret123 and auth https://user:pass456@api.com"
    sanitized = sanitize_credentials(
        msg,
        api_key="sk-secret123",
        api_base="https://user:pass456@api.com",
    )
    assert "sk-secret123" not in sanitized
    assert "pass456" not in sanitized
    assert "[REDACTED]" in sanitized


def test_accounts_forms_endpoint_safety(settings):
    import ipaddress
    import socket

    from accounts.forms import (
        _is_ip_address_safe,
        is_restricted_ip,
        is_safe_ollama_endpoint,
    )

    # 1. IPv4-mapped IPv6 address handling
    mapped_ip = ipaddress.ip_address("::ffff:127.0.0.1")
    assert is_restricted_ip(mapped_ip) is False
    settings.DEBUG = True
    assert _is_ip_address_safe(mapped_ip) is True
    settings.DEBUG = False
    assert _is_ip_address_safe(mapped_ip) is False

    # 2. Metadata hosts
    assert is_safe_ollama_endpoint("169.254.169.254") is False

    # 3. Allowlist with raw IP endpoints
    settings.OLLAMA_ALLOWED_HOSTS = ["127.0.0.1", "169.254.169.254"]
    settings.DEBUG = False
    # 169.254.169.254 is restricted metadata, blocked even if allowlisted
    assert is_safe_ollama_endpoint("169.254.169.254") is False
    # 127.0.0.1 is allowlisted
    assert is_safe_ollama_endpoint("127.0.0.1") is True

    # Explicitly allowlisted non-standard loopback address (e.g. 127.0.0.2)
    settings.OLLAMA_ALLOWED_HOSTS = ["127.0.0.2"]
    assert is_safe_ollama_endpoint("127.0.0.2") is True

    # Allowlist without loopback in production blocks loopback
    settings.OLLAMA_ALLOWED_HOSTS = ["ollama.prod.example"]
    assert is_safe_ollama_endpoint("127.0.0.1") is False

    # 4. Default settings: OLLAMA_ALLOWED_HOSTS is [] (empty list)
    settings.OLLAMA_ALLOWED_HOSTS = []
    settings.DEBUG = False
    assert is_safe_ollama_endpoint("8.8.8.8") is True
    from accounts.forms import validate_llm_api_base

    valid_base = validate_llm_api_base("custom", "https://8.8.8.8/v1")
    assert valid_base == "https://8.8.8.8/v1"
    assert is_safe_ollama_endpoint("10.0.0.1") is False
    assert is_safe_ollama_endpoint("127.0.0.1") is False
    assert is_safe_ollama_endpoint("::ffff:127.0.0.1") is False
    assert is_safe_ollama_endpoint("localhost") is False

    # 5. Fallback when OLLAMA_ALLOWED_HOSTS is None
    settings.OLLAMA_ALLOWED_HOSTS = None
    settings.DEBUG = True
    assert is_safe_ollama_endpoint("localhost") is True
    settings.DEBUG = False
    assert is_safe_ollama_endpoint("localhost") is False
    assert is_safe_ollama_endpoint("10.0.0.1") is False
    assert is_safe_ollama_endpoint("8.8.8.8") is True

    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 11434))],
    ):
        assert is_safe_ollama_endpoint("remote.public.example") is True

    with patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 11434))],
    ):
        assert is_safe_ollama_endpoint("internal.private.example") is False

    with patch("socket.getaddrinfo", side_effect=socket.gaierror("lookup error")):
        assert is_safe_ollama_endpoint("invalid.domain.xyz") is False


# --- 13. MVP 0.2.0: Profile, Admin, Multi-Framework & Navigation Tests ---


def test_user_self_service_profile_update(client, user):
    client.force_login(user)
    # Valid update
    resp = client.post(
        "/accounts/settings/profile/",
        {"first_name": "Alice", "last_name": "Smith", "email": "alice@example.com"},
    )
    assert resp.status_code == 302
    user.refresh_from_db()
    assert user.first_name == "Alice"
    assert user.last_name == "Smith"
    assert user.email == "alice@example.com"

    # Duplicate email validation
    User.objects.create_user(username="dupuser", email="taken@example.com", password="pwd")
    resp2 = client.post(
        "/accounts/settings/profile/",
        {"first_name": "Alice", "last_name": "Smith", "email": "taken@example.com"},
    )
    assert resp2.status_code == 200
    assert "A user with that email address already exists." in resp2.content.decode()


def test_user_self_service_password_change(client, user):
    client.force_login(user)
    # Successful password change
    resp = client.post(
        "/accounts/settings/password/",
        {
            "old_password": "password123",
            "new_password1": "BrandNewSecret99!",
            "new_password2": "BrandNewSecret99!",
        },
    )
    assert resp.status_code == 302
    user.refresh_from_db()
    assert user.check_password("BrandNewSecret99!")

    # Invalid old password
    resp2 = client.post(
        "/accounts/settings/password/",
        {
            "old_password": "wrongpassword",
            "new_password1": "AnotherPassword123!",
            "new_password2": "AnotherPassword123!",
        },
    )
    assert resp2.status_code == 200
    assert "Your old password was entered incorrectly." in resp2.content.decode()


def test_user_administration_access_control(client, user):
    # Unauthenticated redirects to login
    resp = client.get("/accounts/users/")
    assert resp.status_code == 302
    assert "/accounts/login/" in resp.url

    # Authenticated non-staff user gets 403 Forbidden
    client.force_login(user)
    resp = client.get("/accounts/users/")
    assert resp.status_code == 403
    resp = client.get("/accounts/users/create/")
    assert resp.status_code == 403


def test_user_administration_crud_and_safety(client, user, other_user):
    # Promote user to superuser
    user.is_staff = True
    user.is_superuser = True
    user.save()
    client.force_login(user)

    # 1. User list shows metadata only
    resp = client.get("/accounts/users/")
    assert resp.status_code == 200
    content = resp.content.decode()
    assert user.username in content
    assert other_user.username in content
    assert "User Administration" in content

    # 2. Admin creates a new user
    create_resp = client.post(
        "/accounts/users/create/",
        {
            "username": "manageduser",
            "first_name": "Managed",
            "last_name": "User",
            "email": "managed@example.com",
            "password": "ValidPassword987!",
            "password_confirm": "ValidPassword987!",
            "is_active": "on",
            "is_staff": "on",
            "is_superuser": "",
        },
    )
    assert create_resp.status_code == 302
    new_user = User.objects.get(username="manageduser")
    assert new_user.first_name == "Managed"
    assert new_user.is_staff is True
    assert new_user.is_superuser is False
    assert hasattr(new_user, "llm_config")

    # 3. Admin edits the user
    edit_resp = client.post(
        f"/accounts/users/{new_user.id}/edit/",
        {
            "username": "manageduser",
            "first_name": "UpdatedName",
            "last_name": "User",
            "email": "managed@example.com",
            "is_active": "on",
            "is_staff": "on",
            "is_superuser": "",
        },
    )
    assert edit_resp.status_code == 302
    new_user.refresh_from_db()
    assert new_user.first_name == "UpdatedName"

    # 4. Self-action safety: admin cannot deactivate or demote self
    self_edit_resp = client.post(
        f"/accounts/users/{user.id}/edit/",
        {
            "username": user.username,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "is_active": "",
            "is_staff": "",
            "is_superuser": "",
        },
    )
    assert self_edit_resp.status_code == 200
    assert "You cannot deactivate your own account." in self_edit_resp.content.decode()
    assert "You cannot remove your own staff role." in self_edit_resp.content.decode()
    assert "You cannot remove your own superuser role." in self_edit_resp.content.decode()

    # 5. Direct password setting by admin is disabled; admin can send reset email
    assert not client.post(f"/accounts/users/{new_user.id}/password/").status_code == 200

    # Trigger password reset email to new_user
    reset_email_resp = client.post(f"/accounts/users/{new_user.id}/send-reset/")
    assert reset_email_resp.status_code == 302

    # 6. Admin deletes target user
    del_page = client.get(f"/accounts/users/{new_user.id}/delete/")
    assert del_page.status_code == 200
    del_resp = client.post(f"/accounts/users/{new_user.id}/delete/")
    assert del_resp.status_code == 302
    assert not User.objects.filter(username="manageduser").exists()

    # 7. Self-deletion safety: admin cannot delete self
    self_del = client.post(f"/accounts/users/{user.id}/delete/")
    assert self_del.status_code == 302
    assert User.objects.filter(id=user.id).exists()


def test_staff_cannot_modify_or_delete_superusers(client, user, other_user):
    user.is_staff = True
    user.is_superuser = False
    user.save()

    other_user.is_superuser = True
    other_user.save()

    ordinary_user = User.objects.create_user(
        username="ordinary", email="ord@example.com", password="password123"
    )

    client.force_login(user)

    # Cannot edit superuser
    resp = client.get(f"/accounts/users/{other_user.id}/edit/")
    assert resp.status_code == 403

    # Staff cannot trigger reset email for superuser
    resp = client.post(f"/accounts/users/{other_user.id}/send-reset/")
    assert resp.status_code == 403

    # Staff can trigger reset email for ordinary user
    resp_ord = client.post(f"/accounts/users/{ordinary_user.id}/send-reset/")
    assert resp_ord.status_code == 302

    # Direct password override route does not exist
    resp_404 = client.get(f"/accounts/users/{ordinary_user.id}/password/")
    assert resp_404.status_code == 404

    # Cannot delete superuser
    resp = client.post(f"/accounts/users/{other_user.id}/delete/")
    assert resp.status_code == 403


def test_decision_assessment_multi_framework_creation(client, user):
    client.force_login(user)
    fw1 = Framework.objects.create(owner=user, name="Primary FW")
    fw2 = Framework.objects.create(owner=user, name="Secondary FW")
    Domain.objects.create(framework=fw1, name="Primary Domain")
    d2 = Domain.objects.create(framework=fw2, name="Secondary Domain")

    # GET with ?framework=fw2.id selects fw2
    resp = client.get(f"/decisions/create/?framework={fw2.id}")
    assert resp.status_code == 200
    assert "Secondary FW" in resp.content.decode()
    assert "Secondary Domain" in resp.content.decode()

    # POST with framework=fw2.id creates assessment under fw2
    post_resp = client.post(
        "/decisions/create/",
        {
            "framework": fw2.id,
            "title": "Assessment for Secondary",
            "proposal_description": "Testing multi-framework assessment creation",
            "affected_domains": [d2.id],
            "relevant_whys": [],
            "supporting_objectives": [],
            "conflicting_objectives": [],
            "benefits_and_costs": "None",
            "alternatives_considered": "None",
            "unresolved_questions": "None",
            "decision_outcome": "Approved",
            "status": "DECIDED",
        },
    )
    assert post_resp.status_code == 302
    dec = DecisionRecord.objects.get(title="Assessment for Secondary")
    assert dec.framework == fw2

    # Attempting to select another user's framework returns 404
    other = User.objects.create_user(username="stranger", email="st@example.com", password="pwd")
    fw_other = Framework.objects.create(owner=other, name="Stranger FW")
    forbidden_resp = client.get(f"/decisions/create/?framework={fw_other.id}")
    assert forbidden_resp.status_code == 404

    # Non-integer / unicode digit conversion returns 404
    unicode_resp = client.get("/decisions/create/?framework=%C2%B2")
    assert unicode_resp.status_code == 404
    alpha_resp = client.get("/decisions/create/?framework=invalid_id")
    assert alpha_resp.status_code == 404

    # DecisionRecordForm without framework scopes relational fields to none()
    from decisions.forms import DecisionRecordForm

    Why.objects.create(domain=d2, title="Secondary Why")
    Objective.objects.create(primary_domain=d2, title="Secondary Objective")

    empty_form = DecisionRecordForm(framework=None)
    assert empty_form.fields["affected_domains"].queryset.count() == 0
    assert empty_form.fields["relevant_whys"].queryset.count() == 0
    assert empty_form.fields["supporting_objectives"].queryset.count() == 0
    assert empty_form.fields["conflicting_objectives"].queryset.count() == 0


def test_admin_related_only_filter_privacy(user, other_user):
    from django.contrib.admin.sites import AdminSite
    from django.test import RequestFactory

    from frameworks.admin import DomainAdmin
    from frameworks.models import Domain, Framework

    fw_user = Framework.objects.create(owner=user, name="User Private FW")
    fw_other = Framework.objects.create(owner=other_user, name="Other Private FW")
    Domain.objects.create(framework=fw_user, name="User Domain")
    Domain.objects.create(framework=fw_other, name="Other Domain")

    site = AdminSite()
    admin_inst = DomainAdmin(Domain, site)
    rf = RequestFactory()
    req = rf.get("/admin/frameworks/domain/")
    req.user = user

    cl = admin_inst.get_changelist_instance(req)
    for spec in cl.filter_specs:
        if hasattr(spec, "lookup_choices"):
            labels = [c[1] for c in spec.lookup_choices]
            assert all(other_user.username not in label for label in labels)


def test_settings_labels_and_form_action(client, user):
    client.force_login(user)
    resp = client.get("/accounts/settings/")
    assert resp.status_code == 200
    content = resp.content.decode()
    assert 'action="/accounts/settings/"' in content
    assert 'for="id_profile_username"' in content
    assert 'for="id_email"' in content
    assert 'for="id_old_password"' in content


def test_framework_crud_and_switcher(client, user):
    client.force_login(user)

    # 1. Create framework
    resp = client.post(
        "/frameworks/create/",
        {"name": "Secondary Framework", "description": "For side projects and crafts"},
    )
    assert resp.status_code == 302
    fw = Framework.objects.get(name="Secondary Framework", owner=user)
    assert fw.description == "For side projects and crafts"

    # 2. Edit framework
    edit_resp = client.post(
        f"/frameworks/framework/{fw.id}/edit/",
        {"name": "Renamed Framework", "description": "Updated description"},
    )
    assert edit_resp.status_code == 302
    fw.refresh_from_db()
    assert fw.name == "Renamed Framework"

    # 3. Workspace displays switcher with both frameworks
    ws_resp = client.get(f"/frameworks/framework/{fw.id}/")
    assert ws_resp.status_code == 200
    ws_content = ws_resp.content.decode()
    assert "Renamed Framework" in ws_content
    assert "Your Frameworks" in ws_content

    # 4. Delete framework
    del_resp = client.post(f"/frameworks/framework/{fw.id}/delete/")
    assert del_resp.status_code == 302
    assert not Framework.objects.filter(id=fw.id).exists()


def test_thinking_partner_default_view_and_navigation(client, user, framework):
    client.force_login(user)

    # Redirects to user's primary framework chat
    resp = client.get("/llm/chat/")
    assert resp.status_code == 302
    assert resp.url == f"/llm/framework/{framework.id}/chat/"

    # Check navbar and workspace buttons
    ws_resp = client.get(f"/frameworks/framework/{framework.id}/")
    assert ws_resp.status_code == 200
    content = ws_resp.content.decode()
    assert "Thinking Partner" in content
    assert f"/llm/framework/{framework.id}/chat/" in content


def test_version_display(client, user):
    client.force_login(user)
    resp = client.get("/accounts/settings/")
    assert resp.status_code == 200
    content = resp.content.decode()
    assert "PrioritySuite v0.5.0" in content


def test_registration_form_case_insensitive_duplicate_email(db):
    from accounts.forms import UserRegistrationForm

    User.objects.create_user(
        username="existing", email="TestUser@example.com", password="password"
    )

    # Lowercase duplicate email
    form = UserRegistrationForm(
        data={
            "username": "newuser",
            "email": "testuser@example.com",
            "password": "Password123!",
            "password_confirm": "Password123!",
        }
    )
    assert not form.is_valid()
    assert "A user with that email address already exists." in form.errors["email"]

    # Different casing duplicate email
    form2 = UserRegistrationForm(
        data={
            "username": "newuser2",
            "email": "TESTUSER@EXAMPLE.COM",
            "password": "Password123!",
            "password_confirm": "Password123!",
        }
    )
    assert not form2.is_valid()
    assert "A user with that email address already exists." in form2.errors["email"]


def test_staff_cannot_escalate_privileges(client, db):
    staff_user = User.objects.create_user(
        username="staff1", email="staff1@example.com", password="password", is_staff=True
    )
    peer_staff = User.objects.create_user(
        username="staff2", email="staff2@example.com", password="password", is_staff=True
    )
    superuser = User.objects.create_superuser(
        username="admin", email="admin@example.com", password="password"
    )

    client.force_login(staff_user)

    # 1. Staff user cannot promote new user to staff or superuser via user_create
    resp = client.post(
        "/accounts/users/create/",
        {
            "username": "escalated",
            "email": "escalated@example.com",
            "password": "Password123!",
            "password_confirm": "Password123!",
            "is_staff": "on",
            "is_superuser": "on",
        },
    )
    assert resp.status_code == 302
    created = User.objects.get(username="escalated")
    assert not created.is_staff
    assert not created.is_superuser

    # 2. Staff user cannot edit peer staff user or superuser
    resp_peer = client.get(f"/accounts/users/{peer_staff.id}/edit/")
    assert resp_peer.status_code == 403
    resp_super = client.get(f"/accounts/users/{superuser.id}/edit/")
    assert resp_super.status_code == 403

    # 3. Staff user cannot delete peer staff user or superuser
    del_peer = client.post(f"/accounts/users/{peer_staff.id}/delete/")
    assert del_peer.status_code == 403
    assert User.objects.filter(id=peer_staff.id).exists()

    del_super = client.post(f"/accounts/users/{superuser.id}/delete/")
    assert del_super.status_code == 403
    assert User.objects.filter(id=superuser.id).exists()

    # 4. Superuser can edit and delete staff users
    client.force_login(superuser)
    resp_edit = client.get(f"/accounts/users/{peer_staff.id}/edit/")
    assert resp_edit.status_code == 200


def test_privacy_isolated_user_admin_password_and_deletion(client, db):
    staff_user = User.objects.create_user(
        username="staff_admin", email="staff_admin@example.com", password="password", is_staff=True
    )
    target_user = User.objects.create_user(
        username="target_user", email="target@example.com", password="password"
    )
    superuser = User.objects.create_superuser(
        username="superadmin", email="superadmin@example.com", password="password"
    )

    # Staff user attempting to access password change page in admin
    client.force_login(staff_user)
    resp = client.get(f"/admin/auth/user/{target_user.id}/password/")
    assert resp.status_code == 403

    # Superuser attempting to access password change page in admin is disabled
    client.force_login(superuser)
    resp_super = client.get(f"/admin/auth/user/{target_user.id}/password/")
    assert resp_super.status_code == 403

    # Ensure Framework, Domain, LLMConfig cascade deletion works
    # when superuser deletes user in Admin
    fw = Framework.objects.create(owner=target_user, name="Target Framework")
    Domain.objects.create(framework=fw, name="Target Domain")
    from accounts.models import UserLLMConfig

    UserLLMConfig.objects.create(user=target_user, provider="openai")

    # Confirmation page GET does not leak private framework/domain names
    get_del = client.get(f"/admin/auth/user/{target_user.id}/delete/")
    assert get_del.status_code == 200
    del_content = get_del.content.decode()
    assert "Target Framework" not in del_content
    assert "Target Domain" not in del_content
    assert f"User: {target_user.username}" in del_content

    # Non-superuser staff cannot escalate privileges via admin user change form
    from django.contrib.auth.models import Permission

    change_perm = Permission.objects.get(codename="change_user")
    staff_user.user_permissions.add(change_perm)

    client.force_login(staff_user)
    staff_edit_resp = client.get(f"/admin/auth/user/{staff_user.id}/change/")
    assert staff_edit_resp.status_code == 200
    # is_superuser and is_staff are readonly for non-superusers
    assert "is_superuser" in staff_edit_resp.context["adminform"].readonly_fields
    assert "is_staff" in staff_edit_resp.context["adminform"].readonly_fields

    # Attempting to post is_superuser=on does not escalate
    client.post(
        f"/admin/auth/user/{staff_user.id}/change/",
        {"username": "staff_admin", "email": "staff_admin@example.com", "is_superuser": "on"},
    )
    staff_user.refresh_from_db()
    assert not staff_user.is_superuser

    client.force_login(superuser)
    del_resp = client.post(f"/admin/auth/user/{target_user.id}/delete/", {"post": "yes"})
    assert del_resp.status_code == 302
    assert not User.objects.filter(id=target_user.id).exists()
    assert not Framework.objects.filter(id=fw.id).exists()
    assert not UserLLMConfig.objects.filter(user_id=target_user.id).exists()


def test_user_list_view_pagination(client, db):
    superuser = User.objects.create_superuser(
        username="admin_page", email="admin_page@example.com", password="password"
    )
    # Create 30 users to test pagination (25 per page)
    for i in range(30):
        User.objects.create_user(username=f"page_user_{i}", email=f"page_{i}@example.com")

    client.force_login(superuser)
    resp = client.get("/accounts/users/")
    assert resp.status_code == 200
    assert "users_list" in resp.context
    assert "page_obj" in resp.context
    assert len(resp.context["users_list"]) == 25
    assert resp.context["page_obj"].paginator.num_pages == 2

    resp_p2 = client.get("/accounts/users/?page=2")
    assert resp_p2.status_code == 200
    assert len(resp_p2.context["users_list"]) > 0


def test_multi_framework_switchers_in_review_compare_chat(client, user):
    client.force_login(user)
    fw1 = Framework.objects.create(owner=user, name="Primary FW")
    fw2 = Framework.objects.create(owner=user, name="Secondary FW")

    # 1. Review view displays switcher dropdown
    resp_rev = client.get(f"/frameworks/review/{fw1.id}/")
    assert resp_rev.status_code == 200
    rev_content = resp_rev.content.decode()
    assert "Switch Framework" in rev_content
    assert f"/frameworks/review/{fw2.id}/" in rev_content

    # 2. Compare view displays switcher dropdown and accepts ?framework=<id>
    resp_comp = client.get(f"/decisions/compare/?framework={fw2.id}")
    assert resp_comp.status_code == 200
    comp_content = resp_comp.content.decode()
    assert "Switch Framework" in comp_content
    assert f"/decisions/compare/{fw1.id}/" in comp_content
    assert resp_comp.context["framework"].id == fw2.id

    # Verify dedicated path compare_detail keeps framework in buttons and forms
    resp_comp_detail = client.get(f"/decisions/compare/{fw2.id}/")
    assert resp_comp_detail.status_code == 200
    detail_content = resp_comp_detail.content.decode()
    assert f"/decisions/compare/{fw2.id}/?type=objectives" in detail_content
    assert f"/decisions/compare/{fw2.id}/?type=goals" in detail_content
    assert f'action="/decisions/compare/{fw2.id}/"' in detail_content

    # 3. Chat view displays switcher dropdown
    resp_chat = client.get(f"/llm/framework/{fw1.id}/chat/")
    assert resp_chat.status_code == 200
    chat_content = resp_chat.content.decode()
    assert "Switch Framework" in chat_content
    assert f"/llm/framework/{fw2.id}/chat/" in chat_content


def test_decision_form_validation_error_rendering(client, user, framework):
    client.force_login(user)
    # Submit invalid decision form (missing required title)
    resp = client.post("/decisions/create/", {"framework": framework.id, "title": ""})
    assert resp.status_code == 200
    content = resp.content.decode()
    assert "This field is required." in content
    assert "text-danger small mt-1" in content


def test_email_password_reset_flow(client, user, mailoutbox):
    # 1. User requests password reset via email
    resp = client.get("/accounts/password-reset/")
    assert resp.status_code == 200
    assert "Reset Password" in resp.content.decode()

    post_resp = client.post("/accounts/password-reset/", {"email": user.email})
    assert post_resp.status_code == 302
    assert post_resp.url == "/accounts/password-reset/done/"

    # Check email was generated and sent
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert user.email in mail.to
    assert "PrioritySuite Password Reset Request" in mail.subject
    assert "/accounts/reset/" in mail.body

    # Extract uidb64 and token from email body
    import re

    match = re.search(r"/accounts/reset/([^/]+)/([^/]+)/", mail.body)
    assert match is not None
    uidb64, token = match.group(1), match.group(2)

    # 2. User accesses reset confirm page
    # (redirects to set-password to avoid token leak in Referer)
    confirm_get = client.get(f"/accounts/reset/{uidb64}/{token}/", follow=True)
    assert confirm_get.status_code == 200
    assert "Set New Password" in confirm_get.content.decode()

    # 3. User sets new password
    confirm_post = client.post(
        f"/accounts/reset/{uidb64}/set-password/",
        {"new_password1": "BrandNewSecret99!", "new_password2": "BrandNewSecret99!"},
    )
    assert confirm_post.status_code == 302
    assert confirm_post.url == "/accounts/reset/done/"

    # 4. Sign in with new password
    login_resp = client.post(
        "/accounts/login/", {"username": user.username, "password": "BrandNewSecret99!"}
    )
    assert login_resp.status_code == 302
    assert login_resp.url == "/frameworks/"


def test_staff_send_password_reset_email(client, db, mailoutbox):
    staff_user = User.objects.create_user(
        username="staff_member", email="staff@example.com", password="password", is_staff=True
    )
    regular_user = User.objects.create_user(
        username="regular_person", email="regular@example.com", password="password"
    )
    no_email_user = User.objects.create_user(username="no_email", email="", password="password")

    client.force_login(staff_user)

    # Sending reset to user with email
    resp = client.post(f"/accounts/users/{regular_user.id}/send-reset/")
    assert resp.status_code == 302
    assert len(mailoutbox) == 1
    assert regular_user.email in mailoutbox[0].to

    # Sending reset to user without email displays error
    resp_no_email = client.post(f"/accounts/users/{no_email_user.id}/send-reset/")
    assert resp_no_email.status_code == 302
    assert len(mailoutbox) == 1  # No new email sent


def test_profile_theme_mode_update(client, user):
    client.force_login(user)
    # Profile update now saves theme preference
    resp = client.post(
        "/accounts/settings/profile/",
        {
            "first_name": "Autumn",
            "last_name": "Tester",
            "email": user.email,
            "theme_preference": "dark",
        },
    )
    assert resp.status_code == 302
    user.refresh_from_db()
    assert user.first_name == "Autumn"
    assert user.llm_config.theme_preference == "dark"


def test_export_markdown_framework_switcher_and_links(client, user):
    client.force_login(user)
    fw1 = Framework.objects.create(owner=user, name="Main Export FW")
    fw2 = Framework.objects.create(owner=user, name="Second Export FW")

    resp = client.get(f"/exports/framework/{fw1.id}/")
    assert resp.status_code == 200
    content = resp.content.decode()
    assert "Switch Framework" in content
    assert f"/exports/framework/{fw2.id}/" in content
    assert f"/frameworks/framework/{fw1.id}/" in content  # Return link


def test_demo_mode_management_command_and_login(db, client, settings):
    settings.DEMO_MODE = True
    settings.DEMO_USERNAME = "demo_test"

    from django.core.management import call_command

    call_command("reset_demo", username="demo_test")

    demo_user = User.objects.get(username="demo_test")
    assert demo_user.frameworks.count() == 3
    assert demo_user.frameworks.filter(name="Career & Vocation Transition").exists()
    assert demo_user.frameworks.filter(name="Independent Creator & Sustainable Pace").exists()

    # Login screen shows demo button
    resp_login = client.get("/accounts/login/")
    assert resp_login.status_code == 200
    assert "Explore Live Demo" in resp_login.content.decode()

    # Single-click demo login
    resp_demo_auth = client.post("/accounts/demo-login/")
    assert resp_demo_auth.status_code == 302
    assert resp_demo_auth.url == "/frameworks/"

    # Demo mode banner is visible in base.html
    client.force_login(demo_user)
    resp_ws = client.get("/frameworks/")
    assert "Demo Mode Active:" in resp_ws.content.decode()

    # Security boundaries on demo user
    resp_profile = client.post("/accounts/settings/profile/", {"first_name": "Hacked"})
    assert resp_profile.status_code == 302
    demo_user.refresh_from_db()
    assert demo_user.first_name == "Demo"

    resp_pwd = client.post(
        "/accounts/settings/password/",
        {"old_password": "pwd", "new_password1": "New", "new_password2": "New"},
    )
    assert resp_pwd.status_code == 302

    resp_del = client.post("/accounts/delete-account/")
    assert resp_del.status_code == 302
    assert User.objects.filter(username="demo_test").exists()

    # Settings modifications, LLM test, and vault export disabled for demo user
    resp_settings_post = client.post(
        "/accounts/settings/",
        {"provider": "openai"},
        follow=True,
    )
    assert resp_settings_post.status_code == 200
    messages_settings = [m.message for m in resp_settings_post.context["messages"]]
    assert "LLM configuration cannot be modified in the live demo." in messages_settings

    with patch("llm.service.generate_reflection") as mock_gen:
        resp_test_llm = client.post(
            "/accounts/settings/test-llm/",
            {
                "provider": "openai",
                "api_key": "sk-test-valid-key",
                "model_name": "gpt-4o",
                "consent_given": "true",
            },
            follow=True,
        )
        assert resp_test_llm.status_code == 200
        messages_llm = [m.message for m in resp_test_llm.context["messages"]]
        assert "External LLM connection testing is disabled in the live demo." in messages_llm
        mock_gen.assert_not_called()

    resp_vault_export = client.post(
        "/accounts/settings/vault/export/",
        {"password": "pwd"},
        follow=True,
    )
    assert resp_vault_export.status_code == 200
    messages_vault = [m.message for m in resp_vault_export.context["messages"]]
    assert "Vault export is disabled in the live demo." in messages_vault

    # Prevent registration squatting of DEMO_USERNAME (client must be logged out)
    client.logout()
    resp_reg_squat = client.post(
        "/accounts/register/",
        {
            "username": "demo_test",
            "email": "squatter@example.com",
            "password": "Password123!",
            "password_confirm": "Password123!",
        },
    )
    assert resp_reg_squat.status_code == 200
    assert "reserved for the demonstration account" in resp_reg_squat.content.decode()

    # Re-running reset_demo on an existing demo user resets config and wipes API keys
    from accounts.models import UserLLMConfig

    cfg = UserLLMConfig.objects.get(user=demo_user)
    cfg.api_key = "sk-test-secret-key-123"
    cfg.theme_preference = "dark_autumn"
    cfg.save()

    call_command("reset_demo", username="demo_test")
    cfg.refresh_from_db()
    assert cfg.api_key == ""
    assert cfg.theme_preference == "auto"

    # reset_demo refuses to reset privileged or passworded accounts
    User.objects.create_user(username="protected_user", password="secure_password")
    with pytest.raises(ValueError, match="account has password"):
        call_command("reset_demo", username="protected_user")

    # When DEMO_MODE is False, demo restrictions must not apply
    settings.DEMO_MODE = False
    from accounts.views import _is_demo_user

    assert not _is_demo_user(demo_user)
    settings.DEMO_MODE = True

    # Security check: rejected demo login if demo_user is staff, superuser, or has password
    User.objects.create_user(username="staff_demo", password="secretpassword", is_staff=True)
    settings.DEMO_USERNAME = "staff_demo"
    resp_rejected = client.post("/accounts/demo-login/")
    assert resp_rejected.status_code == 403

    # Inactive privileged or passworded account must also be rejected
    User.objects.create_user(
        username="inactive_pw_demo", password="secretpassword", is_active=False
    )
    settings.DEMO_USERNAME = "inactive_pw_demo"
    resp_rejected_inactive = client.post("/accounts/demo-login/")
    assert resp_rejected_inactive.status_code == 403


def test_zero_knowledge_encrypted_vault_export_and_restore(client, user):
    client.force_login(user)
    from datetime import UTC, datetime

    from frameworks.models import Goal
    from frameworks.services import seed_sample_framework

    seed_sample_framework(user)

    # Assign distinct fixed historical timestamps to source framework and items
    t_fw = datetime(2023, 1, 15, 10, 30, tzinfo=UTC)
    t_dec = datetime(2023, 2, 20, 14, 0, tzinfo=UTC)
    t_obj = datetime(2023, 3, 10, 8, 45, tzinfo=UTC)
    t_goal = datetime(2023, 4, 5, 16, 15, tzinfo=UTC)

    src_fw = Framework.objects.get(owner=user)
    Framework.objects.filter(id=src_fw.id).update(created_at=t_fw)
    src_dec = src_fw.decisions.first()
    src_fw.decisions.filter(id=src_dec.id).update(created_at=t_dec)
    src_dom = src_fw.domains.first()
    src_obj = src_dom.primary_objectives.first()
    src_dom.primary_objectives.filter(id=src_obj.id).update(created_at=t_obj)
    src_goal = Goal.objects.create(
        primary_domain=src_dom,
        title="Historical Goal",
        target_date="2025-12-31",
    )
    Goal.objects.filter(id=src_goal.id).update(created_at=t_goal)

    # 1. Export encrypted vault with invalid password
    resp_bad = client.post("/accounts/settings/vault/export/", {"password": "wrong"})
    assert resp_bad.status_code == 302
    assert "messages" in resp_bad.cookies or resp_bad.url == "/accounts/settings/"

    # 2. Export encrypted vault with correct password
    resp_export = client.post("/accounts/settings/vault/export/", {"password": "password123"})
    assert resp_export.status_code == 200
    assert resp_export["Content-Type"] == "application/json"
    assert "attachment; filename=" in resp_export["Content-Disposition"]

    import json
    from io import BytesIO

    envelope = json.loads(resp_export.content.decode("utf-8"))
    assert envelope["format"] == "prioritysuite-encrypted-vault-v1"
    assert "ciphertext" in envelope

    # 3. Simulate new user restoring from this vault
    new_user = User.objects.create_user(username="restored_user", password="my_vault_password")
    client.force_login(new_user)
    assert Framework.objects.filter(owner=new_user).count() == 0

    # Wrong password on restore fails
    vault_bytes = BytesIO(resp_export.content)
    vault_bytes.name = "vault.json"
    resp_fail = client.post(
        "/accounts/settings/vault/restore/",
        {"vault_file": vault_bytes, "password": "wrong_vault_password"},
    )
    assert resp_fail.status_code == 302
    assert Framework.objects.filter(owner=new_user).count() == 0

    # Correct password restores user frameworks and items
    vault_bytes.seek(0)
    resp_ok = client.post(
        "/accounts/settings/vault/restore/",
        {"vault_file": vault_bytes, "password": "password123"},
    )
    assert resp_ok.status_code == 302
    assert Framework.objects.filter(owner=new_user).count() == 1
    fw = Framework.objects.get(owner=new_user)
    assert fw.domains.count() == 3
    assert fw.decisions.count() == 1
    assert fw.reflections.count() == 1

    # Malformed envelope validation checks
    bad_bytes_list = BytesIO(b"[]")
    bad_bytes_list.name = "vault.json"
    resp_bad_root = client.post(
        "/accounts/settings/vault/restore/",
        {"vault_file": bad_bytes_list, "password": "password123"},
    )
    assert resp_bad_root.status_code == 302

    bad_bytes_fields = BytesIO(b'{"salt": 123, "ciphertext": 456}')
    bad_bytes_fields.name = "vault.json"
    resp_bad_fields = client.post(
        "/accounts/settings/vault/restore/",
        {"vault_file": bad_bytes_fields, "password": "password123"},
    )
    assert resp_bad_fields.status_code == 302

    # Verify is_sample flag and exact match on original created_at timestamps
    assert fw.is_sample is True
    assert fw.created_at == t_fw
    dec = fw.decisions.first()
    assert dec.created_at == t_dec
    dom = fw.domains.get(name=src_dom.name)
    assert dom.is_sample is True
    assert dom.created_at is not None
    obj = dom.primary_objectives.get(title=src_obj.title)
    assert obj.is_sample is True
    assert obj.created_at == t_obj
    goal = dom.primary_goals.get(title="Historical Goal")
    assert goal.created_at == t_goal

    # Additional coverage tests for accounts/vault.py
    from accounts.vault import derive_vault_key

    # derive_vault_key rejects unsupported iterations
    with pytest.raises(ValueError, match="Unsupported PBKDF2 iteration count"):
        derive_vault_key("pwd", b"1234567890123456", iterations=999)

    # Oversized payload rejected on export
    from accounts.vault import create_encrypted_vault_payload

    with patch("accounts.vault.MAX_RAW_VAULT_BYTES", 10):
        with pytest.raises(ValueError, match="exceeds the maximum allowed export size"):
            create_encrypted_vault_payload(new_user, "password123")

    # Envelope validation checks in decrypt_and_restore_vault
    from accounts.vault import decrypt_and_restore_vault

    with pytest.raises(ValueError, match="root must be a JSON dictionary"):
        decrypt_and_restore_vault(new_user, "not-a-dict", "pwd")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Unsupported vault format version"):
        decrypt_and_restore_vault(new_user, {"format": "invalid-v0"}, "pwd")

    with pytest.raises(ValueError, match="Unsupported key derivation function"):
        decrypt_and_restore_vault(
            new_user,
            {"format": "prioritysuite-encrypted-vault-v1", "kdf": "MD5"},
            "pwd",
        )

    with pytest.raises(ValueError, match="missing or invalid salt or ciphertext"):
        decrypt_and_restore_vault(
            new_user,
            {
                "format": "prioritysuite-encrypted-vault-v1",
                "kdf": "PBKDF2-HMAC-SHA256",
                "salt": None,
                "ciphertext": None,
            },
            "pwd",
        )

    with pytest.raises(ValueError, match="exceeds maximum allowed size"):
        decrypt_and_restore_vault(
            new_user,
            {
                "format": "prioritysuite-encrypted-vault-v1",
                "kdf": "PBKDF2-HMAC-SHA256",
                "salt": "c2FsdHNhbHRzYWx0",
                "ciphertext": "x" * 20_000_000,
            },
            "pwd",
        )

    with pytest.raises(ValueError, match="Unsupported or unauthorized PBKDF2"):
        decrypt_and_restore_vault(
            new_user,
            {
                "format": "prioritysuite-encrypted-vault-v1",
                "kdf": "PBKDF2-HMAC-SHA256",
                "salt": "c2FsdHNhbHRzYWx0",
                "ciphertext": "validciphertext",
                "iterations": 1234,
            },
            "pwd",
        )

    with pytest.raises(ValueError, match="Invalid salt in vault envelope"):
        decrypt_and_restore_vault(
            new_user,
            {
                "format": "prioritysuite-encrypted-vault-v1",
                "kdf": "PBKDF2-HMAC-SHA256",
                "salt": "invalid-base64!@#",
                "ciphertext": "validciphertext",
            },
            "pwd",
        )

    with pytest.raises(ValueError, match="Invalid salt length in vault envelope"):
        import base64

        short_salt = base64.b64encode(b"short").decode("utf-8")
        decrypt_and_restore_vault(
            new_user,
            {
                "format": "prioritysuite-encrypted-vault-v1",
                "kdf": "PBKDF2-HMAC-SHA256",
                "salt": short_salt,
                "ciphertext": "validciphertext",
            },
            "pwd",
        )

    # restore_user_data_from_dict validation paths
    from accounts.vault import restore_user_data_from_dict

    with pytest.raises(ValueError, match="Decrypted vault payload must be a JSON dictionary"):
        restore_user_data_from_dict(new_user, "not-a-dict")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Vault payload 'frameworks' field must be a list"):
        restore_user_data_from_dict(new_user, {"frameworks": "not-a-list"})

    with pytest.raises(ValueError, match="Framework entry in vault payload must be a dictionary"):
        restore_user_data_from_dict(new_user, {"frameworks": ["not-a-dict"]})

    with pytest.raises(ValueError, match="created_at must be a string"):
        restore_user_data_from_dict(new_user, {"frameworks": [{"name": "F", "created_at": 123}]})

    with pytest.raises(ValueError, match="Domains list in framework"):
        restore_user_data_from_dict(new_user, {"frameworks": [{"name": "F", "domains": "bad"}]})

    with pytest.raises(ValueError, match="Domain entry must be a dictionary"):
        restore_user_data_from_dict(new_user, {"frameworks": [{"name": "F", "domains": ["bad"]}]})

    with pytest.raises(ValueError, match="Whys in domain"):
        restore_user_data_from_dict(
            new_user, {"frameworks": [{"name": "F", "domains": [{"name": "D", "whys": "bad"}]}]}
        )

    with pytest.raises(ValueError, match="Why entry must be a dictionary"):
        restore_user_data_from_dict(
            new_user, {"frameworks": [{"name": "F", "domains": [{"name": "D", "whys": ["bad"]}]}]}
        )

    with pytest.raises(ValueError, match="Objectives in domain"):
        restore_user_data_from_dict(
            new_user,
            {"frameworks": [{"name": "F", "domains": [{"name": "D", "objectives": "bad"}]}]},
        )

    with pytest.raises(ValueError, match="Objective entry must be a dictionary"):
        restore_user_data_from_dict(
            new_user,
            {"frameworks": [{"name": "F", "domains": [{"name": "D", "objectives": ["bad"]}]}]},
        )

    with pytest.raises(ValueError, match="Objective 'O' created_at must be a string"):
        restore_user_data_from_dict(
            new_user,
            {
                "frameworks": [
                    {
                        "name": "F",
                        "domains": [
                            {"name": "D", "objectives": [{"title": "O", "created_at": 123}]}
                        ],
                    }
                ]
            },
        )

    with pytest.raises(ValueError, match="why_ids must be a list"):
        restore_user_data_from_dict(
            new_user,
            {
                "frameworks": [
                    {
                        "name": "F",
                        "domains": [
                            {"name": "D", "objectives": [{"title": "O", "why_ids": "bad"}]}
                        ],
                    }
                ]
            },
        )

    with pytest.raises(ValueError, match="related_domain_ids must be a list"):
        restore_user_data_from_dict(
            new_user,
            {
                "frameworks": [
                    {
                        "name": "F",
                        "domains": [
                            {
                                "name": "D",
                                "objectives": [{"title": "O", "related_domain_ids": "bad"}],
                            }
                        ],
                    }
                ]
            },
        )

    with pytest.raises(ValueError, match="Goals in domain"):
        restore_user_data_from_dict(
            new_user, {"frameworks": [{"name": "F", "domains": [{"name": "D", "goals": "bad"}]}]}
        )

    with pytest.raises(ValueError, match="Goal entry must be a dictionary"):
        restore_user_data_from_dict(
            new_user, {"frameworks": [{"name": "F", "domains": [{"name": "D", "goals": ["bad"]}]}]}
        )

    with pytest.raises(ValueError, match="Goal 'G' created_at must be a string"):
        restore_user_data_from_dict(
            new_user,
            {
                "frameworks": [
                    {
                        "name": "F",
                        "domains": [{"name": "D", "goals": [{"title": "G", "created_at": 123}]}],
                    }
                ]
            },
        )

    with pytest.raises(ValueError, match="objective_ids must be a list"):
        restore_user_data_from_dict(
            new_user,
            {
                "frameworks": [
                    {
                        "name": "F",
                        "domains": [
                            {"name": "D", "goals": [{"title": "G", "objective_ids": "bad"}]}
                        ],
                    }
                ]
            },
        )

    with pytest.raises(ValueError, match="Decisions in framework"):
        restore_user_data_from_dict(new_user, {"frameworks": [{"name": "F", "decisions": "bad"}]})

    with pytest.raises(ValueError, match="Decision entry must be a dictionary"):
        restore_user_data_from_dict(
            new_user, {"frameworks": [{"name": "F", "decisions": ["bad"]}]}
        )

    with pytest.raises(ValueError, match="Decision 'Dec' created_at must be a string"):
        restore_user_data_from_dict(
            new_user,
            {"frameworks": [{"name": "F", "decisions": [{"title": "Dec", "created_at": 123}]}]},
        )

    with pytest.raises(ValueError, match="Reflections in framework"):
        restore_user_data_from_dict(
            new_user, {"frameworks": [{"name": "F", "reflections": "bad"}]}
        )

    with pytest.raises(ValueError, match="Reflection entry must be a dictionary"):
        restore_user_data_from_dict(
            new_user, {"frameworks": [{"name": "F", "reflections": ["bad"]}]}
        )

    with pytest.raises(ValueError, match="Reflection log created_at must be a string"):
        restore_user_data_from_dict(
            new_user,
            {"frameworks": [{"name": "F", "reflections": [{"created_at": 123}]}]},
        )

    # Legacy archive restore fallback (by title and name without IDs)
    legacy_payload = {
        "frameworks": [
            {
                "name": "Legacy FW",
                "description": "Legacy fallback test",
                "domains": [
                    {
                        "name": "Domain A",
                        "whys": [{"title": "Why A"}],
                        "objectives": [
                            {
                                "title": "Obj A",
                                "whys": ["Why A"],
                                "related_domains": ["Domain A"],
                            }
                        ],
                        "goals": [
                            {
                                "title": "Goal A",
                                "objectives": ["Obj A"],
                                "related_domains": ["Domain A"],
                            }
                        ],
                    }
                ],
                "decisions": [
                    {
                        "title": "Dec A",
                        "affected_domains": ["Domain A"],
                        "relevant_whys": ["Why A"],
                        "supporting_objectives": ["Obj A"],
                        "conflicting_objectives": ["Obj A"],
                    }
                ],
                "reflections": [
                    {
                        "decision_title": "Dec A",
                        "user_prompt": "Prompt",
                        "context_snapshot": "Context",
                        "llm_response": "Response",
                    }
                ],
            }
        ]
    }
    legacy_count = restore_user_data_from_dict(new_user, legacy_payload)
    assert legacy_count == 1
    leg_fw = Framework.objects.get(name="Legacy FW")
    assert leg_fw.domains.count() == 1
    leg_dom = leg_fw.domains.first()
    leg_obj = leg_dom.primary_objectives.first()
    assert leg_obj.whys.count() == 1
    assert leg_obj.related_domains.count() == 1
    leg_goal = leg_dom.primary_goals.first()
    assert leg_goal.objectives.count() == 1
    assert leg_goal.related_domains.count() == 1
    leg_dec = leg_fw.decisions.first()
    assert leg_dec.affected_domains.count() == 1
    assert leg_dec.relevant_whys.count() == 1
    assert leg_dec.supporting_objectives.count() == 1
    assert leg_dec.conflicting_objectives.count() == 1
    assert leg_fw.reflections.count() == 1
    assert leg_fw.reflections.first().decision == leg_dec


def test_v050_framework_templates_library(client, user):
    """Test browsing and applying predefined life framework templates."""
    client.force_login(user)
    resp = client.get("/frameworks/templates/")
    assert resp.status_code == 200
    content = resp.content.decode()
    assert "Predefined Life Framework Library" in content
    assert "Balanced Life &amp; Priorities" in content
    assert "Career &amp; Vocation Transition" in content
    assert "Independent Creator &amp; Sustainable Pace" in content
    assert "Parenting &amp; Family Stewardship" in content
    assert "Academic Research &amp; Deep Work" in content
    assert "Civic Engagement &amp; Community" in content

    # Apply template as sample
    resp_apply_sample = client.post(
        "/frameworks/templates/apply/academic_deep_work/",
        {"as_sample": "true"},
    )
    assert resp_apply_sample.status_code == 302
    fw_sample = Framework.objects.get(owner=user, name="Academic Research & Deep Work")
    assert fw_sample.is_sample is True
    assert fw_sample.domains.count() == 2

    # Apply caregiving template as personal framework
    resp_apply_caregiving = client.post(
        "/frameworks/templates/apply/caregiving_support/",
        {"as_sample": "false"},
    )
    assert resp_apply_caregiving.status_code == 302
    fw_care = Framework.objects.get(
        owner=user, name="Parenting, Caregiving & Family Stewardship"
    )
    assert fw_care.is_sample is False
    assert fw_care.domains.count() == 2
    assert fw_care.domains.first().whys.count() >= 1

    # Apply template as personal framework (not sample)
    resp_apply_live = client.post(
        "/frameworks/templates/apply/civic_stewardship/",
        {"as_sample": "false"},
    )
    assert resp_apply_live.status_code == 302
    fw_live = Framework.objects.get(owner=user, name="Civic Engagement & Community Stewardship")
    assert fw_live.is_sample is False
    assert fw_live.domains.count() == 2

    # Unknown slug fails gracefully
    resp_bad_slug = client.post(
        "/frameworks/templates/apply/non_existent_slug/",
        {"as_sample": "false"},
    )
    assert resp_bad_slug.status_code == 302


def test_v050_relationship_map_and_diagnostics(client, user):
    """Test interactive visual map data and alignment diagnostics."""
    client.force_login(user)
    from frameworks.services import seed_sample_framework
    from frameworks.visualization import build_framework_graph

    fw = seed_sample_framework(user, as_sample=False)
    graph = build_framework_graph(fw)
    assert graph["domain_count"] == 3
    assert len(graph["nodes"]) > 0
    assert len(graph["edges"]) > 0
    assert "diagnostics" in graph
    assert len(graph["decisions"]) == 1

    resp = client.get(f"/frameworks/framework/{fw.id}/map/")
    assert resp.status_code == 200
    content = resp.content.decode()
    assert "Relationship Map" in content
    assert "Unanchored Goals" in content
    assert "Priority Flow Canvas" in content


def test_v050_historical_snapshots_and_comparison(client, user):
    """Test capturing snapshots, diffing evolution, and vault backup of snapshots."""
    client.force_login(user)
    from frameworks.models import FrameworkSnapshot, StatusChoices
    from frameworks.services import seed_sample_framework

    fw = seed_sample_framework(user, as_sample=False)

    # 1. Capture snapshot
    resp_create = client.post(
        f"/frameworks/framework/{fw.id}/history/create/",
        {
            "title": "Baseline 2026 Snapshot",
            "notes": "Testing snapshot creation and diffing.",
        },
    )
    assert resp_create.status_code == 302
    assert fw.snapshots.count() == 1
    snap = fw.snapshots.first()
    assert snap.title == "Baseline 2026 Snapshot"
    assert str(snap) == f"Baseline 2026 Snapshot ({snap.created_at.strftime('%Y-%m-%d')})"

    # 2. View snapshot list
    resp_list = client.get(f"/frameworks/framework/{fw.id}/history/")
    assert resp_list.status_code == 200
    assert "Baseline 2026 Snapshot" in resp_list.content.decode()

    # 3. Mutate live framework (add objective, change goal status)
    dom = fw.domains.first()
    dom.primary_objectives.create(
        title="Newly Added Objective in Live",
        status=StatusChoices.ACTIVE,
    )
    goal = dom.primary_goals.first()
    goal.status = StatusChoices.COMPLETED
    goal.save()

    # 4. Compare snapshot vs live
    resp_compare = client.get(f"/frameworks/framework/{fw.id}/history/{snap.id}/")
    assert resp_compare.status_code == 200
    compare_content = resp_compare.content.decode()
    assert "Snapshot Comparison" in compare_content
    assert "Newly Added Objective in Live" in compare_content
    assert "Transitioned from" in compare_content

    # 5. Vault serialization and restore preserves snapshots and remaps internal IDs
    from accounts.vault import (
        create_encrypted_vault_payload,
        decrypt_and_restore_vault,
    )

    vault_payload = create_encrypted_vault_payload(user, "password123")
    new_user = User.objects.create_user(username="snap_user", password="my_vault_password")
    restored_count = decrypt_and_restore_vault(new_user, vault_payload, "password123")
    assert restored_count >= 1
    restored_fw = Framework.objects.get(owner=new_user, name=fw.name)
    assert restored_fw.snapshots.count() == 1
    restored_snap = restored_fw.snapshots.first()
    assert restored_snap.title == "Baseline 2026 Snapshot"
    assert restored_snap.notes == "Testing snapshot creation and diffing."
    assert "domains" in restored_snap.snapshot_data

    # Verify ID remapping: snapshot internal IDs should match the new DB IDs of restored items
    restored_dom = restored_fw.domains.first()
    snap_dom_data = restored_snap.snapshot_data["domains"][0]
    assert snap_dom_data["id"] == restored_dom.id
    if snap_dom_data.get("goals"):
        assert snap_dom_data["goals"][0]["id"] == restored_dom.primary_goals.first().id

    # 6. Title bounding in snapshot create
    resp_create_long = client.post(
        f"/frameworks/framework/{fw.id}/history/create/",
        {
            "title": "A" * 300,
            "notes": "Testing title length limit.",
        },
    )
    assert resp_create_long.status_code == 302
    long_snap = fw.snapshots.filter(notes="Testing title length limit.").first()
    assert long_snap is not None
    assert len(long_snap.title) == 200
    assert long_snap.title == "A" * 200

    # 7. Delete snapshot
    resp_del = client.post(f"/frameworks/history/{snap.id}/delete/")
    assert resp_del.status_code == 302
    assert FrameworkSnapshot.objects.filter(id=snap.id).count() == 0

    # 7. Comparison diff engine edge cases (removed/added domain, whys, decisions)
    from frameworks.comparison import compare_framework_states

    state_old = {
        "domains": [
            {
                "id": 1,
                "name": "Same Title Domain",
                "description": "Desc Old",
                "whys": [
                    {"id": 10, "title": "Stay healthy", "description": "Old Why Desc"}
                ],
                "objectives": [
                    {
                        "id": 100,
                        "title": "Dual Objective",
                        "status": "ACTIVE",
                        "description": "Old Obj Desc",
                    }
                ],
                "goals": [
                    {
                        "id": 1000,
                        "title": "Dual Goal",
                        "status": "ACTIVE",
                        "description": "Old Goal Desc",
                    }
                ],
            },
            {
                "id": 2,
                "name": "Old Domain",
                "whys": [{"id": 20, "title": "Stay healthy"}],
                "objectives": [{"id": 200, "title": "Dual Objective", "status": "ACTIVE"}],
                "goals": [{"id": 2000, "title": "Dual Goal", "status": "ACTIVE"}],
            },
        ],
        "decisions": [
            {
                "id": 500,
                "title": "Dec A",
                "status": "EXPLORING",
                "proposal_description": "Old Proposal",
            }
        ],
    }
    state_new = {
        "domains": [
            {
                "id": 1,
                "name": "Same Title Domain",
                "description": "Desc New",
                "whys": [
                    {"id": 10, "title": "Stay healthy", "description": "New Why Desc"}
                ],
                "objectives": [
                    {
                        "id": 100,
                        "title": "Dual Objective",
                        "status": "COMPLETED",
                        "description": "New Obj Desc",
                    }
                ],
                "goals": [
                    {
                        "id": 1000,
                        "title": "Dual Goal",
                        "status": "COMPLETED",
                        "description": "New Goal Desc",
                    }
                ],
            },
            {
                "id": 3,
                "name": "New Domain",
                "whys": [{"id": 30, "title": "New Why"}],
                "objectives": [{"id": 300, "title": "New Obj", "status": "ACTIVE"}],
                "goals": [{"id": 3000, "title": "New Goal", "status": "ACTIVE"}],
            },
        ],
        "decisions": [
            {
                "id": 500,
                "title": "Dec A",
                "status": "DECIDED",
                "proposal_description": "New Proposal",
            },
            {"id": 501, "title": "Dec B", "status": "EXPLORING"},
        ],
    }
    diff_edge = compare_framework_states(state_old, state_new)
    assert len(diff_edge["added_domains"]) == 1
    assert len(diff_edge["removed_domains"]) == 1
    assert len(diff_edge["modified_domains"]) == 1
    assert len(diff_edge["added_whys"]) == 1
    assert len(diff_edge["removed_whys"]) == 1
    assert len(diff_edge["modified_whys"]) == 1
    assert len(diff_edge["added_objectives"]) == 1
    assert len(diff_edge["removed_objectives"]) == 1
    assert len(diff_edge["status_changed_objectives"]) == 1
    assert len(diff_edge["modified_objectives"]) == 1
    assert len(diff_edge["added_goals"]) == 1
    assert len(diff_edge["removed_goals"]) == 1
    assert len(diff_edge["status_changed_goals"]) == 1
    assert len(diff_edge["modified_goals"]) == 1
    assert len(diff_edge["added_decisions"]) == 1
    assert len(diff_edge["status_changed_decisions"]) == 1
    assert len(diff_edge["modified_decisions"]) == 1

    # Test renamed items (matched by ID with changed title/name)
    state_id_matched_old = {
        "domains": [
            {
                "id": 1,
                "name": "Health",
                "whys": [{"id": 10, "title": "Old Why"}],
                "objectives": [{"id": 100, "title": "Old Obj", "status": "ACTIVE"}],
                "goals": [{"id": 1000, "title": "Old Goal", "status": "ACTIVE"}],
            }
        ],
        "decisions": [{"id": 500, "title": "Old Dec", "status": "EXPLORING"}],
    }
    state_id_matched_new = {
        "domains": [
            {
                "id": 1,
                "name": "Wellbeing",
                "whys": [{"id": 10, "title": "New Why"}],
                "objectives": [{"id": 100, "title": "New Obj", "status": "ACTIVE"}],
                "goals": [{"id": 1000, "title": "New Goal", "status": "ACTIVE"}],
            }
        ],
        "decisions": [{"id": 500, "title": "New Dec", "status": "EXPLORING"}],
    }
    diff_renamed = compare_framework_states(state_id_matched_old, state_id_matched_new)
    assert len(diff_renamed["modified_domains"]) == 1
    assert diff_renamed["modified_domains"][0]["name"] == "Wellbeing"
    assert diff_renamed["modified_domains"][0]["old_name"] == "Health"
    assert len(diff_renamed["modified_whys"]) == 1
    assert diff_renamed["modified_whys"][0]["title"] == "New Why"
    assert diff_renamed["modified_whys"][0]["old_title"] == "Old Why"
    assert "old_domain" not in diff_renamed["modified_whys"][0]
    assert len(diff_renamed["modified_objectives"]) == 1
    assert diff_renamed["modified_objectives"][0]["title"] == "New Obj"
    assert diff_renamed["modified_objectives"][0]["old_title"] == "Old Obj"
    assert "old_domain" not in diff_renamed["modified_objectives"][0]
    assert len(diff_renamed["modified_goals"]) == 1
    assert diff_renamed["modified_goals"][0]["title"] == "New Goal"
    assert diff_renamed["modified_goals"][0]["old_title"] == "Old Goal"
    assert "old_domain" not in diff_renamed["modified_goals"][0]
    assert len(diff_renamed["modified_decisions"]) == 1
    assert diff_renamed["modified_decisions"][0]["title"] == "New Dec"
    assert diff_renamed["modified_decisions"][0]["old_title"] == "Old Dec"

    # Test that renaming a domain WITHOUT changing child items does not flag children as modified
    state_domain_rename_only_old = {
        "domains": [
            {
                "id": 1,
                "name": "Health",
                "whys": [{"id": 10, "title": "Maintain Fitness"}],
                "objectives": [{"id": 100, "title": "Run 5k", "status": "ACTIVE"}],
                "goals": [{"id": 1000, "title": "Morning run", "status": "ACTIVE"}],
            }
        ],
        "decisions": [],
    }
    state_domain_rename_only_new = {
        "domains": [
            {
                "id": 1,
                "name": "Wellbeing",
                "whys": [{"id": 10, "title": "Maintain Fitness"}],
                "objectives": [{"id": 100, "title": "Run 5k", "status": "ACTIVE"}],
                "goals": [{"id": 1000, "title": "Morning run", "status": "ACTIVE"}],
            }
        ],
        "decisions": [],
    }
    diff_dom_only = compare_framework_states(
        state_domain_rename_only_old, state_domain_rename_only_new
    )
    assert len(diff_dom_only["modified_domains"]) == 1
    assert diff_dom_only["modified_domains"][0]["name"] == "Wellbeing"
    assert diff_dom_only["modified_domains"][0]["old_name"] == "Health"
    assert len(diff_dom_only["modified_whys"]) == 0
    assert len(diff_dom_only["modified_objectives"]) == 0
    assert len(diff_dom_only["modified_goals"]) == 0

    # Test domain reassignments detection across domains
    state_domain_a = {
        "domains": [
            {
                "id": 1,
                "name": "Domain A",
                "whys": [{"id": 10, "title": "Moveable Why"}],
                "objectives": [{"id": 20, "title": "Moveable Obj"}],
                "goals": [{"id": 30, "title": "Moveable Goal"}],
            },
            {"id": 2, "name": "Domain B", "whys": [], "objectives": [], "goals": []},
        ],
        "decisions": [],
    }
    state_domain_b = {
        "domains": [
            {"id": 1, "name": "Domain A", "whys": [], "objectives": [], "goals": []},
            {
                "id": 2,
                "name": "Domain B",
                "whys": [{"id": 10, "title": "Moveable Why"}],
                "objectives": [{"id": 20, "title": "Moveable Obj"}],
                "goals": [{"id": 30, "title": "Moveable Goal"}],
            },
        ],
        "decisions": [],
    }
    diff_domain_move = compare_framework_states(state_domain_a, state_domain_b)
    assert len(diff_domain_move["modified_whys"]) == 1
    assert diff_domain_move["modified_whys"][0]["old_domain"] == "Domain A"
    assert diff_domain_move["modified_whys"][0]["new_domain"] == "Domain B"
    assert len(diff_domain_move["modified_objectives"]) == 1
    assert diff_domain_move["modified_objectives"][0]["old_domain"] == "Domain A"
    assert diff_domain_move["modified_objectives"][0]["new_domain"] == "Domain B"
    assert len(diff_domain_move["modified_goals"]) == 1
    assert diff_domain_move["modified_goals"][0]["old_domain"] == "Domain A"
    assert diff_domain_move["modified_goals"][0]["new_domain"] == "Domain B"

    # Malformed snapshot payload validation in vault restore
    from accounts.vault import restore_user_data_from_dict

    with pytest.raises(
        ValueError, match="Snapshot snapshot_data domains must be a list"
    ):
        restore_user_data_from_dict(
            new_user,
            {
                "frameworks": [
                    {
                        "name": "F",
                        "snapshots": [
                            {"title": "S", "snapshot_data": {"domains": "not-a-list"}}
                        ],
                    }
                ]
            },
        )

    with pytest.raises(
        ValueError, match="Snapshot snapshot_data decisions must be a list"
    ):
        restore_user_data_from_dict(
            new_user,
            {
                "frameworks": [
                    {
                        "name": "F",
                        "snapshots": [
                            {
                                "title": "S",
                                "snapshot_data": {"decisions": "not-a-list"},
                            }
                        ],
                    }
                ]
            },
        )


def test_healthz_endpoint(db, client):
    from django.db import DatabaseError

    resp = client.get("/healthz/")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    # POST is not allowed on healthz
    assert client.post("/healthz/").status_code == 405

    # Database error returns 503 without leaking internal details
    with patch("config.views.connection.cursor", side_effect=DatabaseError("db unavailable")):
        err_resp = client.get("/healthz/")
    assert err_resp.status_code == 503
    assert err_resp.json() == {"status": "error"}


def test_container_settings_csrf_and_whitenoise(monkeypatch):
    import importlib

    import config.settings

    monkeypatch.setenv(
        "CSRF_TRUSTED_ORIGINS",
        "https://priorities.example.com, https://demo.example.com ",
    )
    importlib.reload(config.settings)
    assert config.settings.CSRF_TRUSTED_ORIGINS == [
        "https://priorities.example.com",
        "https://demo.example.com",
    ]
    assert "whitenoise.middleware.WhiteNoiseMiddleware" in config.settings.MIDDLEWARE
    assert (
        config.settings.STORAGES["staticfiles"]["BACKEND"]
        == "whitenoise.storage.CompressedStaticFilesStorage"
    )

    # Restore default settings
    monkeypatch.delenv("CSRF_TRUSTED_ORIGINS", raising=False)
    importlib.reload(config.settings)


def test_docker_healthcheck_probe_resolution(monkeypatch, tmp_path):
    import http.client

    from docker.healthcheck import (
        _detect_gunicorn_bind,
        _extract_bind_from_cmdline,
        main,
        resolve_probe_url,
    )

    assert (
        _extract_bind_from_cmdline(
            ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:9000"]
        )
        == "0.0.0.0:9000"
    )
    assert (
        _extract_bind_from_cmdline(
            ["/opt/venv/bin/python", "/opt/venv/bin/gunicorn", "--bind=127.0.0.1:8080"]
        )
        == "127.0.0.1:8080"
    )
    assert _extract_bind_from_cmdline(["gunicorn", "-b", "[::]:8443"]) == "[::]:8443"
    assert _extract_bind_from_cmdline(["gunicorn", "-b127.0.0.1:8001"]) == "127.0.0.1:8001"
    assert _extract_bind_from_cmdline(["gunicorn", "config.wsgi:application"]) is None
    assert _extract_bind_from_cmdline(["python", "manage.py", "runserver"]) is None

    # Mock /proc inspection
    (tmp_path / "non_pid").mkdir()
    (tmp_path / "101").mkdir()
    (tmp_path / "101" / "cmdline").write_bytes(b"python\x00manage.py\x00runserver\x00")
    (tmp_path / "202").mkdir()
    (tmp_path / "202" / "cmdline").write_bytes(
        b"gunicorn\x00config.wsgi:application\x00--bind\x000.0.0.0:9100\x00"
    )
    assert _detect_gunicorn_bind(tmp_path) == "0.0.0.0:9100"
    assert _detect_gunicorn_bind(tmp_path / "missing") is None

    # Wildcards in ALLOWED_HOSTS are skipped when selecting Host header
    monkeypatch.setenv("ALLOWED_HOSTS", "0.0.0.0,priorities.example.com")
    monkeypatch.delenv("HEALTHCHECK_URL", raising=False)
    with patch("docker.healthcheck._detect_gunicorn_bind", return_value="0.0.0.0:9000"):
        url, host_hdr = resolve_probe_url()
    assert url == "http://127.0.0.1:9000/healthz/"
    assert host_hdr == "priorities.example.com"

    # Falls back to 127.0.0.1 only when no non-wildcard host remains
    monkeypatch.setenv("ALLOWED_HOSTS", "0.0.0.0,::,*")
    with patch("docker.healthcheck._detect_gunicorn_bind", return_value="[::]:8088"):
        url_v6, host_hdr_v6 = resolve_probe_url()
    assert url_v6 == "http://[::1]:8088/healthz/"
    assert host_hdr_v6 == "127.0.0.1"

    # Specific loopback and unix socket binds
    monkeypatch.setenv("ALLOWED_HOSTS", "priorities.example.com")
    monkeypatch.setenv("GUNICORN_BIND", "127.0.0.2:8088")
    with patch("docker.healthcheck._detect_gunicorn_bind", return_value=None):
        url2, host_hdr2 = resolve_probe_url()
    assert url2 == "http://127.0.0.2:8088/healthz/"
    assert host_hdr2 == "priorities.example.com"

    monkeypatch.setenv("GUNICORN_BIND", "unix:/tmp/gunicorn.sock")
    with patch("docker.healthcheck._detect_gunicorn_bind", return_value=None):
        url_unix, _ = resolve_probe_url()
    assert url_unix == "unix:/tmp/gunicorn.sock"

    # HEALTHCHECK_URL validation (http/https only)
    monkeypatch.setenv("HEALTHCHECK_URL", "http://127.0.0.1:9500/healthz/")
    url3, _ = resolve_probe_url()
    assert url3 == "http://127.0.0.1:9500/healthz/"

    monkeypatch.setenv("HEALTHCHECK_URL", "file:///etc/passwd")
    with pytest.raises(ValueError, match="must use http:// or https://"):
        resolve_probe_url()

    # main() execution paths (200 ok and non-200 failure)
    monkeypatch.setenv("HEALTHCHECK_URL", "http://127.0.0.1:8000/healthz/")
    mock_conn = MagicMock()
    mock_resp = MagicMock(status=200)
    mock_conn.getresponse.return_value = mock_resp
    with patch.object(http.client, "HTTPConnection", return_value=mock_conn):
        main()
    mock_conn.request.assert_called_once_with(
        "GET", "/healthz/", headers={"Host": "priorities.example.com"}
    )
    mock_conn.close.assert_called_once()

    mock_conn_err = MagicMock()
    mock_conn_err.getresponse.return_value = MagicMock(status=503)
    with patch.object(http.client, "HTTPConnection", return_value=mock_conn_err):
        with pytest.raises(SystemExit):
            main()


def test_settings_empty_numeric_env_and_log_level(monkeypatch):
    import importlib

    import config.settings

    monkeypatch.setenv("DATABASE_ENGINE", "mysql")
    monkeypatch.setenv("DB_PORT", "")
    monkeypatch.setenv("DB_CONN_MAX_AGE", "")
    monkeypatch.setenv("EMAIL_PORT", "")
    monkeypatch.setenv("DJANGO_LOG_LEVEL", "")
    importlib.reload(config.settings)
    assert config.settings.DATABASES["default"]["PORT"] == "3306"
    assert config.settings.DATABASES["default"]["CONN_MAX_AGE"] == 60
    assert config.settings.EMAIL_PORT == 25
    assert config.settings.DJANGO_LOG_LEVEL == "INFO"

    for key in ("DATABASE_ENGINE", "DB_PORT", "DB_CONN_MAX_AGE", "EMAIL_PORT", "DJANGO_LOG_LEVEL"):
        monkeypatch.delenv(key, raising=False)
    importlib.reload(config.settings)


