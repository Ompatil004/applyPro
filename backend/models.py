from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return uuid4().hex[:12]


class JobStatus(str, Enum):
    QUEUED = "QUEUED"
    SCRAPING = "SCRAPING"
    TAILORING = "TAILORING"
    FILLING = "FILLING"
    WAITING_USER = "WAITING_USER"
    READY_TO_SUBMIT = "READY_TO_SUBMIT"
    SUBMITTED = "SUBMITTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class PersonalInfo(BaseModel):
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    phone_country_code: str = "+1"
    address_line1: str = ""
    address_line2: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    country: str = "United States"
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    headline: str = ""
    summary: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class ApplicationDefaults(BaseModel):
    work_authorized: bool = True
    requires_sponsorship: bool = False
    willing_to_relocate: bool = True
    notice_period: str = "2 weeks"
    earliest_start_date: str = ""
    desired_salary: str = ""
    years_of_experience: str = ""
    highest_education: str = "Bachelor's Degree"
    worked_here_before: bool = False
    how_did_you_hear: str = "Company Website"
    gender: str = "Decline to self-identify"
    race_ethnicity: str = "Decline to self-identify"
    veteran_status: str = "I am not a protected veteran"
    disability_status: str = "I do not wish to answer"


class EducationEntry(BaseModel):
    id: str = Field(default_factory=new_id)
    school: str = ""
    degree: str = ""
    field_of_study: str = ""
    start_date: str = ""
    end_date: str = ""
    gpa: str = ""
    location: str = ""
    highlights: list[str] = Field(default_factory=list)


class ExperienceEntry(BaseModel):
    id: str = Field(default_factory=new_id)
    company: str = ""
    title: str = ""
    location: str = ""
    start_date: str = ""
    end_date: str = ""
    current: bool = False
    bullets: list[str] = Field(default_factory=list)


