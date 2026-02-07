from __future__ import annotations

import argparse
import json
import logging
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List
from urllib.parse import quote_plus, unquote, urlparse

import requests
import trafilatura
from bs4 import BeautifulSoup
from readability import Document

from .config import get_settings
from .utils import ensure_output_dir, load_yaml_input, setup_logging, write_json, write_text


LOGGER = logging.getLogger(__name__)
USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36'


def build_queries(data: Dict) -> List[str]:
    thema = str(data.get('THEMA', '')).strip()
    context = str(data.get('KONTEXT', '')).strip()
    focus = data.get('SCHWERPUNKTE', [])
    if isinstance(focus, str):
        focus = [part.strip() for part in re.split(r'[,;\n]', focus) if part.strip()]

    queries = [f'{thema} Faktenlage {data.get("DATE", "")}'.strip()]
    if context:
        queries.append(f'{thema} {context} Marktanalyse')

    for item in focus[:4]:
        queries.append(f'{thema} {item} Studien Bericht')

    queries.append(f'{thema} Risiken Gegenargumente')

    deduped = []
    seen = set()
    for query in queries:
        key = query.lower().strip()
        if key and key not in seen:
            deduped.append(query)
            seen.add(key)
    return deduped[:6]


def search_brave(query: str, api_key: str, count: int = 10) -> List[Dict]:
    url = 'https://api.search.brave.com/res/v1/web/search'
    headers = {'Accept': 'application/json', 'X-Subscription-Token': api_key}
    params = {'q': query, 'count': count}
    resp = requests.get(url, headers=headers, params=params, timeout=25)
    resp.raise_for_status()
    payload = resp.json()
    results = []
    for item in payload.get('web', {}).get('results', []):
        results.append(
            {
                'title': item.get('title') or item.get('url') or '',
                'url': item.get('url') or '',
                'query': query,
            }
        )
    return results


def search_ddg_html(query: str, count: int = 10) -> List[Dict]:
    q = quote_plus(query)
    url = f'https://html.duckduckgo.com/html/?q={q}'
    resp = requests.get(url, headers={'User-Agent': USER_AGENT}, timeout=25)
    if resp.status_code == 202 and 'anomaly' in resp.text.lower():
        raise RuntimeError('DuckDuckGo anomaly/challenge page returned (HTTP 202)')
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, 'html.parser')
    results = []
    for link in soup.select('a.result__a'):
        href = link.get('href', '').strip()
        title = link.get_text(' ', strip=True)
        if href and title:
            results.append({'title': title, 'url': href, 'query': query})
        if len(results) >= count:
            break
    return results


def _decode_yahoo_url(raw_url: str) -> str:
    if not raw_url:
        return raw_url
    parsed = urlparse(raw_url)
    if parsed.netloc.lower().endswith('search.yahoo.com'):
        # Yahoo wraps target URLs inside the path fragment ".../RU=<url-encoded>/RK=..."
        match = re.search(r'/RU=([^/]+)/RK=', raw_url)
        if match:
            decoded = unquote(match.group(1))
            if decoded.startswith(('http://', 'https://')):
                return decoded
    return raw_url


def search_yahoo_html(query: str, count: int = 10) -> List[Dict]:
    q = quote_plus(query)
    url = f'https://search.yahoo.com/search?p={q}'
    resp = requests.get(url, headers={'User-Agent': USER_AGENT}, timeout=25)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, 'html.parser')
    results = []
    for link in soup.select('div.dd.algo-sr div.compTitle a'):
        href = _decode_yahoo_url(link.get('href', '').strip())
        title = link.get_text(' ', strip=True)
        if href and title and href.startswith(('http://', 'https://')):
            results.append({'title': title, 'url': href, 'query': query})
        if len(results) >= count:
            break
    return results


def _extract_main_text(html: str, url: str) -> str:
    extracted = trafilatura.extract(
        html,
        include_comments=False,
        include_tables=True,
        include_formatting=False,
        url=url,
    )
    if extracted:
        return extracted.strip()

    doc = Document(html)
    summary_html = doc.summary(html_partial=True)
    soup = BeautifulSoup(summary_html, 'html.parser')
    return soup.get_text('\n', strip=True)


