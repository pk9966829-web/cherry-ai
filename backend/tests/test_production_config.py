import validate_production_config as config


def valid_environment():
    return {
        "VOSI_MULTI_TENANT": "true",
        "VOSI_API_IMAGE": "cherry-ai-api:v1.2.3",
        "VOSI_DOMAIN": "api.cherry.example.net",
        "VOSI_PUBLIC_API_URL": "https://api.cherry.example.net",
        "VOSI_AGENT_TOKEN": "A" * 48,
        "VOSI_IDENTITY_CHALLENGE_SECRET": "B" * 48,
        "OPENAI_API_KEY": "sk-live-provider-key",
        "OPENAI_BASE_URL": "https://api.openai.com/v1",
        "VOSI_MODEL": "gpt-6",
        "VOSI_SMTP_HOST": "smtp.mailhost.net",
        "VOSI_SMTP_PORT": "587",
        "VOSI_SMTP_USERNAME": "mailer",
        "VOSI_SMTP_PASSWORD": "mail-password-value",
        "VOSI_SMTP_FROM": "no-reply@cherry.example.net",
        "VOSI_CORS_ORIGINS": "https://app.cherry.example.net,tauri://localhost",
    }


def test_valid_production_environment_passes_without_mutating_values():
    env = valid_environment()
    before = dict(env)
    assert config.validate_environment(env) == []
    assert env == before


def test_missing_and_placeholder_secrets_are_rejected_without_echoing_them():
    env = valid_environment()
    env["VOSI_AGENT_TOKEN"] = "replace_with_a_long_random_secret"
    errors = config.validate_environment(env)
    assert any("VOSI_AGENT_TOKEN" in error for error in errors)
    assert all("replace_with_a_long_random_secret" not in error for error in errors)


def test_public_api_origin_must_be_https_and_match_deployment_domain():
    env = valid_environment()
    env["VOSI_PUBLIC_API_URL"] = "http://other.example.net"
    errors = config.validate_environment(env)
    assert any("VOSI_PUBLIC_API_URL" in error for error in errors)


def test_wildcard_and_insecure_browser_origins_are_rejected():
    env = valid_environment()
    env["VOSI_CORS_ORIGINS"] = "*,http://app.cherry.example.net"
    errors = config.validate_environment(env)
    assert any("VOSI_CORS_ORIGINS" in error for error in errors)


def test_production_requires_multi_tenant_mode_and_distinct_secrets():
    env = valid_environment()
    env["VOSI_MULTI_TENANT"] = "false"
    env["VOSI_IDENTITY_CHALLENGE_SECRET"] = env["VOSI_AGENT_TOKEN"]
    errors = config.validate_environment(env)
    assert any("VOSI_MULTI_TENANT" in error for error in errors)
    assert any("different secrets" in error for error in errors)


def test_invalid_smtp_port_and_insecure_provider_url_are_rejected():
    env = valid_environment()
    env["VOSI_SMTP_PORT"] = "70000"
    env["OPENAI_BASE_URL"] = "http://api.openai.com/v1"
    errors = config.validate_environment(env)
    assert any("VOSI_SMTP_PORT" in error for error in errors)
    assert any("OPENAI_BASE_URL" in error for error in errors)


def test_domain_rejects_scheme_port_and_localhost():
    for domain in ("https://api.example.net", "api.example.net:8443", "localhost"):
        env = valid_environment()
        env["VOSI_DOMAIN"] = domain
        assert any("VOSI_DOMAIN" in error for error in config.validate_environment(env))


def test_preflight_environment_reads_dotenv_and_process_values_override(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "VOSI_DOMAIN=api.from-file.example.net\n"
        "VOSI_AGENT_TOKEN=file-token-value\n",
        encoding="utf-8",
    )
    loaded = config.load_preflight_environment(
        {"VOSI_DOMAIN": "api.from-process.example.net", "VOSI_IDENTITY_CHALLENGE_SECRET": "process-secret"},
        env_file,
    )
    assert loaded["VOSI_DOMAIN"] == "api.from-process.example.net"
    assert loaded["VOSI_AGENT_TOKEN"] == "file-token-value"
    assert loaded["VOSI_IDENTITY_CHALLENGE_SECRET"] == "process-secret"



def test_production_image_requires_explicit_non_mutable_release_tag():
    env = valid_environment()
    assert config.validate_environment(env) == []
    for image in ("cherry-ai-api:latest", "cherry-ai-api:local", "cherry-ai-api", "replace_with_image:tag"):
        env["VOSI_API_IMAGE"] = image
        assert any("VOSI_API_IMAGE" in error for error in config.validate_environment(env))



def test_optional_cloud_worker_requires_dedicated_strong_credentials_when_enabled():
    env = valid_environment()
    # Leaving the optional worker credential unset keeps the worker API disabled.
    assert config.validate_environment(env) == []

    env["VOSI_CLOUD_WORKER_TOKEN"] = "W" * 48
    errors = config.validate_environment(env)
    assert any("VOSI_CLOUD_WORKER_ACCOUNT_TOKEN" in error for error in errors)

    env["VOSI_CLOUD_WORKER_ACCOUNT_TOKEN"] = "S" * 48
    assert config.validate_environment(env) == []


def test_optional_cloud_worker_rejects_placeholder_and_reused_credentials():
    env = valid_environment()
    env["VOSI_CLOUD_WORKER_TOKEN"] = "replace_with_a_separate_worker_secret"
    env["VOSI_CLOUD_WORKER_ACCOUNT_TOKEN"] = "account-session-token-value-long-enough"
    errors = config.validate_environment(env)
    assert any("VOSI_CLOUD_WORKER_TOKEN" in error for error in errors)

    env["VOSI_CLOUD_WORKER_TOKEN"] = env["VOSI_AGENT_TOKEN"]
    errors = config.validate_environment(env)
    assert any("different from the API and identity secrets" in error for error in errors)



def test_cloud_worker_account_session_cannot_reuse_worker_or_api_secret():
    env = valid_environment()
    env["VOSI_CLOUD_WORKER_TOKEN"] = "W" * 48
    env["VOSI_CLOUD_WORKER_ACCOUNT_TOKEN"] = env["VOSI_CLOUD_WORKER_TOKEN"]
    errors = config.validate_environment(env)
    assert any("different from every API, identity, and worker secret" in error for error in errors)
