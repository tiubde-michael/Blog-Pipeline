from __future__ import annotations

import logging
import time
from typing import Optional

import requests


LOGGER = logging.getLogger(__name__)


def call_llm(
    prompt: str,
    model: str,
    base_url: str,
    api_key: Optional[str] = None,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    timeout: int = 120,
    retries: int = 1,
) -> str:
    url = base_url.rstrip('/') + '/chat/completions'
    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'

    payload = {
        'model': model,
        'messages': [{'role': 'user', 'content': prompt}],
        'temperature': temperature,
        'stream': False,
        'max_tokens': max_tokens,
    }

    attempts = max(1, retries + 1)
    last_error: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        try:
            LOGGER.info('Calling LLM model=%s at %s (attempt %d/%d)', model, url, attempt, attempts)
            response = requests.post(url, headers=headers, json=payload, timeout=timeout)
            response.raise_for_status()

            data = response.json()
            choices = data.get('choices') or []
            if not choices:
                raise ValueError('LLM response contains no choices')

            message = choices[0].get('message', {})
            content = message.get('content')
            if content and str(content).strip():
                return str(content).strip()

            # Some reasoning models may return empty content on truncated generations.
            finish_reason = choices[0].get('finish_reason')
            raise ValueError(f'LLM returned empty content (finish_reason={finish_reason})')
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < attempts:
                time.sleep(1.5 * attempt)
                continue
    raise RuntimeError(f'LLM call failed after {attempts} attempts: {last_error}')
