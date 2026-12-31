export type JobStatus =
  | "QUEUED"
  | "SCRAPING"
  | "TAILORING"
  | "FILLING"
  | "WAITING_USER"
  | "READY_TO_SUBMIT"
  | "SUBMITTED"
  | "FAILED"
  | "CANCELLED";

export interface PersonalInfo {
  first_name: string;
  last_name: string;
  email: string;
  phone: string;
  phone_country_code: string;
  address_line1: string;
  address_line2: string;
  city: string;
  state: string;
  postal_code: string;
  country: string;
  linkedin_url: string;
  github_url: string;
  portfolio_url: string;
  headline: string;
  summary: string;
}

export interface ApplicationDefaults {
  work_authorized: boolean;
  requires_sponsorship: boolean;
  willing_to_relocate: boolean;
  notice_period: string;
  earliest_start_date: string;
  desired_salary: string;
  years_of_experience: string;
  highest_education: string;
  worked_here_before: boolean;
  how_did_you_hear: string;
  gender: string;
  race_ethnicity: string;
  veteran_status: string;
  disability_status: string;
}

export interface EducationEntry {
  id: string;
  school: string;
  degree: string;
  field_of_study: string;
  start_date: string;
  end_date: string;
  gpa: string;
  location: string;
  highlights: string[];
}

export interface ExperienceEntry {
  id: string;
  company: string;
  title: string;
  location: string;
  start_date: string;
  end_date: string;
  current: boolean;
  bullets: string[];
}

export interface ProjectEntry {
  id: string;
  name: string;
  role: string;
  url: string;
  tech_stack: string[];
  start_date: string;
  end_date: string;
  bullets: string[];
}

export interface SkillCategory {
  category: string;
  items: string[];
}

export interface CertificationEntry {
  name: string;
  issuer: string;
  date: string;
}

export interface MasterProfile {
  personal: PersonalInfo;
  defaults: ApplicationDefaults;
  education: EducationEntry[];
  experience: ExperienceEntry[];
  projects: ProjectEntry[];
  skills: SkillCategory[];
  certifications: CertificationEntry[];
  base_resume_filename?: string | null;
  base_resume_raw_text: string;
  base_resume_latex?: string;
  has_master_pdf?: boolean;
  updated_at: string;
}

export interface QAEntry {
  id: string;
  question_pattern: string;
  answer: string;
  category: string;
  created_at: string;
  updated_at: string;
}

export interface AppSettingsPublic {
  provider: "none" | "gemini" | "openai" | "anthropic";
  model: string;
  has_api_key: boolean;
  api_key_masked: string;
  headless: boolean;
  use_system_chrome: boolean;
  slow_mo_ms: number;
  default_auto_submit: boolean;
  default_tailor_resume: boolean;
  confidence_threshold: number;
  pin_enabled: boolean;
  has_pin: boolean;
  require_pin_on_localhost: boolean;
}

export interface AppSettingsPayload {
  provider: "none" | "gemini" | "openai" | "anthropic";
  model: string;
  api_key: string;
  headless: boolean;
  use_system_chrome: boolean;
  slow_mo_ms: number;
  default_auto_submit: boolean;
  default_tailor_resume: boolean;
  confidence_threshold: number;
  pin_enabled?: boolean;
  new_pin?: string;
  clear_pin?: boolean;
  require_pin_on_localhost?: boolean;
}

export interface AuthStatus {
  locked: boolean;
  pin_enabled: boolean;
  has_pin: boolean;
  is_localhost: boolean;
  require_pin_on_localhost: boolean;
}

export interface NetworkEndpoint {
  ip: string;
  label: string;
  url: string;
  qr_svg: string;
}

export interface NetworkInfoResponse {
  port: number;
  localhost_url: string;
  public_origin?: string;
  cloud_mode?: boolean;
  storage?: StorageStatus;
  endpoints: NetworkEndpoint[];
}

export interface StorageStatus {
  backend: "sqlite" | "postgres" | "mongodb";
  persistent: boolean;
  label: string;
}

export interface PendingQuestion {
  field_id: string;
  label: string;
  field_type: string;
  required: boolean;
  options: string[];
  suggested_answer: string;
  confidence: number;
  user_answer?: string | null;
  save_to_qa_bank: boolean;
}

export interface JobLogEntry {
  timestamp: string;
  level: "info" | "success" | "warning" | "error";
  message: string;
}

export interface JobRecord {
  id: string;
  url: string;
  title: string;
  company: string;
  location: string;
  platform: string;
  status: JobStatus;
  auto_submit: boolean;
  tailor_resume: boolean;
  job_description: string;
  match_score: number;
  matched_keywords: string[];
  missing_keywords: string[];
  tailoring_notes: string[];
  tailored_resume_json_path?: string | null;
  tailored_resume_pdf_path?: string | null;
  tailored_resume_tex_path?: string | null;
  resume_source_mode?: string;
  pre_submit_screenshot_path?: string | null;
  screenshot_path?: string | null;
  submitted_url?: string;
  pause_reason: string;
  pending_questions: PendingQuestion[];
  saved_answers?: Record<string, string>;
  filled_summary: Record<string, string>;
  logs: JobLogEntry[];
  error_message: string;
  created_at: string;
  updated_at: string;
}

export interface TailoredResumeData {
  headline: string;
  summary: string;
  skills: SkillCategory[];
  experience: ExperienceEntry[];
  projects: ProjectEntry[];
  education: EducationEntry[];
  certifications: CertificationEntry[];
  matched_keywords: string[];
  missing_keywords: string[];
  match_score: number;
  tailoring_notes: string[];
}
