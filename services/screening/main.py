import asyncio
import os

from grpc import StatusCode
from pg8000.exceptions import Error as DatabaseError
from contracts.common.v1 import metadata_pb2 as metadata
from contracts.common.v1.screening_pb2 import Survey
from contracts.grpc.v1 import screening_pb2_grpc as rpc, screening_pb2 as queries
from runtime import serve
from .commands import consume

from .identity import check_read, principal_for
from .postgres_store import PostgresScreeningStore, connect_screening
from .storage import ResultSnapshotUnavailable, StoredOperation
from .workflow import ScreeningWorkflow, result_message, session_message


def survey_message(data, disclaimer, disclaimer_version):
    survey = Survey(disclaimer=disclaimer, disclaimer_version=disclaimer_version)
    survey.reference.survey_id = data['id']
    survey.reference.weights_version = data['weights_version']
    survey.definition.update(data)
    return survey


class Screening(rpc.ScreeningQueryServiceServicer):
    """Read the same owner store used for transactional command execution."""

    def __init__(self, workflow: ScreeningWorkflow, default_survey: str):
        self.workflow = workflow
        self.default_survey = default_survey

    async def _read(self, query, context):
        def read_transaction():
            with self.workflow.storage.read_transaction() as transaction:
                return query(transaction)

        try:
            return await asyncio.to_thread(read_transaction)
        except (DatabaseError, OSError):
            await context.abort(StatusCode.UNAVAILABLE, 'Screening storage unavailable.')

    async def _read_result(self, query, subject, context):
        try:
            return await self._read(query, context)
        except ResultSnapshotUnavailable as error:
            await self._check_owner(error, subject, context)
            await context.abort(StatusCode.FAILED_PRECONDITION, str(error))

    async def GetSurvey(self, request, context):
        if context.auth_context().get('x509_common_name') != [b'bff']:
            await context.abort(StatusCode.PERMISSION_DENIED, 'BFF client certificate required.')
        return await self._survey(request, context)

    async def _survey(self, request, context):
        survey_id = request.survey_id or self.default_survey
        version = request.weights_version if request.HasField('weights_version') else None
        try:
            questionnaire = await self._read(lambda transaction: transaction.get_questionnaire(survey_id, version), context)
        except KeyError:
            await context.abort(StatusCode.NOT_FOUND, 'Survey version was not found.')
        return survey_message(questionnaire.rules, questionnaire.disclaimer, questionnaire.disclaimer_version)

    async def GetSession(self, request, context):
        subject = await self._subject(request.context, context)
        session, result = await self._read_result(lambda tx: (
            tx.get_session(request.session_id), tx.get_latest_result(request.session_id)), subject, context)
        await self._check_owner(session, subject, context)
        await check_read(request.context, context, 'getScreening', 'screening', request.session_id, subject)
        message = session_message(session)
        if result is not None:
            message.result.result_id, message.result.version = result.result_id, result.version
        return message

    async def GetSessionResult(self, request, context):
        subject = await self._subject(request.context, context)
        session, result = await self._read_result(lambda transaction: (
            transaction.get_session(request.session_id),
            transaction.get_latest_result(request.session_id),
        ), subject, context)
        await self._check_owner(session, subject, context)
        await check_read(request.context, context, 'getLatestResult', 'screening', request.session_id, subject)
        if result is None:
            await context.abort(StatusCode.FAILED_PRECONDITION, 'Screening result is not ready.')
        return result_message(result)

    async def GetResult(self, request, context):
        subject = await self._subject(request.context, context, exact_result=True)
        if not request.result.result_id or not request.result.version:
            await context.abort(StatusCode.INVALID_ARGUMENT, 'An exact result version is required.')
        result = await self._read_result(
            lambda transaction: transaction.get_result(request.result.result_id, request.result.version),
            subject, context,
        )
        await self._check_owner(result, subject, context)
        await check_read(request.context, context, 'getExactResult', 'result', result.result_id, subject, result.version)
        return result_message(result)

    async def ListResults(self, request, context):
        actor = await principal_for(context, patient_only=True)
        if request.context.actor != actor:
            await context.abort(StatusCode.PERMISSION_DENIED, 'Actor mismatch.')
        if not 1 <= request.limit <= 100 or request.offset > 2**63 - 1:
            await context.abort(StatusCode.INVALID_ARGUMENT, 'Invalid page size.')
        total, items = await self._read(lambda tx: tx.list_results(actor.subject_id, request.limit, request.offset), context)
        await check_read(request.context, context, 'listScreeningResults', 'cabinet', actor.subject_id, actor.subject_id)
        return queries.ResultPage(total=total, items=[result_message(r) for r in items])

    async def GetOperation(self, request, context):
        subject = await self._subject(request.context, context, operation=True)
        operation = await self._read(lambda transaction: transaction.get_operation(request.operation_id), context)
        if not isinstance(operation, StoredOperation):
            await context.abort(StatusCode.NOT_FOUND, 'Screening resource was not found.')
        await self._check_owner(operation, subject, context)
        await check_read(request.context, context, 'getOperation',
                         'survey_publication' if operation.publication else 'operation', request.operation_id, subject)
        return metadata.Operation.FromString(operation.response)

    @staticmethod
    async def _subject(request_context, context, *, exact_result=False, operation=False):
        actor = await principal_for(context, exact_result=exact_result, operation=operation)
        if request_context.actor != actor:
            await context.abort(StatusCode.PERMISSION_DENIED, 'Actor mismatch.')
        return actor.subject_id

    @staticmethod
    async def _check_owner(record, subject, context):
        if record is None:
            await context.abort(StatusCode.NOT_FOUND, 'Screening resource was not found.')
        if record.subject_id != subject:
            await context.abort(StatusCode.PERMISSION_DENIED, 'Screening resource access denied.')


async def main():
    workflow = ScreeningWorkflow(PostgresScreeningStore(connect_screening))
    screening = Screening(workflow, os.getenv('SCREENING_DEFAULT_SURVEY', 'rheuma_screening_v1'))
    async with asyncio.TaskGroup() as group:
        worker = group.create_task(consume(workflow))
        try:
            await serve('screening', rpc.add_ScreeningQueryServiceServicer_to_server, screening, private_tls=True)
        finally:
            worker.cancel()


if __name__ == '__main__':
    asyncio.run(main())
