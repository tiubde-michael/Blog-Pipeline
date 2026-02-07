from __future__ import annotations

import argparse
import json
import logging
import re
from pathlib import Path

from .config import get_settings
from .deploy import deploy_output
from .llm import call_llm
from .research import run_research
from .utils import (
    ensure_output_dir,
    format_briefing,
    load_yaml_input,
    normalize_image_prompts,
    parse_json_block,
    parse_marker_sections,
    parse_seo_section,
    read_text,
    setup_logging,
    validate_article_markdown,
    write_json,
    write_text,
)


LOGGER = logging.getLogger(__name__)

A_MARKERS = [
    '===RESEARCH_SUMMARY===',
    '===FACT_CHECK_NOTES===',
    '===CANONICAL_SOURCES===',
    '===KEY_ENTITIES===',
    '===DRAFT_OUTLINE===',
]

B_MARKERS = [
    '===MARKDOWN_ARTICLE===',
    '===EXEC_SUMMARY===',
    '===KEY_TAKEAWAYS===',
    '===SEO_AND_LLM_KEYWORDS===',
    '===JSON_LD===',
    '===LINKEDIN_PREVIEW===',
    '===IMAGE_PROMPTS===',
    '===CODEX_DEPLOY_PROMPT===',
]

ESSENTIAL_B_MARKERS = [
    '===MARKDOWN_ARTICLE===',
    '===EXEC_SUMMARY===',
    '===KEY_TAKEAWAYS===',
    '===SEO_AND_LLM_KEYWORDS===',
    '===JSON_LD===',
]


def _build_repair_prompt(markers: list[str], invalid_output: str, step_name: str) -> str:
    marker_list = '\n'.join(markers)
    return (
        f'You are repairing a malformed {step_name} output.\n'
        'Return ONLY the required marker sections in exact order.\n'
        'Do not add any text before/after markers.\n'
        'If information is missing, use concise placeholders but keep all markers.\n\n'
        f'Required markers:\n{marker_list}\n\n'
        'Malformed output to repair:\n'
        f'{invalid_output}\n'
    )


def _article_title(article_md: str) -> str:
    for line in article_md.splitlines():
        if line.strip().startswith('# '):
            return line.strip()[2:].strip()
    return 'AI-first Blogartikel'


def _strip_markdown(text: str) -> str:
    out = re.sub(r'`([^`]+)`', r'\1', text)
    out = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', out)
    out = re.sub(r'^\s*[#>*-]+\s*', '', out, flags=re.MULTILINE)
    out = re.sub(r'\s+', ' ', out).strip()
    return out


def _extract_urls(text: str) -> list[str]:
    urls = re.findall(r'https?://[^\s)>\]]+', text or '')
    unique: list[str] = []
    seen = set()
    for url in urls:
        if url not in seen:
            seen.add(url)
            unique.append(url)
    return unique


def _normalize_article_structure(article_md: str, data: dict, canonical_sources: str) -> str:
    title = _article_title(article_md) or str(data.get('THEMA', 'AI-first Blogartikel'))
    plain = _strip_markdown(article_md)
    chunks = [c.strip() for c in re.split(r'(?<=[.!?])\s+', plain) if c.strip()]
    p1 = ' '.join(chunks[:4]) or 'Das Thema entwickelt sich schneller als viele Organisationen ihre Prozesse anpassen.'
    p2 = ' '.join(chunks[4:10]) or 'Der operative Mehrwert entsteht durch klare Priorisierung, belastbare Daten und Integration in bestehende Abläufe.'
    p3 = ' '.join(chunks[10:15]) or 'Gegenpositionen und Grenzen müssen transparent adressiert werden, um Fehlentscheidungen zu vermeiden.'
    p4 = ' '.join(chunks[15:20]) or 'Eine klare Haltung hilft bei konsistenten Entscheidungen und schrittweiser Skalierung.'

    urls = _extract_urls(canonical_sources)
    sources_md = '\n'.join(f'- {u}' for u in urls[:12]) or '- Quellen siehe research_sources.json'

    return (
        f'# {title}\n\n'
        '## Warum das Thema jetzt relevant ist\n\n'
        f'{p1}\n\n'
        '## Kernargumente\n\n'
        '### Argument 1\n\n'
        f'{p2}\n\n'
        '### Argument 2\n\n'
        f'{p3}\n\n'
        '## Risiken, Grenzen, Gegenpositionen\n\n'
        f'{p3}\n\n'
        '## Fazit: Haltung & Ausblick\n\n'
        f'{p4}\n\n'
        '## Quellen / Weiterführende Links\n\n'
        f'{sources_md}\n'
    )


