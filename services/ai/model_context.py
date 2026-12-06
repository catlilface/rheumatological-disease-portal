"""Project model-visible fields. Never stringify a snapshot, cabinet record or unknown key."""
import html
import re


RESULT_FIELDS = (('risk_level', 'Категория'), ('score', 'Балл'), ('scoring_complete', 'Подсчёт завершён'),
                 ('red_flag', 'Красный флаг'), ('thresholds_status', 'Статус порогов'))
ANSWER_FIELDS = (('block_code', 'Блок'), ('question_code', 'Код вопроса'), ('label', 'Формулировка'),
                 ('value', 'Ответ'), ('weighted_score', 'Вклад в балл'))
DIARY_FIELDS = (('entry_date', 'Дата'), ('pain_vas', 'Боль (ВАШ)'), ('stiffness_minutes', 'Скованность (мин)'),
                ('swollen_joint_count', 'Число припухших суставов'), ('tender_joint_count', 'Число болезненных суставов'),
                ('fatigue', 'Утомляемость'), ('flare', 'Обострение'))
MEDICATION_FIELDS = (('medication_ref', 'Номер в списке'), ('name', 'Название'), ('dose', 'Доза'),
                     ('starts_on', 'Начало'), ('ends_on', 'Окончание'))
DOSE_FIELDS = (('medication_ref', 'Номер в списке препаратов'), ('scheduled_at', 'Запланировано'),
               ('marked_at', 'Отмечено'), ('status', 'Статус'))


def _object(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else ()


def _cell(value):
    if isinstance(value, bool):
        return 'Да' if value else 'Нет'
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, (str, float, int)):
        return ''
    text = html.escape(' '.join(str(value).split()), quote=False)
    return re.sub(r'([\\|`*_\[\]~])', r'\\\1', text)


def format_model_context(snapshot, patient_facts=None):
    """The BFF supplies owner-checked, allowlisted cabinet facts and previous_results per turn."""
    rows = ['| Раздел | Показатель | Значение |', '| --- | --- | --- |']

    def add(group, label, value):
        cell = _cell(value)
        if cell:
            rows.append(f'| {group} | {label} | {cell} |')

    def fields(group, record, schema):
        for key, label in schema:
            add(group, label, record.get(key))

    def records(data, key, label):
        for i, item in enumerate(_items(data.get(key)), 1):
            yield f'{label} {i}', _object(item)

    def result_rows(group, result):
        fields(group, result, RESULT_FIELDS)
        scores = _object(result.get('block_scores'))
        # Production draft rules use A/B/G; the example survey uses A/Б/Г.
        for code in ('A', 'B', 'G', 'Б', 'Г'):
            if type(scores.get(code)) in (int, float):
                add(group, f'Блок {code}', scores[code])
        for code in _items(result.get('red_flag_codes')):
            add(group, 'Код красного флага', code)

    def questionnaire_rows(group, answers_group, questionnaire):
        add(group, 'Версия весов', questionnaire.get('weights_version'))
        for section, answer in records(questionnaire, 'contributing_answers', answers_group):
            fields(section, answer, ANSWER_FIELDS)

    result = snapshot.result
    result_rows('Результат', result)
    add('Результат', 'Дисклеймер', result.get('disclaimer'))
    for recommendation in _items(result.get('recommendations')):
        add('Результат', 'Текст рекомендации анкеты', _object(recommendation).get('text'))
    questionnaire_rows('Анкета', 'Ответ анкеты', snapshot.questionnaire)

    facts = _object(patient_facts)
    cabinet = _object(facts.get('cabinet'))
    add('Кабинет', 'Указанный диагноз', cabinet.get('diagnosis'))
    for group, entry in records(cabinet, 'diary', 'Дневник'):
        fields(group, entry, DIARY_FIELDS)
    for group, medication in records(cabinet, 'medications', 'Препарат'):
        fields(group, medication, MEDICATION_FIELDS)
        for time in _items(medication.get('local_times')):
            add(group, 'Местное время', time)
    for group, dose in records(cabinet, 'recorded_doses', 'Запись о приёме'):
        fields(group, dose, DOSE_FIELDS)
    for group, previous in records(facts, 'previous_results', 'История скринингов'):
        result_rows(group, previous)
        questionnaire_rows(group, f'{group}: ответ', previous)
    return '\n'.join(rows)