def fetch_and_extract(url: str) -> str:
    resp = requests.get(url, headers={'User-Agent': USER_AGENT}, timeout=30)
    resp.raise_for_status()
    ctype = resp.headers.get('Content-Type', '').lower()
    if 'text/html' not in ctype and 'application/xhtml+xml' not in ctype:
        raise ValueError(f'Unsupported content-type: {ctype}')
    text = _extract_main_text(resp.text, url)
    return text


def run_research(input_path: Path, k: int = 8) -> Path:
    settings = get_settings()
    data = load_yaml_input(input_path)
    slug = data['SLUG']
    outdir = ensure_output_dir(settings.outputs_dir, slug)

    queries = build_queries(data)
    LOGGER.info('Generated %d queries for topic "%s"', len(queries), data['THEMA'])

    brave_key = os.getenv('BRAVE_API_KEY')
    aggregated: List[Dict] = []
    for query in queries:
        try:
            if brave_key:
                batch = search_brave(query, brave_key, count=max(k, 10))
                LOGGER.info('Brave search ok for query: %s (%d results)', query, len(batch))
            else:
                try:
                    batch = search_ddg_html(query, count=max(k, 10))
                    LOGGER.info('DuckDuckGo fallback ok for query: %s (%d results)', query, len(batch))
                except Exception as ddg_exc:
                    LOGGER.warning('DuckDuckGo failed for query "%s": %s', query, ddg_exc)
                    batch = []
                if not batch:
                    batch = search_yahoo_html(query, count=max(k, 10))
                    LOGGER.info('Secondary Yahoo fallback ok for query: %s (%d results)', query, len(batch))
            aggregated.extend(batch)
        except Exception as exc:
            LOGGER.warning('Search failed for query "%s": %s', query, exc)

    domain_counts = defaultdict(int)
    dedup_urls = set()
    selected: List[Dict] = []
    for item in aggregated:
        url = item.get('url', '').strip()
        if not url or url in dedup_urls:
            continue
        domain = urlparse(url).netloc.lower().replace('www.', '')
        if not domain:
            continue
        if domain_counts[domain] >= 2:
            continue
        dedup_urls.add(url)
        domain_counts[domain] += 1
        selected.append({**item, 'domain': domain})
        if len(selected) >= k:
            break

    LOGGER.info('Selected %d candidate URLs after dedupe/domain cap', len(selected))

    sources = []
    corpus_blocks = []
    for idx, item in enumerate(selected, start=1):
        sid = f'SRC{idx}'
        url = item['url']
        title = item.get('title') or url
        try:
            text = fetch_and_extract(url)
            if len(text) < 1500:
                LOGGER.info('%s skipped (<1500 chars): %s', sid, url)
                continue

            record = {
                'id': sid,
                'url': url,
                'title': title,
                'domain': item['domain'],
                'query': item.get('query', ''),
                'retrieved_at': datetime.now(timezone.utc).isoformat(),
            }
            sources.append(record)
            corpus_blocks.append(f'[{sid}] {title}\nURL: {url}\nCONTENT:\n{text}\n')
            LOGGER.info('%s extracted ok (%d chars): %s', sid, len(text), url)
        except Exception as exc:
            LOGGER.warning('%s extraction failed: %s (%s)', sid, url, exc)

    research_sources_path = outdir / 'research_sources.json'
    research_corpus_path = outdir / 'research_corpus.md'

    write_json(research_sources_path, sources)
    write_text(research_corpus_path, '\n\n'.join(corpus_blocks) if corpus_blocks else 'No valid sources extracted.')

    LOGGER.info('Saved %s and %s', research_sources_path, research_corpus_path)
    return outdir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Run web research and source extraction')
    parser.add_argument('--input', required=True, type=Path, help='Path to YAML input file')
    parser.add_argument('--k', default=8, type=int, help='Number of sources to keep')
    return parser.parse_args()


def main() -> None:
    setup_logging()
    args = parse_args()
    outdir = run_research(args.input, k=args.k)
    print(json.dumps({'status': 'ok', 'output_dir': str(outdir)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