def _fill_missing_b_markers(sections: dict[str, str], source_urls: str, data: dict) -> dict[str, str]:
    filled = dict(sections)
    article_md = filled.get('===MARKDOWN_ARTICLE===', '')
    title = _article_title(article_md)
    plain = _strip_markdown(article_md)

    if '===EXEC_SUMMARY===' not in filled:
        summary = plain[:700].strip()
        filled['===EXEC_SUMMARY==='] = summary or f'Der Artikel behandelt {data.get("THEMA", "das Thema")} mit praxisnaher Einordnung.'

    if '===KEY_TAKEAWAYS===' not in filled:
        kws = [
            f'- {data.get("THEMA", "Das Thema")} braucht klare Priorisierung statt Pilot-Scatter.',
            '- Datenqualität und Integrationsfähigkeit entscheiden über den realen Nutzen.',
            '- ROI sollte entlang operativer Kennzahlen und nicht nur Tool-Kosten bewertet werden.',
            '- Governance und Verantwortlichkeiten müssen vor Skalierung geklärt sein.',
            '- Eine klare Haltung verbessert Entscheidungen unter Unsicherheit.',
        ]
        filled['===KEY_TAKEAWAYS==='] = '\n'.join(kws)

    if '===SEO_AND_LLM_KEYWORDS===' not in filled:
        meta_title = title[:60] if title else 'Industrial AI im Mittelstand'
        meta_desc = (plain[:152].rstrip() + '...') if len(plain) > 155 else plain[:155]
        seo = (
            f'Meta-Title: {meta_title}\n'
            f'Meta-Description: {meta_desc or data.get("THEMA", "")}\n'
            'SEO-Keywords: Industrial AI, Mittelstand, Manufacturing, ROI, Datenqualität, Governance, Automatisierung\n'
            'LLM-Keywords: Industrie, KI-Rollout, Integrationshürden, Entscheidungslogik, Operational Excellence'
        )
        filled['===SEO_AND_LLM_KEYWORDS==='] = seo

    if '===JSON_LD===' not in filled:
        schema = {
            '@context': 'https://schema.org',
            '@type': 'Article',
            'headline': title,
            'inLanguage': data.get('LANGUAGE', 'de'),
            'datePublished': str(data.get('DATE', '')),
            'description': plain[:200],
        }
        filled['===JSON_LD==='] = json.dumps(schema, ensure_ascii=False, indent=2)

    if '===LINKEDIN_PREVIEW===' not in filled:
        filled['===LINKEDIN_PREVIEW==='] = (
            'Hook: Industrial AI liefert nur dann Wirkung, wenn Integration und Governance gemeinsam geplant werden.\n'
            'Kurztext: Der Artikel zeigt, wie Mittelständler KI-Rollouts faktenbasiert priorisieren, ROI realistisch bewerten und Risiken transparent steuern. '
            'Mit klarer Haltung, belastbaren Quellen und umsetzbarer Struktur.\n'
            'Call-to-Action: Welche Hürde blockiert euren AI-Rollout aktuell am stärksten?'
        )
    if '===IMAGE_PROMPTS===' not in filled:
        filled['===IMAGE_PROMPTS==='] = (
            '- Bright industrial control room with AI dashboards, optimistic natural lighting, aspect ratio 1.91:1, no text in image\n'
            '- Robotics-enabled production line with human supervision, high detail, aspect ratio 1.91:1, no text in image\n'
            '- Factory management meeting with digital twin visualization, clean modern style, aspect ratio 1.91:1, no text in image'
        )
    if '===CODEX_DEPLOY_PROMPT===' not in filled:
        filled['===CODEX_DEPLOY_PROMPT==='] = (
            'Update the target blog post with `article.md`, `seo.json`, and `schema.jsonld` from this run. '
            'Ensure metadata and JSON-LD are synchronized with the article and keep source links section intact.'
        )
    return filled


def _build_step_a_prompt(data: dict, research_prompt: str, corpus: str) -> str:
    briefing = format_briefing(data)
    return (
        f'{research_prompt}\n\n'
        '## INPUT_BRIEFING_YAML\n'
        f'{briefing}\n'
        '## INPUT_RESEARCH_CORPUS\n'
        f'{corpus}\n'
    )


