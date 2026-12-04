import unittest
from contracts.grpc.v1 import iam_pb2 as api
from ..sessions import can_access, can_access_document


class Policy(unittest.TestCase):
    def test_role_owner_and_action_are_all_required(self):
        for role in (None, api.USER_ROLE_PATIENT, api.USER_ROLE_EDITOR, api.USER_ROLE_ADMIN):
            with self.subTest(role=role):
                p = api.Principal(is_guest=role is None, roles=[] if role is None else [role], has_medical_consent=role == api.USER_ROLE_PATIENT)
                p.actor.subject_id = 'one'
                self.assertEqual(can_access(p, 'getExactResult', 'result', 'r', 'one'), role in (None, api.USER_ROLE_PATIENT))
                self.assertEqual(can_access(p, 'listMedications', 'cabinet', 'one', 'one'), role == api.USER_ROLE_PATIENT)
                self.assertFalse(can_access(p, 'getExactResult', 'result', 'r', 'two'))
                self.assertFalse(can_access(p, 'listMedications', 'cabinet', 'two', 'one'))
                self.assertFalse(can_access(p, 'unknown', 'result', 'r', 'one'))
                p.has_medical_consent = False
                self.assertFalse(can_access(p, 'listMedications', 'cabinet', 'one', 'one'))

    def test_documents_require_owner_and_current_role(self):
        request = api.CheckAccessRequest(action='downloadFile', resource_owner_subject_id='owner')
        request.resource.resource_type = 'result'
        request.resource.version = 2
        principal = api.Principal(is_guest=True)
        principal.actor.subject_id = 'owner'
        self.assertTrue(can_access_document(principal, request))
        request.resource_owner_subject_id = 'another owner'
        self.assertFalse(can_access_document(principal, request))
        request.resource_owner_subject_id = 'owner'
        principal.is_guest = False
        for role in (api.USER_ROLE_ADMIN, api.USER_ROLE_EDITOR, api.USER_ROLE_PATIENT):
            with self.subTest(role=role):
                principal.roles[:] = [role]
                principal.has_medical_consent = False
                self.assertFalse(can_access_document(principal, request))
                principal.has_medical_consent = True
                self.assertEqual(can_access_document(principal, request), role == api.USER_ROLE_PATIENT)
        request.resource.version = 0
        self.assertFalse(can_access_document(principal, request))

    def test_only_patient_with_consent_can_update_own_personal_information(self):
        principal = api.Principal(roles=[api.USER_ROLE_PATIENT], has_medical_consent=True)
        principal.actor.subject_id = 'patient'
        self.assertTrue(can_access(principal, 'updatePersonalInformation', 'cabinet', 'patient', 'patient'))
        self.assertFalse(can_access(principal, 'updatePersonalInformation', 'cabinet', 'other', 'other'))
        principal.has_medical_consent = False
        self.assertFalse(can_access(principal, 'updatePersonalInformation', 'cabinet', 'patient', 'patient'))
        principal.is_guest = True
        principal.roles[:] = []
        self.assertFalse(can_access(principal, 'updatePersonalInformation', 'cabinet', 'patient', 'patient'))
