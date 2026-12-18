"""JWT Bearer API Client for Streamlit Frontend (With Refresh Rotation, Opt-Out & Dedup Controls)."""
from typing import Any
import time
import httpx
from app.config import API_BASE_URL


class JWTAuthError(Exception):
    """Raised when the FastAPI backend rejects a missing, invalid, expired, or revoked JWT (HTTP 401)."""


class APIPermissionError(Exception):
    """Raised when the authenticated user's JWT lacks required role privileges (HTTP 403)."""


class APIRequestError(Exception):
    """Raised for 4xx/5xx validation or processing errors from FastAPI."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


_asgi_client = None
_live_skip_until = 0.0


def reset_asgi_client() -> None:
    global _asgi_client
    _asgi_client = None


def _get_asgi_client():
    global _asgi_client
    if _asgi_client is None:
        from fastapi.testclient import TestClient
        from app.api import app as fastapi_app

        _asgi_client = TestClient(fastapi_app)
    return _asgi_client


def _extract_error_detail(resp) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and "detail" in body:
            detail = body["detail"]
            if isinstance(detail, list):
                return "; ".join(str(d.get("msg", d)) for d in detail)
            return str(detail)
    except Exception:
        pass
    return f"Request failed (HTTP {resp.status_code})."


def _request(
    method: str,
    path: str,
    jwt_token: str | None = None,
    json_body: dict | None = None,
    params: dict | None = None,
    files: dict | None = None,
    timeout: float = 90.0,
) -> Any:
    global _live_skip_until
    headers = {"X-Client-Source": "UI"}
    if jwt_token:
        headers["Authorization"] = f"Bearer {jwt_token}"

    clean_params = {k: v for k, v in (params or {}).items() if v is not None}

    resp = None
    if time.monotonic() >= _live_skip_until:
        try:
            http_timeout = httpx.Timeout(timeout, connect=0.35)
            with httpx.Client(base_url=API_BASE_URL, timeout=http_timeout) as client:
                resp = client.request(
                    method=method,
                    url=path,
                    headers=headers,
                    json=json_body,
                    params=clean_params or None,
                    files=files,
                )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.NetworkError):
            _live_skip_until = time.monotonic() + 15.0
        except httpx.TimeoutException:
            raise APIRequestError(
                "The request timed out while processing. Please retry or test with a smaller file.",
                status_code=504,
            )

    if resp is None:
        asgi = _get_asgi_client()
        resp = asgi.request(
            method=method,
            url=path,
            headers=headers,
            json=json_body,
            params=clean_params or None,
            files=files,
        )

    if resp.status_code == 401:
        raise JWTAuthError(_extract_error_detail(resp))
    if resp.status_code == 403:
        raise APIPermissionError(_extract_error_detail(resp))
    if resp.status_code >= 400:
        raise APIRequestError(_extract_error_detail(resp), status_code=resp.status_code)

    return resp.json()


# ── 1. Authentication (Login, Signup, Email Verification, Refresh & Revocation) ──
def api_login(email: str, password: str) -> dict:
    return _request("POST", "/auth/login", json_body={"email": email, "password": password})


def api_signup(full_name: str, email: str, password: str, department: str = "") -> dict:
    return _request(
        "POST",
        "/auth/signup",
        json_body={"full_name": full_name, "email": email, "password": password, "department": department},
    )


def api_verify_email(email: str, code: str) -> dict:
    return _request("POST", "/auth/verify-email", json_body={"email": email, "code": code})


def api_resend_verification(email: str) -> dict:
    return _request("POST", "/auth/resend-verification", json_body={"email": email})


def api_refresh_session(refresh_token: str) -> dict:
    return _request("POST", "/auth/refresh", json_body={"refresh_token": refresh_token})


def api_validate_me(jwt_token: str) -> dict:
    """Validate Bearer JWT on every Streamlit page render and return verified user + exp."""
    data = _request("GET", "/auth/me", jwt_token=jwt_token)
    return data["user"]


def api_logout(jwt_token: str, refresh_token: str | None = None) -> dict:
    body = {"refresh_token": refresh_token} if refresh_token else None
    return _request("POST", "/auth/logout", jwt_token=jwt_token, json_body=body)


# ── 2. Dashboard (JWT Protected) ──
def api_get_dashboard_kpis(jwt_token: str) -> dict:
    return _request("GET", "/dashboard/kpis", jwt_token=jwt_token)


def api_get_dashboard_by_category(jwt_token: str) -> dict:
    return _request("GET", "/dashboard/by-category", jwt_token=jwt_token)


def api_get_recent_uploads(jwt_token: str, limit: int = 6) -> list[dict]:
    return _request("GET", "/dashboard/recent-uploads", jwt_token=jwt_token, params={"limit": limit})


# ── 3. File Upload & Ingestion Pipeline (JWT Protected) ──
def api_ingest_file(
    jwt_token: str,
    filename: str,
    file_bytes: bytes,
    allow_duplicate: bool = False,
    allow_gemini: bool = True,
) -> dict:
    return _request(
        "POST",
        "/uploads/ingest",
        jwt_token=jwt_token,
        params={"allow_duplicate": allow_duplicate, "allow_gemini": allow_gemini},
        files={"file": (filename, file_bytes)},
    )


# ── 4. Upload Batches (JWT Protected) ──
def api_list_batches(jwt_token: str, limit: int = 200, offset: int = 0) -> list[dict]:
    return _request("GET", "/batches", jwt_token=jwt_token, params={"limit": limit, "offset": offset})


def api_get_batch_activities(jwt_token: str, batch_id: int) -> list[dict]:
    return _request("GET", f"/batches/{batch_id}/activities", jwt_token=jwt_token)


def api_delete_batch(jwt_token: str, batch_id: int) -> dict:
    return _request("DELETE", f"/batches/{batch_id}", jwt_token=jwt_token)


# ── 5. Activities & Calculated Outcomes (JWT Protected) ──
def api_list_emissions(jwt_token: str, limit: int = 500, offset: int = 0) -> list[dict]:
    return _request("GET", "/emissions", jwt_token=jwt_token, params={"limit": limit, "offset": offset})


def api_list_outcomes(
    jwt_token: str,
    batch_id: int | None = None,
    only_calculated: bool = False,
    limit: int = 500,
    offset: int = 0,
) -> list[dict]:
    return _request(
        "GET",
        "/emissions/outcomes",
        jwt_token=jwt_token,
        params={"batch_id": batch_id, "only_calculated": only_calculated, "limit": limit, "offset": offset},
    )


def api_get_emission_detail(jwt_token: str, activity_id: int) -> dict:
    return _request("GET", f"/emissions/{activity_id}", jwt_token=jwt_token)


# ── 6. Review List (JWT Protected — Includes Unknown-Classified & Unmapped Rows) ──
def api_list_review_items(jwt_token: str, limit: int = 500) -> list[dict]:
    return _request("GET", "/review", jwt_token=jwt_token, params={"limit": limit})


def api_resolve_review_item(jwt_token: str, activity_id: int, factor_id: int, standard_value: float) -> dict:
    return _request(
        "POST",
        f"/review/{activity_id}/resolve",
        jwt_token=jwt_token,
        json_body={"factor_id": factor_id, "standard_value": standard_value},
    )


def api_delete_review_item(jwt_token: str, activity_id: int) -> dict:
    return _request("DELETE", f"/review/{activity_id}", jwt_token=jwt_token)


# ── 7. Emission Factors & Change Logs (JWT + Admin Role Guarded) ──
def api_list_factors(jwt_token: str, scope_category: int | None = None) -> list[dict]:
    return _request("GET", "/factors", jwt_token=jwt_token, params={"scope_category": scope_category})


def api_update_factor(jwt_token: str, factor_id: int, co2e_factor: float, reason: str) -> dict:
    return _request(
        "PUT",
        f"/factors/{factor_id}",
        jwt_token=jwt_token,
        json_body={"co2e_factor": co2e_factor, "reason": reason},
    )


def api_list_factor_logs(jwt_token: str) -> list[dict]:
    return _request("GET", "/factors/logs", jwt_token=jwt_token)


# ── 8. User Activity Logs (JWT Protected) ──
def api_list_user_logs(
    jwt_token: str,
    action_type: str | None = None,
    status: str | None = None,
    limit: int = 300,
) -> list[dict]:
    return _request(
        "GET",
        "/logs",
        jwt_token=jwt_token,
        params={"action_type": action_type, "status": status, "limit": limit},
    )


def api_log_ui_event(
    jwt_token: str,
    action_type: str,
    target_entity: str | None = None,
    target_id: str | None = None,
    details: str | None = None,
    status: str = "SUCCESS",
) -> dict:
    return _request(
        "POST",
        "/logs/event",
        jwt_token=jwt_token,
        json_body={
            "action_type": action_type,
            "status": status,
            "target_entity": target_entity,
            "target_id": target_id,
            "details": details,
        },
    )
