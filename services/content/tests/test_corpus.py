"""The published corpus must preserve the supplied MIS-25 text, including typos."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import unittest

from services.content.corpus import load_corpus, CorpusError

ROOT = Path(__file__).resolve().parents[3]
DIRECTORY = ROOT / 'services/content/materials'
CODES = ['RA_OVERVIEW', 'GOUT_OVERVIEW', 'SLE_OVERVIEW', 'AXSPA_OVERVIEW', 'REFERRAL_GUIDE']


def flat(text):
    return ' '.join(re.sub(r'(?<=\w)-\s*\n(?=\w)', '', text).split())


class Corpus(unittest.TestCase):
    def test_five_materials_keep_identifiers_and_published_http_slugs(self):
        materials = load_corpus()
        self.assertEqual([m.code for m in materials], CODES)
        bodies = [m.content for m in materials]
        self.assertEqual([b['slug'] for b in bodies], ['rheumatoid-arthritis', 'gout', 'lupus', 'spondyloarthritis', 'doctor-route'])
        self.assertEqual([b['disease_tag'] for b in bodies], ['RA', 'GOUT', 'SLE', 'SPA', ''])
        self.assertEqual([b['kind'] for b in bodies], ['article'] * 4 + ['doctor_route'])
        self.assertTrue(all(b['source_version'] == '1.0' for b in bodies))
        self.assertEqual([b['section'] for b in bodies], ['diseases'] * 4 + [''])
        for body in bodies:
            self.assertNotIn('reviewer', body)
            self.assertNotIn('status', body)
            self.assertTrue(body['sources'])
            self.assertTrue(all(s['url'].startswith('https://') for s in body['sources']))

    def test_title_body_summary_and_source_labels_match_pdf_transcript(self):
        source = (DIRECTORY / 'mis-25.source.txt').read_text(encoding='utf-8')
        starts = [source.index('Материал ' + str(n) + '.') for n in range(1, 5)]
        starts.append(source.index('К какому врачу и с чем идти\nМетаданные:'))
        starts.append(source.index('Как это легло на критерии приёмки'))
        for index, material in enumerate(load_corpus()):
            section = source[starts[index]:starts[index + 1]]
            title, rest = section.split('Метаданные:', 1)
            expected_title = re.sub(r'^Материал \d\.\s*', '', flat(title))
            marker = 'Коротко о главном.' if index < 4 else 'Страница-навигатор:'
            metadata, body = rest.split(marker, 1)
            body = marker + body
            data = material.content
            self.assertEqual(data['title'], expected_title)
            self.assertEqual(flat(data['body_markdown']), flat(body))
            summary = flat(body).split('Как заподозрить.', 1)[0] if index < 4 else flat(body).split('Экстренно (', 1)[0]
            if index < 4: summary = summary.removeprefix(marker).strip()
            self.assertEqual(data['summary'], summary.strip())
            citations = flat(metadata).split('источники:', 1)[1].strip()
            self.assertEqual([s['title'] for s in data['sources']], [s.strip() for s in citations.split(';')])
        # Deliberate source fidelity: correcting these words would be an editorial change.
        self.assertIn('одна сустав', load_corpus()[1].content['body_markdown'])
        self.assertIn('анафрула', load_corpus()[2].content['body_markdown'])

    def test_source_provenance_and_explicit_catalogue_links(self):
        manifest = json.loads((DIRECTORY / 'manifest.json').read_text(encoding='utf-8'))
        source = (DIRECTORY / 'mis-25.source.txt').read_bytes()
        # Newlines are normalized for Git/Windows portability.
        self.assertEqual(hashlib.sha256(source.replace(b'\r\n', b'\n')).hexdigest(), manifest['source']['transcript_sha256'])
        pdf = Path(os.getenv('MIS25_PDF', str(ROOT / 'file/mis-25--a4.pdf')))
        if pdf.exists():
            self.assertEqual(hashlib.sha256(pdf.read_bytes()).hexdigest(), manifest['source']['pdf_sha256'])
        ambiguous = [s for m in manifest['materials'] for s in m['sources'] if s['resolution'] == 'catalogue']
        self.assertTrue(ambiguous)
        self.assertTrue(all(s.get('note') for s in ambiguous))
        for m in manifest['materials']:
            self.assertTrue(all(s['checked_on'] == '2026-11-30' for s in m['sources']))

    def test_content_is_returned_as_an_independent_value(self):
        material = load_corpus()[0]
        body = material.content
        body['title'] = 'changed'
        self.assertNotEqual(material.content['title'], body['title'])

    def test_modified_asset_and_path_outside_corpus_are_rejected(self):
        with TemporaryDirectory(prefix='mis34-corpus-') as temporary:
            directory = Path(temporary) / 'assets'
            shutil.copytree(DIRECTORY, directory)
            body = directory / 'ra_overview.md'
            original = body.read_text(encoding='utf-8')
            body.write_text(original + 'unexpected edit', encoding='utf-8')
            with self.assertRaises(CorpusError) as caught: load_corpus(directory)
            self.assertEqual(str(caught.exception), 'MATERIAL_TEXT_CHANGED')
            body.write_text(original, encoding='utf-8')
            manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
            manifest['materials'][0]['body_file'] = '../outside.md'
            (directory / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaises(CorpusError) as caught: load_corpus(directory)
            self.assertEqual(str(caught.exception), 'INVALID_CORPUS_PATH')