class ProjectEntry(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str = ""
    role: str = ""
    url: str = ""
    tech_stack: list[str] = Field(default_factory=list)
    start_date: str = ""
    end_date: str = ""
    bullets: list[str] = Field(default_factory=list)


class SkillCategory(BaseModel):
    category: str = "Technical Skills"
    items: list[str] = Field(default_factory=list)


class CertificationEntry(BaseModel):
    name: str = ""
    issuer: str = ""
    date: str = ""


class MasterProfile(BaseModel):
    personal: PersonalInfo = Field(default_factory=PersonalInfo)
    defaults: ApplicationDefaults = Field(default_factory=ApplicationDefaults)
    education: list[EducationEntry] = Field(default_factory=list)
    experience: list[ExperienceEntry] = Field(default_factory=list)
    projects: list[ProjectEntry] = Field(default_factory=list)
    skills: list[SkillCategory] = Field(default_factory=list)
    certifications: list[CertificationEntry] = Field(default_factory=list)
    base_resume_filename: Optional[str] = None
    base_resume_raw_text: str = ""
    base_resume_latex: str = ""
    has_master_pdf: bool = False
    updated_at: str = Field(default_factory=utc_now_iso)


class QAEntry(BaseModel):
    id: str = Field(default_factory=new_id)
    question_pattern: str
    answer: str
    category: str = "custom"
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class QACreateRequest(BaseModel):
    question_pattern: str
    answer: str
    category: str = "custom"


class AppSettings(BaseModel):
    provider: Literal["none", "gemini", "openai", "anthropic"] = "none"
    model: str = ""
    api_key: str = ""
    headless: bool = False
    use_system_chrome: bool = True
    slow_mo_ms: int = 80
    default_auto_submit: bool = True
    default_tailor_resume: bool = False
    confidence_threshold: float = 0.78
    pin_enabled: bool = False
    pin_hash: str = ""
    require_pin_on_localhost: bool = False


class AppSettingsUpdate(BaseModel):
    provider: Literal["none", "gemini", "openai", "anthropic"] = "none"
    model: str = ""
    api_key: str = ""
    headless: bool = False
    use_system_chrome: bool = True
    slow_mo_ms: int = 80
    default_auto_submit: bool = True
    default_tailor_resume: bool = False
    confidence_threshold: float = 0.78
    pin_enabled: Optional[bool] = None
    new_pin: str = ""
    clear_pin: bool = False
    require_pin_on_localhost: Optional[bool] = None


class AppSettingsPublic(BaseModel):
    provider: Literal["none", "gemini", "openai", "anthropic"] = "none"
    model: str = ""
    has_api_key: bool = False
    api_key_masked: str = ""
    headless: bool = False
    use_system_chrome: bool = True
    slow_mo_ms: int = 80
    default_auto_submit: bool = True
    default_tailor_resume: bool = False
    confidence_threshold: float = 0.78
    pin_enabled: bool = False
    has_pin: bool = False
    require_pin_on_localhost: bool = False


class PinUnlockRequest(BaseModel):
    pin: str


class BrowserInteractRequest(BaseModel):
    action: Literal["click", "type", "key", "scroll"]
    x: Optional[float] = None
    y: Optional[float] = None
    text: str = ""
    key: str = ""
    delta_y: float = 400.0


class PortalSignInRequest(BaseModel):
    email: str
    password: str
    create_account: bool = False
    auto_resume: bool = True


class PendingQuestion(BaseModel):
    field_id: str
    label: str
    field_type: str = "text"
    required: bool = True
    options: list[str] = Field(default_factory=list)
    suggested_answer: str = ""
    confidence: float = 0.0
    user_answer: Optional[str] = None
    save_to_qa_bank: bool = True


class TailoredResumeData(BaseModel):
    headline: str = ""
    summary: str = ""
    skills: list[SkillCategory] = Field(default_factory=list)
    experience: list[ExperienceEntry] = Field(default_factory=list)
    projects: list[ProjectEntry] = Field(default_factory=list)
    education: list[EducationEntry] = Field(default_factory=list)
    certifications: list[CertificationEntry] = Field(default_factory=list)
    matched_keywords: list[str] = Field(default_factory=list)
    missing_keywords: list[str] = Field(default_factory=list)
    match_score: int = 0
    tailoring_notes: list[str] = Field(default_factory=list)


class JobCreateRequest(BaseModel):
    urls: list[str]
    auto_submit: Optional[bool] = None
    tailor_resume: Optional[bool] = None
    run_immediately: bool = True


class JobLogEntry(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    level: Literal["info", "success", "warning", "error"] = "info"
    message: str


class JobRecord(BaseModel):
    id: str = Field(default_factory=new_id)
    url: str
    title: str = ""
    company: str = ""
    location: str = ""
    platform: str = "Unknown"
    status: JobStatus = JobStatus.QUEUED
    auto_submit: bool = True
    tailor_resume: bool = True
    job_description: str = ""
    match_score: int = 0
    matched_keywords: list[str] = Field(default_factory=list)
    missing_keywords: list[str] = Field(default_factory=list)
    tailoring_notes: list[str] = Field(default_factory=list)
    tailored_resume_json_path: Optional[str] = None
    tailored_resume_pdf_path: Optional[str] = None
    tailored_resume_tex_path: Optional[str] = None
    resume_source_mode: str = ""
    pre_submit_screenshot_path: Optional[str] = None
    screenshot_path: Optional[str] = None
    submitted_url: str = ""
    pause_reason: str = ""
    pending_questions: list[PendingQuestion] = Field(default_factory=list)
    saved_answers: dict[str, str] = Field(default_factory=dict)
    filled_summary: dict[str, str] = Field(default_factory=dict)
    logs: list[JobLogEntry] = Field(default_factory=list)
    error_message: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class ResumeAnswersRequest(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)
    save_to_qa_bank: bool = True
    auto_submit_after_resume: Optional[bool] = None


class TailorPreviewRequest(BaseModel):
    job_title: str = ""
    company: str = ""
    job_description: str
