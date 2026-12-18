from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str

    admin_username: str
    admin_password: str

    # Segredo para firmar a cookie de sesión do CRM (por defecto derívase das credenciais admin)
    session_secret: str | None = None
    session_ttl_hours: int = 12

    cors_origins: str = ""
    max_upload_mb: int = 15
    # Límite de intentos de login fallidos por IP
    login_max_attempts: int = 5
    login_lockout_minutes: int = 15
    reservation_slot_capacity: int = 3

    admin_email: str | None = None
    mail_from: str | None = None

    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = True

    class Config:
        env_file = ".env"
        case_sensitive = False


settings = Settings()
