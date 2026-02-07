from __future__ import annotations

import json
import logging
import re
from datetime import date
from pathlib import Path
from typing import Dict, List, Tuple

import yaml
from slugify import slugify


REQUIRED_INPUT_KEYS = ['THEMA', 'ZIELGRUPPE', 'ZIELE', 'SCHWERPUNKTE', 'HALTUNG']
REQUIRED_H2 = [
    'Warum das Thema jetzt relevant ist',
    'Kernargumente',
    'Risiken, Grenzen, Gegenpositionen',
    'Fazit: Haltung & Ausblick',
]


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format='%(levelname)s: %(message)s')


def load_yaml_input(path: Path) -> Dict:
    with path.open('r', encoding='utf-8') as handle:
        data = yaml.safe_load(handle) or {}

    missing = [key for key in REQUIRED_INPUT_KEYS if key not in data or data[key] in (None, '')]
    if missing:
        raise ValueError(f'Missing required YAML keys: {", ".join(missing)}')

    data.setdefault('LANGUAGE', 'de')
    data.setdefault('DATE', date.today().isoformat())
    data['SLUG'] = data.get('SLUG') or slugify(str(data['THEMA']))
    return data


def ensure_output_dir(base_output: Path, slug: str) -> Path:
    outdir = base_output / slug
    outdir.mkdir(parents=True, exist_ok=True)
    return outdir


def read_text(path: Path) -> str:
    return path.read_text(encoding='utf-8')


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.strip() + '\n', encoding='utf-8')


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def parse_marker_sections(text: str, markers: List[str], strict: bool = True) -> Dict[str, str]:
    escaped = '|'.join(re.escape(marker) for marker in markers)
    pattern = re.compile(rf'({escaped})\s*(.*?)(?=\n(?:{escaped})\s*|\Z)', re.DOTALL)
    found: Dict[str, str] = {}
    for marker, body in pattern.findall(text):
        found[marker] = body.strip()

    missing = [m for m in markers if m not in found]
    if missing and strict:
        raise ValueError(f'Missing required output markers: {", ".join(missing)}')
    return found


def parse_json_block(raw: str):
    candidate = raw.strip()
    fence_match = re.search(r'```(?:json)?\s*(.*?)```', candidate, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        candidate = fence_match.group(1).strip()
    return json.loads(candidate)


def validate_article_markdown(article_md: str) -> None:
    h1_count = len(re.findall(r'^#\s+.+$', article_md, flags=re.MULTILINE))
    if h1_count != 1:
        raise ValueError(f'article.md must contain exactly one H1, found {h1_count}')

    h2_titles = set(re.findall(r'^##\s+(.+)$', article_md, flags=re.MULTILINE))
    missing = [h for h in REQUIRED_H2 if h not in h2_titles]
    if missing:
        raise ValueError(f'article.md missing required H2 headings: {", ".join(missing)}')


def trim_with_warning(value: str, limit: int, field: str, logger: logging.Logger) -> str:
    cleaned = value.strip()
    if len(cleaned) <= limit:
        return cleaned
    logger.warning('%s too long (%d > %d). Auto-trimming.', field, len(cleaned), limit)
    return cleaned[: limit - 1].rstrip() + '…'


def parse_seo_section(raw: str, logger: logging.Logger) -> Dict:
    lines = [ln.strip().lstrip('*').strip() for ln in raw.splitlines() if ln.strip()]
    meta_title = ''
    meta_description = ''
    seo_keywords: List[str] = []
    llm_keywords: List[str] = []

    for line in lines:
        low = line.lower()
        if low.startswith('meta-title') or low.startswith('meta title'):
            meta_title = line.split(':', 1)[1].strip() if ':' in line else ''
        elif low.startswith('meta-description') or low.startswith('meta description'):
            meta_description = line.split(':', 1)[1].strip() if ':' in line else ''
        elif 'seo-keywords' in low or 'seo keywords' in low:
            payload = line.split(':', 1)[1].strip() if ':' in line else ''
            seo_keywords = [v.strip() for v in re.split(r'[,;|]', payload) if v.strip()]
        elif 'llm-keywords' in low or 'llm keywords' in low:
            payload = line.split(':', 1)[1].strip() if ':' in line else ''
            llm_keywords = [v.strip() for v in re.split(r'[,;|]', payload) if v.strip()]

    if not meta_title or not meta_description:
        raise ValueError('SEO section missing Meta-Title or Meta-Description')

    meta_title = trim_with_warning(meta_title, 60, 'meta_title', logger)
    meta_description = trim_with_warning(meta_description, 155, 'meta_description', logger)

    return {
        'meta_title': meta_title,
        'meta_description': meta_description,
        'seo_keywords': seo_keywords,
        'llm_keywords': llm_keywords,
    }


def normalize_image_prompts(raw: str, logger: logging.Logger) -> str:
    lines = [ln.strip().lstrip('*').strip() for ln in raw.splitlines() if ln.strip()]
    prompts: List[str] = []
    for line in lines:
        candidate = line
        if '1.91:1' not in candidate and '1,91:1' not in candidate:
            candidate += ' | aspect ratio 1.91:1'
        if 'no text in image' not in candidate.lower():
            candidate += ' | no text in image'
        prompts.append(candidate)

    if len(prompts) < 3:
        logger.warning('IMAGE_PROMPTS had %d prompts. Adding placeholders to reach 3.', len(prompts))
        while len(prompts) < 3:
            prompts.append('Bright technological industrial scene, professional photo style, aspect ratio 1.91:1, no text in image')

    if len(prompts) > 3:
        logger.warning('IMAGE_PROMPTS had %d prompts. Keeping first 3.', len(prompts))
        prompts = prompts[:3]

    return '\n'.join(f'- {p}' for p in prompts)


def build_slug_from_input(data: Dict) -> str:
    return data.get('SLUG') or slugify(str(data.get('THEMA', 'blog-artikel')))


def format_briefing(data: Dict) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
