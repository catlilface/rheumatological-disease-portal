// Browser-facing subset of contracts/http/bff-v1.openapi.yaml and schemas.yaml.
export type ReportSection = 'diary' | 'medications' | 'intakes'
export type ReportSpec =
  | { kind: 'screening'; result: ResultRef }
  | {
      kind: 'doctor'
      from_date: string
      to_date: string
      sections: ReportSection[]
    }
export type ReportInfo = {
  report_id: string
  specification: ReportSpec
  status: string
}
export type ShareInfo = {
  share_id: string
  report_id: string
  issued_at: string
  expires_at: string
  url: string
}
export type AnswerValue = boolean | string
export type Question = {
  code: string
  text: string
  required: boolean
  red_flag: boolean
} & (
  | { type: 'boolean'; weights?: Record<'yes' | 'no', number> }
  | {
      type: 'single_choice'
      options: { value: string; label: string; weight: number }[]
    }
)

type Disclaimer = { disclaimer: string; disclaimer_version: string }
type SurveyRef = { survey_id: string; weights_version: string }
type ThresholdsStatus = 'draft' | 'approved'
export type Survey = SurveyRef &
  Disclaimer & {
    thresholds_status: ThresholdsStatus
    confirmation_text: string
    urgent_notice: string
    blocks: {
      code: string
      title: string
      red_flag: boolean
      interrupt: boolean
      questions: Question[]
    }[]
    scoring: {
      sum_blocks: string[]
      thresholds: Record<'low' | 'medium' | 'high', [number, number | null]>
      red_flag_overrides: true
    }
  }

export type Start = SurveyRef &
  Pick<Disclaimer, 'disclaimer_version'> & { disclaimer_accepted: true }
export type Revision = { expected_session_version: number }
export type Answer = Revision & { question_code: string; value: AnswerValue }
export type ResultRef = { result_id: string; version: number }
export type Screening = SurveyRef &
  Disclaimer & {
    screening_id: string
    version: number
    status: 'in_progress' | 'completed' | 'abandoned'
    interrupted_by_red_flag: boolean
    answers: Omit<Answer, 'expected_session_version'>[]
    result: ResultRef | null
  }

export type Result = SurveyRef &
  Disclaimer &
  ResultRef & {
    screening_id: string
    thresholds_status: ThresholdsStatus
    risk_level: 'low' | 'medium' | 'high' | 'red_flag'
    red_flag: boolean
    red_flag_codes: string[]
    score: number | null
    scoring_complete: boolean
    block_scores: Record<string, number>
    contributing_answers: {
      block_code: string
      question_code: string
      label: string
      value: AnswerValue
      weighted_score: number
    }[]
    recommendations: { code: string; text: string }[]
  }

type Reviewed = {
  title: string
  version: number
  reviewer: { display_name: string }
  published_at: string
}
export type Material = Reviewed & {
  body_markdown: string
  sources: { title: string; url: string }[]
}
type ArticleSummary = Reviewed & {
  slug: string
  section: 'diseases' | 'medications' | 'special_situations'
  summary: string
  disease_tag?: string
}
export type Article = ArticleSummary & Material & { template_version: string }
export type ArticlePage = {
  items: ArticleSummary[]
  total: number
  offset: number
  limit: number
}

export type EditorialBody = {
  kind: 'article' | 'doctor_route'
  slug: string
  editorial_code: string
  source_version: string
  section: ArticleSummary['section'] | ''
  disease_tag: string
  title: string
  summary: string
  body_markdown: string
  template_version: string
  sources: Material['sources']
}
export type MaterialRevision = {
  material_id: string
  version: number
  status: 'draft' | 'under_review' | 'approved' | 'published' | 'rejected'
  rejection_reason?: string
  content: Omit<EditorialBody, 'source_version'> & {
    source_version: string | null
  }
}
export type EditorialTransition =
  | 'submissions'
  | 'approvals'
  | 'publications'
  | 'unpublications'
  | 'delete'
  | 'rejections'

export type AuthorMaterial = {
  id: string
  kind: 'article' | 'doctor_route'
  title: string
  body: string
  status: MaterialRevision['status']
  version: number
  updated_at: string
  rejection_reason: string
}

export type Regimen = {
  name: string
  dose_text: string
  local_times: string[]
  starts_on: string
  ends_on?: string
}
export type DiaryData = {
  entry_date: string
  pain_vas: number
  stiffness_minutes: number
  swollen_joint_count: number
  tender_joint_count: number
  fatigue: number
  flare: boolean
  notes?: string
}
export type CabinetPage<T> = {
  items: T[]
  limit: number
  offset: number
  total: number
}
export type Dose = {
  dose_id: string
  medication_id: string
  scheduled_at: string
  status: 'scheduled' | 'taken' | 'missed'
}
export type Notice = {
  notification_id: string
  text: string
  created_at: string
  read: boolean
}
export type DiaryEntry = { entry_id: string; data: DiaryData }
export type SiteCatalog = Record<
  string,
  { id: string; version: number; value: string }
>
export type SiteChange = { field: string; expected_version: number } & (
  { value: string } | { file: string }
)

export type AiConfiguration = {
  enabled: boolean
  hostname: string
  model: string
  timeout_seconds: number
  max_output_tokens: number
  max_history_pairs: number
  max_context_chars: number
}
export type AiSettings = AiConfiguration & { has_api_key: boolean }
export type AiSettingsUpdate = AiConfiguration & { api_key?: string }

export type Principal = {
  has_medical_consent: boolean
  kind: 'guest' | 'member' | 'staff'
  roles: string[]
  session_id: string
  session_expires_at: string
  publication_restriction: PublicationRestriction
}
export type PublicationRestriction =
  | { active: false; reason: null; since: null }
  | { active: true; reason: string; since: string }
export type CommunityMessage = {
  topic_id: string
  post_id?: string
  title?: string
  body: string
  author_alias: string
  is_own?: boolean
  created_at: string
}
export type ModerationCase = {
  case_id: string
  kind: 'submission' | 'complaint'
  version: number
  body: string
  title?: string
  reason?: string
  author_id: string
  target?: { kind: 'topic' | 'post'; id: string }
}
export type CommunityPage<T> = {
  items: T[]
  limit: number
  offset: number
  total: number
}
export type Receipt = { operation_id: string; status_url: string }
export type Operation = {
  operation_id: string
  state: 'pending' | 'processing' | 'succeeded' | 'rejected' | 'failed'
  resources: { resource_type: string; resource_id: string; version?: number }[]
  updated_at: string
  error?: { code: string; message: string }
}

export type MedicalDataPolicy = {
  version: string
  text: string
  document_url: string
}
