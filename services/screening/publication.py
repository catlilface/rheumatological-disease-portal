"""Validate an uploaded definition before making it available to patients."""
import json
from contracts.common.v1.screening_pb2 import Survey
from .rules import RuleConfigError, parse_rules


def _optional_fields(obj, keys, expected, path):
    for key in keys:
        if key in obj and not isinstance(obj[key], expected):
            raise RuleConfigError('<new>', f'{path}.{key}', f'expected {expected.__name__}')


def parse_publication(request, levels):
    if (len(request.definition_json.encode()) > 128 * 1024 or len(request.disclaimer_version) > 128
            or len(request.disclaimer) > 8192 or '\x00' in request.disclaimer_version + request.disclaimer):
        raise ValueError('invalid publication input')
    rules = parse_rules(request.definition_json)
    code = rules['id']
    if (code in ('.', '..', 'current') or '/' in code or '\\' in code
            or max(len(code), len(rules['weights_version'])) > 128):
        raise RuleConfigError('<new>', '$.id / $.weights_version', 'invalid identifier or version')
    if not rules['scoring']['thresholds'].keys() <= levels.keys():
        raise RuleConfigError('<new>', '$.scoring.thresholds', 'unsupported result level')

    # The existing scoring validator does not need these optional browser fields.
    _optional_fields(rules, ('survey_id', 'disclaimer_version', 'disclaimer', 'thresholds_status',
                             'confirmation_text', 'urgent_notice'), str, '$')
    for i, block in enumerate(rules['blocks']):
        path = f'$.blocks[{i}]'
        _optional_fields(block, ('title',), str, path)
        _optional_fields(block, ('red_flag', 'interrupt'), bool, path)
        for j, question in enumerate(block['questions']):
            qpath = f'{path}.questions[{j}]'
            _optional_fields(question, ('red_flag',), bool, qpath)
            if ((question['type'] == 'boolean' and 'options' in question)
                    or (question['type'] == 'single_choice' and 'weights' in question)):
                raise RuleConfigError('<new>', qpath, 'options or weights for the wrong question type')
    # JSONB cannot represent NUL, unpaired surrogates or infinity. Also require
    # the complete definition to fit the gRPC representation used by GetSurvey.
    wire = json.dumps(rules, ensure_ascii=False, allow_nan=False).encode()
    if b'\\u0000' in wire:
        raise ValueError('invalid JSONB string')
    Survey().definition.update(rules)
    return rules
