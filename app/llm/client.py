"""Validated local structured output; no hosted fallback or tool execution."""

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel

from app.integration.llm import OllamaProvider


@dataclass(frozen=True)
class ModelReply:
    value: BaseModel
    input_tokens: int | None = None
    output_tokens: int | None = None
    model_name: str | None = None


class Client(Protocol):
    async def structured(self, schema: type[BaseModel], *, system: str, message: str) -> ModelReply: ...


class LocalClient:
    def __init__(self, url: str, model: str, timeout: float = 20, transport=None) -> None:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}
            or parsed.username
            or parsed.password
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or not model.strip()
            or model.strip().lower().endswith((":cloud", "-cloud"))
        ):
            raise ValueError("Configure a local loopback model endpoint and an explicit model.")
        # Pin localhost to a literal address rather than resolving configurable DNS.
        host = "[::1]" if parsed.hostname == "::1" else "127.0.0.1"
        port = f":{parsed.port}" if parsed.port else ""
        self.provider = OllamaProvider(f"{parsed.scheme}://{host}{port}", model, timeout, transport)

    async def structured(self, schema: type[BaseModel], *, system: str, message: str) -> ModelReply:
        result = await self.provider.structured(system, message, schema.model_json_schema())
        value = schema.model_validate_json(result["message"]["content"])

        def count(name: str) -> int | None:
            value = result.get(name)
            return value if type(value) is int and value >= 0 else None

        return ModelReply(value, count("prompt_eval_count"), count("eval_count"), self.provider.model)
