"""Application configuration"""

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional


class Settings(BaseSettings):
    """Application settings"""

    # Dropbox Configuration
    dropbox_access_token: Optional[SecretStr] = None
    dropbox_refresh_token: Optional[SecretStr] = None
    dropbox_app_key: Optional[SecretStr] = None
    dropbox_app_secret: Optional[SecretStr] = None

    # Storage mode: "dropbox" or "local"
    storage_mode: str = "dropbox"
    local_root: Optional[str] = None

    # Database
    database_url: str = "sqlite:///./dbxclean.db"

    # Server Configuration
    host: str = "127.0.0.1"
    port: int = 8000
    debug: bool = True

    # Analysis Configuration
    perceptual_hash_size: int = 8
    similarity_threshold: int = 5
    max_file_size_mb: int = 100
    cache_expiry_hours: int = 24

    # CORS
    cors_origins: list = ["http://localhost:3000", "http://localhost:5173"]

    model_config = SettingsConfigDict(
        env_file=".env", validate_assignment=True, hide_input_in_errors=True
    )

    @field_validator("storage_mode")
    @classmethod
    def validate_storage_mode(cls, value: str) -> str:
        """Reject typos instead of using a different storage backend."""
        mode = value.strip().lower()
        if mode not in {"local", "dropbox"}:
            raise ValueError("STORAGE_MODE must be local or dropbox")
        return mode

    def dropbox_credentials(self, access_token: Optional[str] = None) -> dict[str, str]:
        """Validate only when Dropbox is selected. Never mix two grants."""
        def value(field: Optional[SecretStr]) -> str:
            return field.get_secret_value().strip() if field else ""

        def require(name: str, token: str) -> str:
            if not token or token.startswith("your_") or any(c.isspace() for c in token):
                raise ValueError(f"Set a valid {name} in the backend configuration")
            return token

        refresh = value(self.dropbox_refresh_token)
        if access_token is None and refresh:
            credentials = {
                "oauth2_refresh_token": require("DROPBOX_REFRESH_TOKEN", refresh),
                "app_key": require("DROPBOX_APP_KEY", value(self.dropbox_app_key)),
            }
            # Tokens authorized with PKCE do not need an app secret.
            secret = value(self.dropbox_app_secret)
            if secret:
                credentials["app_secret"] = require("DROPBOX_APP_SECRET", secret)
            return credentials

        token = access_token.strip() if access_token is not None else value(self.dropbox_access_token)
        if not token:
            raise ValueError("Set DROPBOX_ACCESS_TOKEN or both DROPBOX_REFRESH_TOKEN and DROPBOX_APP_KEY")
        return {"oauth2_access_token": require("DROPBOX_ACCESS_TOKEN", token)}


settings = Settings()
