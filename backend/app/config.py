from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    app_name: str = "美欧青年政治动态监测"
    api_version: str = "0.1.0"
    database_url: str = f"sqlite+aiosqlite:///{BASE_DIR / 'data' / 'youth_politics.db'}"
    auto_seed: bool = False
    auto_create_tables: bool = False
    raw_data_dir: str = str(BASE_DIR / "data" / "raw")
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


settings = Settings()
