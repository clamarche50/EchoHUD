from time import monotonic
from urllib.parse import urlsplit

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_ollama import ChatOllama

from echo_backend.config import Agent


def endpoint(config: Agent, *, private_content: bool = False) -> str:
    base = config.ollama_base_url.rstrip("/")
    url = urlsplit(base)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("Configure an HTTP(S) Ollama endpoint without credentials.")
    if url.hostname not in {"localhost", "127.0.0.1", "::1"} and (
        private_content or not config.allow_remote_inference
    ):
        raise ValueError("This operation requires a loopback Ollama server.")
    return base


def ollama(config: Agent, *, thinking: bool = False) -> BaseChatModel:
    return ChatOllama(
        reasoning=thinking,
        model=config.llm_model,
        base_url=endpoint(config),
        temperature=config.temperature,
        client_kwargs={"trust_env": False},
    )


_features: dict[tuple[str, str], tuple[float, frozenset[str]]] = {}


async def model_features(config: Agent) -> frozenset[str] | None:
    key = (endpoint(config), config.llm_model)
    now = monotonic()
    if key in _features and now < _features[key][0]:
        return _features[key][1]
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            response = await client.post(key[0] + "/api/show", json={"model": key[1]})
            values = response.raise_for_status().json().get("capabilities")
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        return None
    features = frozenset(values)
    if len(_features) >= 16:
        _features.clear()
    _features[key] = (now + 60, features)
    return features
