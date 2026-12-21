from pathlib import Path
from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    vision_platform_url: str = "http://localhost:8000"
    vision_platform_token: str = ""
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/3"
    celery_result_backend: str = "redis://localhost:6379/4"
    secret_key: str = "dev-secret-key"
    # VAPT: websites allowed to call the API from a browser, separated by commas.
    # Normal use is the app served by this backend (same site), so this only matters for local dev.
    cors_origins: str = "http://localhost:3000,http://localhost:3001,http://localhost:8000,http://127.0.0.1:8000"
    models_dir: Path = Path("./data/models")
    exports_dir: Path = Path("./data/exports")
    reference_images_dir: Path = Path("./data/reference_images")
    plants_file: Path = Path("./data/plants.json")
    
    # PostgreSQL Settings
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "password"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: str = "5432"
    POSTGRES_DB: str = "flutter_studio"
    
    @property
    def cors_origins_list(self) -> list:
        text = self.cors_origins.strip() or "http://localhost:3000"
        return [o.strip() for o in text.split(",") if o.strip()]

    @property
    def postgres_url(self) -> str:
        return f"postgresql://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
        "protected_namespaces": ("settings_",),
    }


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
