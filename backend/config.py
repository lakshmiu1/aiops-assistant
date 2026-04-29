from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # vlogs MCP server
    vlogs_url: str = ""
    vlogs_token: str = ""

    # vcpc-global-select MCP server
    vcpc_url: str = ""
    vcpc_token: str = ""
    vcpc_tenant: str = "1000"

    # LLM inference
    llm_base_url: str = "http://localhost:8080/v1"
    llm_api_key: str = "dummy"
    llm_model: str = "default"
    llm_max_tokens: int = 4096
    llm_temperature: float = 0.1
    llm_rpm: int = 50        # requests per minute
    llm_tpm: int = 250000    # tokens per minute

    # CORS
    cors_origins: List[str] = ["http://localhost:5173"]



settings = Settings()
