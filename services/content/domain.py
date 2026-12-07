"""Immutable Content revisions; Protobuf is used only for boundary snapshots."""
from dataclasses import dataclass
from datetime import datetime

from contracts.common.v1 import content_pb2 as content

KINDS = {content.MATERIAL_KIND_ARTICLE: 'article', content.MATERIAL_KIND_DOCTOR_ROUTE: 'doctor_route'}
STATES = {'draft': content.REVIEW_STATUS_DRAFT, 'under_review': content.REVIEW_STATUS_UNDER_REVIEW,
          'approved': content.REVIEW_STATUS_APPROVED, 'published': content.REVIEW_STATUS_PUBLISHED,
          'rejected': content.REVIEW_STATUS_REJECTED}
REVIEWER_LABEL = 'Редакция портала'


class Rejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code.replace('_', ' ').lower())


@dataclass(frozen=True, slots=True)
class Revision:
    material_id: str
    version: int
    body: bytes
    author_id: str
    status: str
    updated_at: datetime
    reviewer_id: str | None = None
    reviewed_at: datetime | None = None
    published_at: datetime | None = None
    reviewer_name: str = REVIEWER_LABEL
    rejection_reason: str = ''

    @property
    def content(self) -> content.ArticleBody:
        # Return a fresh object: mutation by a caller cannot change a saved revision.
        return content.ArticleBody.FromString(self.body)

    @property
    def kind(self) -> str:
        return KINDS[self.content.kind]

    @property
    def entity_type(self) -> str:
        return 'doctor_route' if self.kind == 'doctor_route' else 'knowledge_article'

    @property
    def deleted(self) -> bool:
        return self.status == 'archived'

    @property
    def is_public(self) -> bool:
        return bool(self.status == 'published' and self.reviewer_id and self.reviewed_at
                    and self.published_at and self.content.sources)

    def to_article(self) -> content.Article:
        article = content.Article(content=self.content, author_id=self.author_id,
                                  status=STATES.get(self.status, content.REVIEW_STATUS_DRAFT),
                                  rejection_reason=self.rejection_reason)
        article.reference.article_id, article.reference.version = self.material_id, self.version
        article.updated_at.FromDatetime(self.updated_at)
        if self.reviewer_id:
            article.reviewer.subject_id, article.reviewer.display_name = self.reviewer_id, self.reviewer_name
        if self.reviewed_at:
            article.reviewed_at.FromDatetime(self.reviewed_at)
        if self.published_at:
            article.published_at.FromDatetime(self.published_at)
        return article


@dataclass(frozen=True, slots=True)
class StoredOperation:
    operation_id: str
    command_id: str
    subject_id: str
    fingerprint: bytes
    response: bytes


@dataclass(frozen=True, slots=True)
class Receipt:
    command_id: str
    operation_id: str | None
    fingerprint: bytes | None


@dataclass(frozen=True, slots=True)
class OperationReservation:
    """An old inbox row reserved this operation ID before outcomes were stored."""
    command_id: str
