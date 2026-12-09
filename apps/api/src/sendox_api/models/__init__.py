"""SQLAlchemy models.

Imported for their side effect of registering with `Base.metadata`, which is what
Alembic autogenerate and the RLS coverage test both read.
"""

from sendox_api.models.audit import AuditLog
from sendox_api.models.auth_token import EmailToken
from sendox_api.models.base import Base, TenantScoped
from sendox_api.models.brand import BrandPage, BrandProfile, BrandTone
from sendox_api.models.brand_analysis import BrandAnalysis
from sendox_api.models.brand_asset import BrandAsset
from sendox_api.models.brand_kit import BrandKitRow
from sendox_api.models.contact import (
    Collection,
    ConsentState,
    Contact,
    Event,
    EventType,
    Product,
)
from sendox_api.models.email_render import EmailRender, EmailReview, LayoutChoiceSource
from sendox_api.models.email_template import EmailTemplate
from sendox_api.models.invitation import Invitation
from sendox_api.models.job import Job, JobState
from sendox_api.models.library_import import ImportKind, ImportStatus, LibraryImport
from sendox_api.models.library_import_log import LibraryImportLog
from sendox_api.models.llm_reply import LlmReply
from sendox_api.models.membership import MemberRole, Membership
from sendox_api.models.message import Message, MessageChannel, MessageStatus
from sendox_api.models.prompt_log import PromptLog, PromptStatus
from sendox_api.models.send import TERMINAL, RunStatus, Send, SendRun, SendStatus
from sendox_api.models.sending_domain import DomainStatus, SendingDomain
from sendox_api.models.shopify_store import ShopifyStore
from sendox_api.models.tenant import Tenant
from sendox_api.models.tracking import EventKind, TrackedLink, TrackingEvent
from sendox_api.models.user import User
from sendox_api.models.validation import Validation, Verdict

__all__ = [
    "TERMINAL",
    "AuditLog",
    "Base",
    "BrandAnalysis",
    "BrandAsset",
    "BrandKitRow",
    "BrandPage",
    "BrandProfile",
    "BrandTone",
    "Collection",
    "ConsentState",
    "Contact",
    "DomainStatus",
    "EmailRender",
    "EmailReview",
    "EmailTemplate",
    "EmailToken",
    "Event",
    "EventKind",
    "EventType",
    "ImportKind",
    "ImportStatus",
    "Invitation",
    "Job",
    "JobState",
    "LayoutChoiceSource",
    "LibraryImport",
    "LibraryImportLog",
    "LlmReply",
    "MemberRole",
    "Membership",
    "Message",
    "MessageChannel",
    "MessageStatus",
    "Product",
    "PromptLog",
    "PromptStatus",
    "RunStatus",
    "Send",
    "SendRun",
    "SendStatus",
    "SendingDomain",
    "ShopifyStore",
    "Tenant",
    "TenantScoped",
    "TrackedLink",
    "TrackingEvent",
    "User",
    "Validation",
    "Verdict",
]
