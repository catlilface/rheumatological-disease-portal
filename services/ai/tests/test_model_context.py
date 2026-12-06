from types import SimpleNamespace
import unittest

from services.ai.model_context import format_model_context


class ModelContextTests(unittest.TestCase):
    def test_projection_is_stable_escaped_and_separates_history(self):
        snapshot = SimpleNamespace(questionnaire={'survey_id': 'private', 'contributing_answers': [
            {'label': 'A|B\n<test>\\', 'value': False, 'answer_id': 'private'}]}, result={
                'score': 0.0, 'red_flag': False, 'block_scores': {'Б': 7, 'A': 0, 'private_id': 99},
                'red_flag_codes': ['X1', {'id': 'private'}], 'recommendations': [{'text': {'id': 'private'}}]})
        facts = {'cabinet': {'diagnosis': 'артрит', 'email': 'private'},
                 'previous_results': [{'score': 11, 'result_id': 'private'}], 'score': 200}
        text = format_model_context(snapshot, facts)
        self.assertEqual(text, format_model_context(snapshot, dict(reversed(list(facts.items())))))
        self.assertIn(r'A\|B &lt;test&gt;\\', text)
        self.assertIn('| Результат | Балл | 0 |', text)
        self.assertIn('Нет', text)
        self.assertLess(text.index('Блок A'), text.index('Блок Б'))
        self.assertIn('артрит', text)
        self.assertIn('| История скринингов 1 | Балл | 11 |', text)
        self.assertNotIn('private', text)
        self.assertNotIn('200', text)

    def test_project_clinical_records_and_previous_screening_without_private_siblings(self):
        snap = SimpleNamespace(questionnaire={}, result={'score': None, 'scoring_complete': False})
        cabinet = {'medications': [{'medication_ref': 1, 'name': 'methotrexate', 'dose': '7.5 mg',
                                   'local_times': ['08:00'], 'medication_id': 'private'}],
                   'recorded_doses': [{'medication_ref': 1, 'status': 'missed', 'note': 'private'}],
                   'diary': [{'entry_date': '2026-01-02', 'flare': False, 'pain_vas': 0, 'notes': 'private'}]}
        previous = {'score': 7, 'weights_version': 'draft-v1', 'block_scores': {'A': 0, 'B': 2, 'G': 5},
                    'red_flag_codes': ['RF1'], 'contributing_answers': [{'question_code': 'Q2', 'value': True,
                                                                        'subject_id': 'private'}]}
        text = format_model_context(snap, {'cabinet': cabinet, 'previous_results': [previous]})
        for row in ['Дневник 1 | Обострение | Нет', 'Препарат 1 | Доза | 7.5 mg',
                    'Препарат 1 | Местное время | 08:00', 'Запись о приёме 1 | Статус | missed',
                    'История скринингов 1 | Блок G | 5', 'История скринингов 1 | Блок B | 2',
                    'История скринингов 1 | Код красного флага | RF1', 'История скринингов 1 | Версия весов | draft-v1',
                    'История скринингов 1: ответ 1 | Код вопроса | Q2', 'Результат | Подсчёт завершён | Нет']:
            self.assertIn(row, text)
        self.assertNotIn('private', text)
        self.assertNotIn('| Результат | Балл |', text)

    def test_malformed_sections_do_not_become_model_text(self):
        snap = SimpleNamespace(questionnaire={'contributing_answers': 'private'},
                               result={'score': None, 'risk_level': ['private'], 'block_scores': 'private',
                                       'red_flag_codes': {'id': 'private'}})
        text = format_model_context(snap, {'cabinet': [], 'previous_results': ['private']})
        self.assertNotIn('private', text)
        self.assertNotIn('| 0 |', text)
