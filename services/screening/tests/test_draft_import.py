import json
import unittest
from pathlib import Path

from contracts.commands.v1.screening_pb2 import PublishSurvey
from services.screening.publication import parse_publication
from services.screening.rules import RuleConfigError, parse_rules, validate_rules
from services.screening.workflow import LEVELS
from services.screening.scoring import calculate_result


DRAFT = Path(__file__).with_name('fixtures') / 'questionnaire_draft_v1.json'


class DraftImportTests(unittest.TestCase):
    def setUp(self):
        self.raw = DRAFT.read_text(encoding='utf-8')
        self.draft = json.loads(self.raw)

    def test_uploaded_rules_score_and_survive_storage_round_trip(self):
        request = PublishSurvey(definition_json=self.raw, disclaimer_version='test', disclaimer='Тест')
        published = parse_publication(request, LEVELS)
        rules = validate_rules(json.loads(json.dumps(published)))
        answers = {}
        for block in self.draft['blocks']:
            for q in block['questions']:
                best = max(q['options'], key=lambda o: o['weight'] or 0)['value']
                answers[q['code']] = (best == 'yes' and not q.get('red_flag')) if q['type'] == 'boolean' else best
        result = calculate_result(rules, answers)
        self.assertEqual(result.block_scores, {'A': 12, 'B': 13, 'G': 3})
        self.assertEqual(result.total_score, 28)
        self.assertEqual(result.recommendations[0].text, self.draft['result_texts']['high'])
        for q in self.draft['blocks'][2]['questions']:
            result = calculate_result(rules, {q['code']: True})
            self.assertEqual(result.level, 'red_flag')
            self.assertEqual(result.recommendations[0].text, self.draft['result_texts']['red_flag'])

    def test_invalid_drafts_are_not_silently_repaired(self):
        for mutate in (
            lambda d: d['blocks'][0]['questions'][0]['options'][0].update(weight=None),
            lambda d: d['blocks'][0]['questions'][0]['options'][0].update(value='no'),
            lambda d: d['result_texts'].pop('medium'),
            lambda d: d['scoring'].update(red_flag_overrides=False),
            lambda d: d['scoring'].update(red_flags=[]),
        ):
            with self.subTest(mutate=mutate):
                draft = json.loads(self.raw)
                mutate(draft)
                with self.assertRaises(RuleConfigError):
                    parse_rules(json.dumps(draft))
