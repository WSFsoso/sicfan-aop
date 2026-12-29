from pydantic import SecretStr

from hub.config import get_settings


def test_metrics_disabled_without_token(client, make_user):
    make_user()
    assert client.get("/metrics").status_code == 404


def test_metrics_require_bearer_token_and_render_counts(client, make_user, monkeypatch):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    settings = get_settings()
    token = "metrics-token-0123456789abcdef"
    monkeypatch.setattr(settings, "metrics_token", SecretStr(token))

    assert client.get("/metrics").status_code == 401
    assert (
        client.get("/metrics", headers={"Authorization": "Bearer wrong-token"}).status_code
        == 401
    )
    assert client.get("/readyz").status_code == 200

    ok = client.get("/metrics", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("text/plain")
    body = ok.text
    assert "# TYPE aop_http_requests_total counter" in body
    assert 'aop_http_requests_total{service="hub",method="GET",status="200"}' in body
    assert "aop_http_request_duration_seconds_count" in body
    assert 'aop_users{status="admin"} 1' in body
    assert 'aop_users{status="member"} 1' in body
    assert "aop_dsh_instances" in body
    assert "aop_export_jobs" in body

    for _ in range(5):
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"username": "ghost", "password": "wrong-password"},
            ).status_code
            == 401
        )
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": "ghost", "password": "wrong-password"}
        ).status_code
        == 429
    )
    again = client.get("/metrics", headers={"Authorization": f"Bearer {token}"}).text
    assert 'aop_rate_limit_rejections_total{scope="login"} 1' in again
    assert 'status="429"' in again
