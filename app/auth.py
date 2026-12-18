import base64
import binascii
import secrets

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.maintenance import has_admin_session
from app.ratelimit import ensure_not_locked, limiter
from app.settings import settings


class Utf8HTTPBasic(HTTPBasic):
    """HTTPBasic que acepta usuario/contrasinal con caracteres non ASCII (ñ, €, tiles...).

    O HTTPBasic de FastAPI decodifica as credenciais como ASCII e rexeita
    calquera contrasinal con eses caracteres.
    """

    async def __call__(self, request: Request) -> HTTPBasicCredentials | None:  # type: ignore[override]
        header = request.headers.get("authorization", "")
        scheme, _, param = header.partition(" ")
        if scheme.lower() != "basic" or not param:
            return None
        try:
            raw = base64.b64decode(param.strip(), validate=True)
        except (ValueError, binascii.Error):
            return None
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            decoded = raw.decode("latin-1")
        username, sep, password = decoded.partition(":")
        if not sep:
            return None
        return HTTPBasicCredentials(username=username, password=password)


security = Utf8HTTPBasic(auto_error=False)


def check_credentials(username: str, password: str) -> bool:
    correct_username = secrets.compare_digest(username.encode(), settings.admin_username.encode())
    correct_password = secrets.compare_digest(password.encode(), settings.admin_password.encode())
    return correct_username and correct_password


def require_admin(request: Request, credentials: HTTPBasicCredentials | None = Depends(security)):
    """Acepta Basic Auth ou a cookie de sesión do CRM.

    A cookie só se acepta xunto coa cabeceira ``X-Requested-With`` (que un
    formulario doutro sitio non pode enviar) como protección contra CSRF.
    """
    if credentials is not None:
        ip = ensure_not_locked(request)
        if check_credentials(credentials.username, credentials.password):
            limiter.success(ip)
            return credentials.username
        limiter.failure(ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Basic"},
        )

    if request.headers.get("x-requested-with") and has_admin_session(request):
        return settings.admin_username

    # Sen cabeceira WWW-Authenticate para que o navegador non abra o diálogo nativo.
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
