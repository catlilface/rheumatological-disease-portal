"""Immutable, source-checked MIS-25 assets. No PDF/parser is needed at runtime."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

DIRECTORY = Path(__file__).with_name('materials')
CODES = ('RA_OVERVIEW', 'GOUT_OVERVIEW', 'SLE_OVERVIEW', 'AXSPA_OVERVIEW', 'REFERRAL_GUIDE')


class CorpusError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


@dataclass(frozen=True, slots=True)
class Material:
    code: str
    payload: str
    digest: str

    @property
    def content(self):
        return json.loads(self.payload)


def load_corpus(directory=DIRECTORY):
    directory = Path(directory).resolve()
    try:
        manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
        if manifest['schema_version'] != 1 or tuple(m['editorial_code'] for m in manifest['materials']) != CODES:
            raise CorpusError('INVALID_CORPUS')
        transcript = (directory / 'mis-25.source.txt').read_text(encoding='utf-8')
        if hashlib.sha256(transcript.encode('utf-8')).hexdigest() != manifest['source']['transcript_sha256']:
            raise CorpusError('TRANSCRIPT_CHANGED')
        result = []
        for item in manifest['materials']:
            path = (directory / item['body_file']).resolve()
            if not path.is_relative_to(directory) or path.suffix != '.md':
                raise CorpusError('INVALID_CORPUS_PATH')
            markdown = path.read_text(encoding='utf-8')
            if hashlib.sha256(markdown.encode('utf-8')).hexdigest() != item['body_sha256']:
                raise CorpusError('MATERIAL_TEXT_CHANGED')
            body = {key: item[key] for key in ('kind', 'slug', 'editorial_code', 'source_version', 'section',
                                               'disease_tag', 'title', 'summary', 'template_version')}
            body['body_markdown'] = markdown
            body['sources'] = [{key: source[key] for key in ('title', 'url')} for source in item['sources']]
            if not body['sources'] or any(urlsplit(s['url']).scheme != 'https' or not urlsplit(s['url']).hostname for s in body['sources']):
                raise CorpusError('INVALID_CORPUS_SOURCE')
            result.append(Material(item['editorial_code'], canonical(body), fingerprint(body)))
        return tuple(result)
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise CorpusError('INVALID_CORPUS') from error
