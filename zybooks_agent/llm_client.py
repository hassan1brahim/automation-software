"""DeepSeek client — OpenAI-compatible API, just a different base_url."""
from openai import OpenAI

from .config import Config


def make_client(cfg: Config) -> OpenAI:
    if not cfg.deepseek_api_key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set")
    return OpenAI(api_key=cfg.deepseek_api_key, base_url=cfg.deepseek_base_url)


def chat(client: OpenAI, system: str, user: str, model: str = "deepseek-chat", **kwargs) -> str:
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        **kwargs,
    )
    return resp.choices[0].message.content