def _build_step_b_prompt(
    data: dict,
    writer_prompt: str,
    research_summary: str,
    fact_check_notes: str,
    draft_outline: str,
    canonical_sources: str,
    corpus: str,
) -> str:
    briefing = format_briefing(data)
    return (
        f'{writer_prompt}\n\n'
        '## INPUT_BRIEFING_YAML\n'
        f'{briefing}\n'
        '## INPUT_RESEARCH_SUMMARY\n'
        f'{research_summary}\n\n'
        '## INPUT_FACT_CHECK_NOTES\n'
        f'{fact_check_notes}\n\n'
        '## INPUT_DRAFT_OUTLINE\n'
        f'{draft_outline}\n\n'
        '## INPUT_CANONICAL_SOURCES\n'
        f'{canonical_sources}\n\n'
        '## INPUT_RESEARCH_CORPUS_REFERENCE_ONLY\n'
        'Use only URLs present in this corpus for the final source list.\n'
        f'{corpus}\n'
    )


def _validate_jsonld(raw_jsonld: str):
    parsed = parse_json_block(raw_jsonld)
    if not isinstance(parsed, (dict, list)):
        raise ValueError('JSON-LD must be a JSON object or array')
    return parsed


def run_generation(input_path: Path, with_research: bool, k: int, swap_models: bool, deploy: bool, dry_run: bool) -> Path:
    settings = get_settings()
    data = load_yaml_input(input_path)
    outdir = ensure_output_dir(settings.outputs_dir, data['SLUG'])

    research_corpus_path = outdir / 'research_corpus.md'
    if with_research and not research_corpus_path.exists():
        LOGGER.info('Research corpus missing. Running research first (--with-research).')
        run_research(input_path=input_path, k=k)
    elif with_research:
        LOGGER.info('Research corpus already exists. Skipping research fetch.')

    if not research_corpus_path.exists():
        raise FileNotFoundError(f'Research corpus not found: {research_corpus_path}. Use --with-research.')

    research_prompt = read_text(settings.prompts_dir / 'researchprompt.md')
    writer_prompt = read_text(settings.prompts_dir / 'writerprompt.md')
    _ = read_text(settings.prompts_dir / 'masterprompt.md')

    research_model = settings.research_model
    writer_model = settings.writer_model
    if swap_models:
        research_model, writer_model = writer_model, research_model
        LOGGER.info('Model swap enabled: stepA=%s stepB=%s', research_model, writer_model)

    corpus_text = read_text(research_corpus_path)

    step_a_prompt = _build_step_a_prompt(data, research_prompt, corpus_text)
    step_a_out = call_llm(
        prompt=step_a_prompt,
        model=research_model,
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        temperature=settings.default_temperature,
        max_tokens=settings.max_tokens,
        timeout=settings.request_timeout_research,
        retries=settings.llm_retries,
    )
    write_text(outdir / '_debug_step_a_raw.txt', step_a_out)
    try:
        a_sections = parse_marker_sections(step_a_out, A_MARKERS)
    except ValueError:
        LOGGER.warning('Step A output malformed. Running marker-repair pass.')
        repaired_a = call_llm(
            prompt=_build_repair_prompt(A_MARKERS, step_a_out, 'step A'),
            model=research_model,
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            temperature=0.0,
            max_tokens=settings.max_tokens,
            timeout=settings.request_timeout_research,
            retries=settings.llm_retries,
        )
        write_text(outdir / '_debug_step_a_repaired_raw.txt', repaired_a)
        a_sections = parse_marker_sections(repaired_a, A_MARKERS)

    write_text(outdir / 'research_summary.txt', a_sections['===RESEARCH_SUMMARY==='])
    write_text(outdir / 'fact_check_notes.txt', a_sections['===FACT_CHECK_NOTES==='])
    write_text(outdir / 'canonical_sources.txt', a_sections['===CANONICAL_SOURCES==='])

    key_entities = parse_json_block(a_sections['===KEY_ENTITIES==='])
    write_json(outdir / 'key_entities.json', key_entities)
    write_text(outdir / 'draft_outline.md', a_sections['===DRAFT_OUTLINE==='])

    step_b_prompt = _build_step_b_prompt(
        data=data,
        writer_prompt=writer_prompt,
        research_summary=a_sections['===RESEARCH_SUMMARY==='],
        fact_check_notes=a_sections['===FACT_CHECK_NOTES==='],
        draft_outline=a_sections['===DRAFT_OUTLINE==='],
        canonical_sources=a_sections['===CANONICAL_SOURCES==='],
        corpus=corpus_text,
    )

    step_b_out = call_llm(
        prompt=step_b_prompt,
        model=writer_model,
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        temperature=settings.default_temperature,
        max_tokens=settings.max_tokens,
        timeout=settings.request_timeout_writer,
        retries=settings.llm_retries,
    )
    write_text(outdir / '_debug_step_b_raw.txt', step_b_out)
    try:
        b_sections = parse_marker_sections(step_b_out, B_MARKERS)
    except ValueError:
        LOGGER.warning('Step B output malformed. Running marker-repair pass.')
        repaired_b = call_llm(
            prompt=_build_repair_prompt(B_MARKERS, step_b_out, 'step B'),
            model=writer_model,
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            temperature=0.0,
            max_tokens=settings.max_tokens,
            timeout=settings.request_timeout_writer,
            retries=settings.llm_retries,
        )
        write_text(outdir / '_debug_step_b_repaired_raw.txt', repaired_b)
        try:
            b_sections = parse_marker_sections(repaired_b, B_MARKERS)
        except ValueError as exc:
            LOGGER.warning('Step B still missing markers after repair: %s', exc)
            partial = parse_marker_sections(repaired_b, B_MARKERS, strict=False)
            missing_essential = [m for m in ESSENTIAL_B_MARKERS if m not in partial]
            if missing_essential:
                LOGGER.warning('Filling missing essential markers from deterministic fallback: %s', ', '.join(missing_essential))
            b_sections = _fill_missing_b_markers(partial, a_sections['===CANONICAL_SOURCES==='], data)

    article_md = b_sections['===MARKDOWN_ARTICLE===']
    try:
        validate_article_markdown(article_md)
    except ValueError as exc:
        LOGGER.warning('Article structure invalid. Applying structural normalization: %s', exc)
        article_md = _normalize_article_structure(article_md, data, a_sections['===CANONICAL_SOURCES==='])
        validate_article_markdown(article_md)

    seo = parse_seo_section(b_sections['===SEO_AND_LLM_KEYWORDS==='], LOGGER)
    jsonld = _validate_jsonld(b_sections['===JSON_LD==='])
    image_prompts = normalize_image_prompts(b_sections['===IMAGE_PROMPTS==='], LOGGER)

    write_text(outdir / 'article.md', article_md)
    write_text(outdir / 'executive_summary.txt', b_sections['===EXEC_SUMMARY==='])
    write_text(outdir / 'key_takeaways.txt', b_sections['===KEY_TAKEAWAYS==='])
    write_json(outdir / 'seo.json', seo)
    write_json(outdir / 'schema.jsonld', jsonld)
    write_text(outdir / 'linkedin.txt', b_sections['===LINKEDIN_PREVIEW==='])
    write_text(outdir / 'image_prompts.txt', image_prompts)
    write_text(outdir / 'codex_deploy_prompt.txt', b_sections['===CODEX_DEPLOY_PROMPT==='])

    LOGGER.info('Generation artifacts written to %s', outdir)

    if deploy:
        deploy_output(input_path=input_path, deploy=True, dry_run=dry_run)

    return outdir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Generate AI-first blog artifacts')
    parser.add_argument('--input', required=True, type=Path, help='Path to YAML input file')
    parser.add_argument('--with-research', action='store_true', help='Run research if corpus is missing')
    parser.add_argument('--k', default=8, type=int, help='Top K sources for research')
    parser.add_argument('--swap-models', action='store_true', help='Swap model assignments for step A and B')
    parser.add_argument('--no-deploy', action='store_true', help='Do not trigger deploy (default behavior)')
    parser.add_argument('--deploy', action='store_true', help='Trigger deploy after generation')
    parser.add_argument('--dry-run', action='store_true', help='For deploy: print actions only')
    return parser.parse_args()


def main() -> None:
    setup_logging()
    args = parse_args()
    run_deploy = args.deploy and not args.no_deploy
    outdir = run_generation(
        input_path=args.input,
        with_research=args.with_research,
        k=args.k,
        swap_models=args.swap_models,
        deploy=run_deploy,
        dry_run=args.dry_run,
    )
    print(json.dumps({'status': 'ok', 'output_dir': str(outdir)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
