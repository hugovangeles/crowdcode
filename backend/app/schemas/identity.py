import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    username: str = Field(min_length=2, max_length=60)
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    username_or_email: str
    password: str


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    username: str
    full_name: str
    avatar_color: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class OrgCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    slug: str | None = None


class OrgMemberAddRequest(BaseModel):
    email_or_username: str
    role: str = Field(default="developer")


class OrgOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    billing_tier: str
    created_at: datetime

    model_config = {"from_attributes": True}


class RepoConnectRequest(BaseModel):
    provider: str = "local_git"  # local_git (managed) | github | git (any https/ssh remote) | local_path
    repo_name: str = ""  # derived from the URL / folder when empty
    remote_url: str = ""
    local_path: str = ""
    clone_path: str = ""  # optional: where to clone a remote on the backend machine (dev servers only)
    create_repo: bool = False  # local_path only: git init a new repository in that (new/empty/non-git) folder
    default_branch: str = "main"  # "" = the repository's own default branch
    access_token: str = ""
    webhook_secret: str = ""


class ProjectCreateRequest(BaseModel):
    organization_id: uuid.UUID | None = None  # None = the user's own workspace
    name: str = Field(min_length=2, max_length=180)
    description: str = ""
    canonical_branch: str = "main"
    # Connect the repository in the same request: if it fails, no project is created.
    repository: RepoConnectRequest | None = None


class LocalRepoInspectRequest(BaseModel):
    local_path: str


class LocalBrowseRequest(BaseModel):
    path: str = ""


class ProjectUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    status: str | None = None
    execution_mode: str | None = None
    queue_scheduling: str | None = None
    approval_policy: dict[str, Any] | None = None
    auto_analyze: bool | None = None
    require_ai_review_gate: bool | None = None
    preferred_llm_provider: str | None = None
    preferred_coding_agent: str | None = None
    auto_merge: bool | None = None
    conflict_sensitivity: str | None = Field(default=None, pattern="^(strict|balanced|quiet)$")
    ai_budget_per_intent_ntd: float | None = Field(default=None, ge=0, le=100000)
    usd_to_ntd_rate: float | None = Field(default=None, gt=0, le=1000)
    project_rule: str | None = Field(default=None, max_length=50000)


class ProjectMemberAssignRequest(BaseModel):
    email_or_username: str
    roles: list[str] = Field(min_length=1)


class ProjectOut(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    slug: str
    description: str
    status: str
    canonical_branch: str
    version: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
