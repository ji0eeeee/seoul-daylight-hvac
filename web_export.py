"""Write a summary and content-addressed case details for a buildless dashboard."""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n').encode()


def atomic_write(path: Path, content: bytes) -> None:
    staged = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            staged = Path(handle.name)
            handle.write(content)
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def write_bundle(directory: Path, summary: dict, details: dict) -> None:
    """Publish immutable details before the summary that points to them."""
    profile_dir = directory / 'profiles'
    profile_dir.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for case_id, profile in details.items():
        content = json_bytes(profile)
        filename = f'{case_id}.{sha256(content).hexdigest()[:12]}.json'
        path = profile_dir / filename
        if not path.exists():
            atomic_write(path, content)
        manifest[case_id] = f'profiles/{filename}'
    atomic_write(directory / 'results.json', json_bytes({**summary, 'profile_files': manifest}))
    active_paths = set(manifest.values())
    for path in profile_dir.glob('*.json'):
        if f'profiles/{path.name}' not in active_paths:
            path.unlink()


def export_results(directory: Path, payload: dict) -> None:
    comparison = payload['weather_comparison']
    models = payload['shap']
    details = {}
    for case_id, seasons in payload['profiles'].items():
        details[case_id] = {
            'case_id': case_id,
            'seasons': seasons,
            'shap': {target: model['by_case'][case_id] for target, model in models.items()},
            'wwr_dimming_interaction': models['cooling_peak']['wwr_dimming_interaction'][case_id],
            'weather_comparison': comparison['by_case'][case_id] if comparison else None,
        }
    summary = {key: value for key, value in payload.items() if key != 'profiles'}
    summary['schema_version'] = 4
    summary['shap'] = {
        target: {key: value for key, value in model.items()
                 if key not in ('by_case', 'wwr_dimming_interaction')}
        for target, model in models.items()
    }
    summary['weather_comparison'] = ({key: value for key, value in comparison.items() if key != 'by_case'}
                                     if comparison else None)
    write_bundle(directory, summary, details)
