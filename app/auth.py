import hmac

from fastapi import Request
from fastapi.responses import RedirectResponse

from app.config import get_settings


class LoginRequired(Exception):
    pass


def check_credentials(username: str, password: str) -> bool:
    s = get_settings()
    ok_user = hmac.compare_digest(username.encode(), s.admin_username.encode())
    ok_pass = hmac.compare_digest(password.encode(), s.admin_password.encode())
    return ok_user and ok_pass


def require_admin(request: Request) -> str:
    user = request.session.get("admin")
    if not user:
        raise LoginRequired()
    return user


def login_redirect(request: Request, exc: LoginRequired):
    return RedirectResponse(f"/admin/login?next={request.url.path}", status_code=303)
