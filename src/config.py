from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


ENV_PATH = Path('/srv/Container/.env')


def _load_env() -> None:
    load_dotenv(dotenv_path=ENV_PATH, override=False)


@dataclass
class Settings:
    project_root: Path
    inputs_dir: Path
    outputs_dir: Path
    prompts_dir: Path
    language: str
    research_model: str
    writer_model: str
    openai_base_url: str
    openai_api_key: str
    default_temperature: float
    max_tokens: int
    request_timeout_research: int
    request_timeout_writer: int
    llm_retries: int


def get_settings() -> Settings:
    _load_env()
    project_root = Path(__file__).resolve().parent.parent
    inputs_dir = project_root / 'inputs'
    outputs_dir = project_root / 'outputs'
    prompts_dir = project_root / 'prompts'

    ollama_host = os.getenv('OLLAMA_HOST') or os.getenv('OLLAMA_HOST_PORT')
    base_url = os.getenv('OPENAI_BASE_URL')
    if not base_url:
        if ollama_host:
            base_url = ollama_host.rstrip('/') + '/v1'
        else:
            base_url = 'http://127.0.0.1:11434/v1'

    return Settings(
        project_root=project_root,
        inputs_dir=inputs_dir,
        outputs_dir=outputs_dir,
        prompts_dir=prompts_dir,
        language=os.getenv('DEFAULT_LANGUAGE', 'de'),
        research_model=os.getenv('RESEARCH_MODEL', 'gpt-oss:20b'),
        writer_model=os.getenv('WRITER_MODEL', 'mistral-nemo:12b'),
        openai_base_url=base_url,
        openai_api_key=os.getenv('OPENAI_API_KEY', 'ollama'),
        default_temperature=float(os.getenv('LLM_TEMPERATURE', '0.2')),
        max_tokens=int(os.getenv('LLM_MAX_TOKENS', '3072')),
        request_timeout_research=int(os.getenv('REQUEST_TIMEOUT_RESEARCH_SECONDS', '180')),
        request_timeout_writer=int(os.getenv('REQUEST_TIMEOUT_WRITER_SECONDS', '300')),
        llm_retries=int(os.getenv('LLM_RETRIES', '1')),
    )
