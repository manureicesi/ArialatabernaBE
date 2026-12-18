import secrets

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.maintenance import has_admin_session
from app.settings import settings


security = HTTPBasic(auto_error=False)


def check_credentials(username: str, password: str) -> bool:
    correct_username = secrets.compare_digest(username.encode(), settings.admin_username.encode())
    correct_password = secrets.compare_digest(password.encode(), settings.admin_password.encode())
    return correct_username and correct_password


def require_admin(request: Request, credentials: HTTPBasicCredentials | None = Depends(security)):
    """Acepta Basic Auth ou a cookie de sesión do CMR.

    A cookie só se acepta xunto coa cabeceira ``X-Requested-With`` (que un
    formulario doutro sitio non pode enviar) como protección contra CSRF.
    """
    if credentials is not None:
        if check_credentials(credentials.username, credentials.password):
            return credentials.username
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Basic"},
        )

    if request.headers.get("x-requested-with") and has_admin_session(request):
        return settings.admin_username

    # Sen cabeceira WWW-Authenticate para que o navegador non abra o diálogo nativo.
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
