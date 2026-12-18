import pytest

from cloud_browser_worker import (
    WorkerError,
    build_search_url,
    is_allowed_browser_url,
    parse_product_card,
    validate_search_query,
)


def test_search_query_is_validated_and_encoded():
    query = validate_search_query({"query": "body spray under ₹1000"})
    assert query == "body spray under ₹1000"
    assert build_search_url(query).startswith("https://www.flipkart.com/search?q=")
    assert "www.flipkart.com" in build_search_url(query)


@pytest.mark.parametrize("arguments", [None, {}, {"query": ""}, {"query": "x" * 201}, {"query": "hello\nworld"}])
def test_rejects_invalid_search_arguments(arguments):
    with pytest.raises(WorkerError):
        validate_search_query(arguments)


def test_extracts_only_grounded_public_product_fields():
    product = parse_product_card(
        "4.2 ★ 1,234 Ratings ₹799",
        "Example Body Spray 150 ml",
        "https://www.flipkart.com/example/p/itm123",
    )
    assert product == {
        "name": "Example Body Spray 150 ml",
        "price": "₹799",
        "rating": "4.2",
        "reviews": "1,234",
        "url": "https://www.flipkart.com/example/p/itm123",
    }


def test_does_not_return_links_to_untrusted_hosts():
    product = parse_product_card(
        "₹799",
        "Example Body Spray",
        "https://attacker.example/redirect",
    )
    assert product["url"] is None


def test_requires_name_and_price_to_accept_a_product():
    assert parse_product_card("₹799", "", None) is None
    assert parse_product_card("No listed price", "Example Body Spray", None) is None


def test_browser_network_allowlist_blocks_untrusted_origins():
    assert is_allowed_browser_url("https://www.flipkart.com/search?q=soap")
    assert is_allowed_browser_url("https://static-assets-web.flixcart.com/example.js")
    assert not is_allowed_browser_url("https://attacker.example/")
    assert not is_allowed_browser_url("http://www.flipkart.com/")
    assert not is_allowed_browser_url("https://flipkart.com.attacker.example/")


def test_cloud_browser_worker_keeps_account_session_in_authorization_header():
    from cloud_browser_worker import VosiCloudBrowserWorker

    worker = VosiCloudBrowserWorker(
        "https://api.example.com",
        "worker-secret",
        "browser-worker-1",
        account_token="account-session-secret",
    )
    assert worker.session.headers["Authorization"] == "Bearer worker-secret"
    assert worker.session.headers["X-VOSI-Account-Token"] == "account-session-secret"
    worker.session.close()


@pytest.mark.parametrize("fail_search", [False, True])
def test_cloud_browser_worker_submits_the_claim_attempt_with_every_result(monkeypatch, fail_search):
    from cloud_browser_worker import VosiCloudBrowserWorker

    worker = VosiCloudBrowserWorker("https://api.example.com", "token", "browser-worker-1")
    posted = []
    monkeypatch.setattr(worker, "_heartbeat_loop", lambda *args: None)
    monkeypatch.setattr(worker, "_post", lambda path, payload, timeout=20: posted.append((path, payload)) or {})
    if fail_search:
        def execute_search(query, lease_seconds):
            raise WorkerError("simulated search failure")
    else:
        def execute_search(query, lease_seconds):
            return {"product_count": 1, "products": [{"name": "Soap"}]}
    monkeypatch.setattr(worker, "_execute_search", execute_search)

    worker.process_claim({
        "task": {"task_id": "task-claim-fence"},
        "step": {
            "step_id": "step-search",
            "attempt_count": 3,
            "capability": "browser.search_products",
            "arguments": {"query": "soap"},
        },
        "lease_seconds": 30,
    })

    assert len(posted) == 1
    assert posted[0][0] == "/cloud-worker/task-claim-fence/steps/step-search/result"
    assert posted[0][1]["claim_attempt"] == 3
    assert posted[0][1]["success"] is (not fail_search)
    worker.session.close()
