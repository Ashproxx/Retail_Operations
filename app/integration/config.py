from pathlib import Path
from typing import Literal
from pydantic import Field, SecretStr
from app.core.config import Settings

class RuntimeSettings(Settings):
    schema_mode: Literal['legacy', 'migrated'] = 'legacy'
    database_url: SecretStr = SecretStr('sqlite+pysqlite:///./retailops.db')
    state_dir: Path = Path('.retailops')
    grants_file: Path | None = None
    integrity_key: SecretStr | None = None
    embedding_model_path: Path | None = None
    embedding_identity: str = ''
    ollama_url: str = 'http://localhost:11434'
    ollama_model: str = ''
    llm_timeout_seconds: float = Field(default=20,gt=0,le=120)

    email_login: bool = False
    password_login: bool = False
    auth_database_url: SecretStr | None = None
    auth_rate_limit_url: SecretStr | None = None
    auth_key: SecretStr | None = None
    auth_origin: str = 'https://localhost'
    auth_allow_local_http: bool = False
    business_database: Path | None = None
    candidate_database: Path | None = None
    candidate_sha256: str = ''
    candidate_private_key: SecretStr | None = None
    candidate_knowledge_dir: Path | None = None
    candidate_inbox_database: Path | None = None
    candidate_client_grants: dict[str, list[str]] = Field(default_factory=dict)
    supervisor_provider: Literal['rules', 'ollama'] = 'rules'
    supervisor_tool_timeout: float = Field(default=15, gt=0, le=120)
    supervisor_cache_seconds: float = Field(default=30, ge=0, le=300)
    smtp_host: str = ''
    smtp_port: int = 587
    smtp_username: str = ''
    smtp_password: SecretStr | None = None
    smtp_sender: str = ''
