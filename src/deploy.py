from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path

import paramiko

from .config import get_settings
from .utils import load_yaml_input, setup_logging


LOGGER = logging.getLogger(__name__)


def _sftp_settings() -> dict:
    return {
        'host': os.getenv('IONOS_SFTP_HOST', 'home436434446.1and1-data.host'),
        'port': int(os.getenv('IONOS_SFTP_PORT', '22')),
        'password': os.getenv('IONOS_SFTP_PASS', ''),
        'user': os.getenv('IONOS_SFTP_USER')
        or os.getenv('IONOS_SFTP_USER_THE_IMPLEMENTERS_WEBSEITE')
        or os.getenv('IONOS_SFTP_USER_THE_IMPLEMENTERS_WEBSEITE_2', ''),
        'remote_base': os.getenv('IONOS_SFTP_REMOTE_BASE', '/'),
        'protocol': os.getenv('IONOS_SFTP_PROTOKOLL', 'SFTP'),
    }


def _ensure_remote_dir(sftp: paramiko.SFTPClient, remote_dir: str) -> None:
    current = ''
    for part in [p for p in remote_dir.split('/') if p]:
        current += '/' + part
        try:
            sftp.stat(current)
        except IOError:
            sftp.mkdir(current)


def deploy_output(input_path: Path, deploy: bool = False, dry_run: bool = True) -> Path:
    settings = get_settings()
    data = load_yaml_input(input_path)
    slug = data['SLUG']
    outdir = settings.outputs_dir / slug

    if not outdir.exists():
        raise FileNotFoundError(f'Output directory not found: {outdir}')

    files = sorted([p for p in outdir.glob('*') if p.is_file()])
    if not files:
        raise RuntimeError(f'No files to deploy in: {outdir}')

    if not deploy:
        LOGGER.info('Deploy skipped (pass --deploy to enable).')
        return outdir

    cfg = _sftp_settings()
    if cfg['protocol'].upper() != 'SFTP':
        raise ValueError('Only SFTP protocol is supported in deploy.py')

    remote_dir = f"{cfg['remote_base'].rstrip('/')}/{slug}"

    if dry_run:
        LOGGER.info('Dry-run deployment. Would upload %d files to %s@%s:%s', len(files), cfg['user'], cfg['host'], remote_dir)
        for path in files:
            LOGGER.info('DRY-RUN upload: %s', path.name)
        return outdir

    if not cfg['host'] or not cfg['user'] or not cfg['password']:
        raise ValueError('Missing SFTP credentials in environment (.env).')

    transport = paramiko.Transport((cfg['host'], cfg['port']))
    try:
        transport.connect(username=cfg['user'], password=cfg['password'])
        sftp = paramiko.SFTPClient.from_transport(transport)
        _ensure_remote_dir(sftp, remote_dir)
        for path in files:
            remote_path = f'{remote_dir}/{path.name}'
            sftp.put(str(path), remote_path)
            LOGGER.info('Uploaded: %s -> %s', path, remote_path)
        sftp.close()
    finally:
        transport.close()

    LOGGER.info('Deployment complete: %s', remote_dir)
    return outdir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Deploy generated output artifacts')
    parser.add_argument('--input', required=True, type=Path, help='Path to YAML input file')
    parser.add_argument('--deploy', action='store_true', help='Execute deployment')
    parser.add_argument('--dry-run', action='store_true', help='Only show upload plan')
    return parser.parse_args()


def main() -> None:
    setup_logging()
    args = parse_args()
    outdir = deploy_output(args.input, deploy=args.deploy, dry_run=args.dry_run)
    print(json.dumps({'status': 'ok', 'output_dir': str(outdir)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
