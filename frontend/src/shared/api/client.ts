import type {
  AiSettings,
  AiSettingsUpdate,
  Answer,
  CabinetPage,
  Dose,
  Notice,
  DiaryData,
  DiaryEntry,
  Regimen,
  Article,
  ArticlePage,
  EditorialBody,
  EditorialTransition,
  CommunityMessage,
  CommunityPage,
  ModerationCase,
  MaterialRevision,
  AuthorMaterial,
  Material,
  MedicalDataPolicy,
  SiteCatalog,
  SiteChange,
  ReportSpec,
  ReportInfo,
  ShareInfo,
  Operation,
  Principal,
  PublicationRestriction,
  Receipt,
  Result,
  ResultRef,
  Revision,
  Screening,
  Start,
  Survey,
} from './contracts'
import { notifySessionChange } from './sessionChange'

const prefix = '/api/v1'
const aiSettingsPath = '/admin/ai-settings'
const sessionHeaders = (session?: string): Record<string, string> =>
  session ? { 'X-Portal-Session': session } : {}
const segment = encodeURIComponent
const resultPath = ({ result_id, version }: ResultRef) =>
  '/results/' + segment(result_id) + '/versions/' + segment(String(version))
const screeningPath = (id: string) => '/screenings/' + segment(id)
const materialsPath = '/content/materials'
const materialPath = (id: string) => materialsPath + '/' + segment(id)
const topicPath = (id: string) => '/community/topics/' + segment(id)

export class BffError extends Error {
  readonly code: string
  readonly status: number
  readonly retryable: boolean

  constructor(
    code: string,
    status = 0,
    retryable = status === 0 || status === 429 || status >= 500,
  ) {
    super(code)
    this.code = code
    this.status = status
    this.retryable = retryable
  }
}

export type Command<T> = (
  signal: AbortSignal,
  onPending: () => void,
) => Promise<T>

function bffPath(path: string) {
  const url = new URL(path, window.location.origin)
  if (
    url.origin !== window.location.origin ||
    !url.pathname.startsWith(prefix + '/') ||
    url.username ||
    url.password ||
    url.hash
  ) {
    throw new BffError('INVALID_BFF_URL', 0, false)
  }
  return url.pathname + url.search
}

function wait(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted()
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', abort)
      resolve()
    }, ms)
    function abort() {
      clearTimeout(timer)
      reject(signal.reason)
    }
    signal.addEventListener('abort', abort, { once: true })
  })
}

export function createBffClient(
  fetcher: typeof fetch = (...args) => fetch(...args),
) {
  async function send(path: string, signal: AbortSignal, init?: RequestInit) {
    const url = bffPath(path)
    let response: Response
    try {
      response = await fetcher(url, {
        ...init,
        credentials: init?.credentials ?? 'include',
        redirect: 'error',
        cache: 'no-store',
        signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
      })
    } catch {
      signal.throwIfAborted()
      throw new BffError('NETWORK_ERROR')
    }
    if (!response.ok) {
      const body = await response.json().catch(() => null)
      if (body?.code === 'SESSION_CHANGED') notifySessionChange()
      throw new BffError(
        typeof body?.code === 'string' ? body.code : 'HTTP_ERROR',
        response.status,
      )
    }
    return response
  }

  let refreshing: Promise<void> | undefined
  let generation = 0
  const expired = (e: unknown) =>
    e instanceof BffError && e.status === 401 && e.code === 'SESSION_REQUIRED'

  async function recover() {
    // A second tab may already have rotated the shared HttpOnly cookies.
    const signal = AbortSignal.timeout(30_000)
    try {
      await send(prefix + '/auth/session', signal)
    } catch (e) {
      if (!expired(e)) throw e
      const refresh = post(
        '/auth/session/refresh',
        undefined,
        crypto.randomUUID(),
      )
      await send(refresh.path, signal, refresh.init)
    }
    generation++
  }

  async function request(
    path: string,
    signal: AbortSignal,
    init?: RequestInit,
  ) {
    const before = generation
    try {
      return await send(path, signal, init)
    } catch (e) {
      if (!expired(e) || path === prefix + '/auth/guest-sessions') throw e
      if (before === generation) {
        refreshing ??= (
          globalThis.navigator?.locks
            ? navigator.locks.request('portal-session-refresh', recover)
            : recover()
        ).finally(() => {
          refreshing = undefined
        })
        await refreshing
      }
      signal.throwIfAborted()
      return send(path, signal, init)
    }
  }

  async function json<T>(response: Response): Promise<T> {
    try {
      return (await response.json()) as T
    } catch {
      throw new BffError('INVALID_RESPONSE')
    }
  }

  function pdf(response: Response) {
    if (response.headers.get('Content-Type') !== 'application/pdf')
      throw new BffError('INVALID_RESPONSE')
    return response.blob()
  }

  const get = async <T>(path: string, signal: AbortSignal, session?: string) =>
    json<T>(
      await request(prefix + path, signal, {
        headers: sessionHeaders(session),
      }),
    )

  function post(path: string, body?: object, key?: string, session?: string) {
    return {
      path: prefix + path,
      init: {
        method: 'POST',
        headers: {
          'X-Portal-Request': '1',
          ...sessionHeaders(session),
          ...(body && { 'Content-Type': 'application/json' }),
          ...(key && { 'Idempotency-Key': key }),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      },
    }
  }

  function command(
    path: string,
    body?: object,
    method = 'POST',
    session?: string,
  ): Command<Operation> {
    const { path: url, init } = post(path, body, crypto.randomUUID(), session)
    init.method = method
    let accepted: { receipt: Receipt; delay: number } | undefined
    return async (signal, onPending) => {
      if (!accepted) {
        const response = await request(url, signal, init)
        if (response.status !== 202) throw new BffError('INVALID_RESPONSE')
        const receipt = await json<Receipt>(response)
        const retryAfter = Number(response.headers.get('Retry-After'))
        accepted = { receipt, delay: retryAfter > 0 ? retryAfter * 1000 : 0 }
      }

      const { receipt } = accepted
      let { delay } = accepted
      const statusUrl = bffPath(receipt.status_url)
      const owners: Record<string, string> = {
        content: 'content',
        community: 'community',
        moderation: 'community',
        screenings: 'screening',
        surveys: 'screening',
        me: 'cabinet',
        reports: path === '/reports' ? 'reporting' : 'files',
      }
      const owner = owners[path.split('/')[1]]
      if (
        !owner ||
        statusUrl !==
          `${prefix}/operations/${owner}/${segment(receipt.operation_id)}`
      ) {
        throw new BffError('INVALID_BFF_URL', 0, false)
      }
      onPending()
      for (let attempt = 0; attempt < 30; attempt += 1) {
        if (delay) await wait(Math.min(delay, 15_000), signal)
        let response: Response
        try {
          response = await request(statusUrl, signal, {
            headers: sessionHeaders(session),
          })
        } catch (error) {
          // Broker acknowledgement can precede the owner's operation commit.
          if (
            !(error instanceof BffError) ||
            error.status !== 404 ||
            error.code !== 'NOT_FOUND'
          )
            throw error
          delay = Math.max(1000, delay)
          continue
        }
        const operation = await json<Operation>(response)
        if (operation.operation_id !== receipt.operation_id)
          throw new BffError('INVALID_RESPONSE')
        switch (operation.state) {
          case 'succeeded':
            return operation
          case 'failed':
          case 'rejected':
            throw new BffError(
              operation.error?.code ?? 'COMMAND_FAILED',
              0,
              false,
            )
          case 'pending':
          case 'processing':
            delay = Math.max(1000, delay)
            break
          default:
            throw new BffError('INVALID_RESPONSE')
        }
      }
      throw new BffError('OPERATION_TIMEOUT')
    }
  }

  function sessionResolver(announceGuest: boolean) {
    const { path, init } = post(
      '/auth/guest-sessions',
      undefined,
      crypto.randomUUID(),
    )
    return async (signal: AbortSignal) => {
      try {
        return await get<Principal>('/auth/session', signal)
      } catch (error) {
        if (!expired(error)) throw error
        const principal = await json<Principal>(
          await request(path, signal, init),
        )
        if (announceGuest) notifySessionChange(true)
        return principal
      }
    }
  }

  return {
    communityTopic: (id: string, signal: AbortSignal, session?: string) =>
      get<CommunityMessage>(topicPath(id), signal, session),
    messages: (
      topic: string | undefined,
      offset: number,
      signal: AbortSignal,
      session?: string,
    ) =>
      get<CommunityPage<CommunityMessage>>(
        (topic ? topicPath(topic) + '/posts' : '/community/topics') +
          '?offset=' +
          offset,
        signal,
        session,
      ),
    moderationCases: (offset: number, session: string, signal: AbortSignal) =>
      get<CommunityPage<ModerationCase>>(
        '/moderation/cases?offset=' + offset,
        signal,
        session,
      ),
    submitMessage: (
      topic: string | undefined,
      body: string,
      title: string,
      session: string,
    ) =>
      topic
        ? command(topicPath(topic) + '/posts', { body }, 'POST', session)
        : command('/community/topics', { title, body }, 'POST', session),
    deleteMessage: (
      topic: string,
      postId: string | undefined,
      reason: string,
      session: string,
    ) =>
      command(
        topicPath(topic) + (postId ? '/posts/' + segment(postId) : ''),
        { reason },
        'DELETE',
        session,
      ),
    flagMessage: (
      target: { kind: 'topic' | 'post'; id: string },
      reason: string,
      session: string,
    ) => command('/community/flags', { target, reason }, 'POST', session),
    decideCase: (
      id: string,
      action: string,
      reason: string,
      expected_version: number,
      session: string,
    ) =>
      command(
        '/moderation/cases/' + segment(id) + '/decision',
        { action, reason, expected_version },
        'PUT',
        session,
      ),
    createReport: (spec: ReportSpec, session?: string) =>
      command('/reports', spec, 'POST', session),
    report: (id: string, signal: AbortSignal) =>
      get<ReportInfo>('/reports/' + segment(id), signal),
    async downloadReport(id: string, signal: AbortSignal) {
      return pdf(
        await request(prefix + '/reports/' + segment(id) + '/pdf', signal),
      )
    },
    issueShare: (id: string) => command('/reports/' + segment(id) + '/shares'),
    share: (id: string, share: string, signal: AbortSignal) =>
      get<ShareInfo>(
        '/reports/' + segment(id) + '/shares/' + segment(share),
        signal,
      ),
    revokeShare: (id: string, share: string) =>
      command(
        '/reports/' + segment(id) + '/shares/' + segment(share),
        undefined,
        'DELETE',
      ),
    async redeemShare(token: string, signal: AbortSignal) {
      const { path, init } = post('/shared-reports/download', { token })
      return pdf(await send(path, signal, { ...init, credentials: 'omit' }))
    },
    ensureSession: (): Command<Principal> => sessionResolver(true),
    principal: (signal: AbortSignal) => get<Principal>('/auth/session', signal),
    medicalDataPolicy: (signal: AbortSignal) =>
      get<MedicalDataPolicy>('/auth/medical-data-policy', signal),
    async registerPatient(
      email: string,
      password: string,
      version: string,
      key: string,
      signal: AbortSignal,
    ) {
      const { path, init } = post(
        '/auth/registrations',
        {
          email,
          password,
          medical_data_consent: { accepted: true, version },
        },
        key,
      )
      async function registerGuest() {
        const current = await sessionResolver(false)(signal)
        if (current.kind !== 'guest') {
          notifySessionChange(true)
          throw new BffError('SESSION_CHANGED', 409)
        }
        return send(path, signal, init)
      }
      let response: Response
      try {
        response = await registerGuest()
      } catch (error) {
        if (!expired(error)) throw error
        response = await registerGuest()
      }
      const principal = await json<Principal>(response)
      notifySessionChange(true)
      return principal
    },
    async signIn(email: string, password: string, signal: AbortSignal) {
      const { path, init } = post('/auth/session', { email, password })
      const principal = await json<Principal>(await send(path, signal, init))
      notifySessionChange(true)
      return principal
    },
    async setRole(
      session: string,
      email: string,
      role: string,
      signal: AbortSignal,
    ) {
      const { path, init } = post(
        '/admin/account-role',
        { email, role },
        undefined,
        session,
      )
      await request(path, signal, { ...init, method: 'PUT' })
    },
    async acceptMedicalConsent(
      session: string,
      version: string,
      signal: AbortSignal,
    ) {
      const { path, init } = post(
        '/me/medical-data-consent',
        { accepted: true, version },
        undefined,
        session,
      )
      await request(path, signal, { ...init, method: 'PUT' })
      notifySessionChange(true)
    },
    async withdrawConsent(session: string, signal: AbortSignal) {
      await request(prefix + '/me/medical-data-consent', signal, {
        method: 'DELETE',
        headers: { 'X-Portal-Request': '1', ...sessionHeaders(session) },
      })
      notifySessionChange(true)
    },
    async signOut(session: string, signal: AbortSignal) {
      await request(prefix + '/auth/session', signal, {
        method: 'DELETE',
        headers: { 'X-Portal-Request': '1', ...sessionHeaders(session) },
      })
      notifySessionChange(true)
    },
    updatePersonalInformation: (
      session: string,
      patch: {
        first_name?: string
        last_name?: string
        email?: string
        snils?: string | null
      },
    ) => command('/me/personal-information/edit', patch, 'PUT', session),
    finishProfile: (
      session: string,
      diagnosis: string | null,
      reminders: { enabled: boolean; timezone: string; channels: string[] },
    ) =>
      command(
        '/me/onboarding',
        { diagnosis, reminders, medications: [] },
        'PUT',
        session,
      ),
    addMedication: (
      session: string,
      name: string,
      dose_text: string,
      time: string,
      starts_on: string,
    ) =>
      command(
        '/me/medications',
        {
          name,
          dose_text,
          local_times: [time],
          starts_on,
        },
        'POST',
        session,
      ),
    saveMedication: (session: string, id: string, body: Regimen) =>
      command(
        '/me/medications' + (id ? '/' + segment(id) : ''),
        body,
        id ? 'PUT' : 'POST',
        session,
      ),
    stopMedication: (session: string, id: string) =>
      command('/me/medications/' + segment(id), undefined, 'DELETE', session),
    doses: (session: string, offset: number, signal: AbortSignal, day = '') =>
      get<CabinetPage<Dose>>(
        '/me/doses?offset=' +
          offset +
          (day
            ? '&from_date=' + segment(day) + '&to_date=' + segment(day)
            : ''),
        signal,
        session,
      ),
    markDose: (session: string, id: string, status: 'taken' | 'missed') =>
      command(
        '/me/doses/' + segment(id) + '/intake',
        { status },
        'PUT',
        session,
      ),
    diary: (session: string, offset: number, signal: AbortSignal) =>
      get<CabinetPage<DiaryEntry>>(
        '/me/diary-entries?offset=' + offset,
        signal,
        session,
      ),
    saveDiary: (session: string, id: string, body: DiaryData) =>
      command(
        '/me/diary-entries' + (id ? '/' + segment(id) : ''),
        body,
        id ? 'PUT' : 'POST',
        session,
      ),
    deleteDiary: (session: string, id: string) =>
      command('/me/diary-entries/' + segment(id), undefined, 'DELETE', session),
    saveSettings: (session: string, enabled: boolean, timezone: string) =>
      command(
        '/me/reminder-settings',
        { enabled, timezone, channels: enabled ? ['in_app'] : [] },
        'PUT',
        session,
      ),
    notices: (session: string, offset: number, signal: AbortSignal) =>
      get<CabinetPage<Notice>>(
        '/me/notifications?offset=' + offset,
        signal,
        session,
      ),
    readNotice: (session: string, id: string) =>
      command(
        '/me/notifications/' + segment(id) + '/read',
        undefined,
        'PUT',
        session,
      ),
    profile: (session: string, signal: AbortSignal) =>
      get<{
        name?: string
        first_name?: string | null
        last_name?: string | null
        email?: string | null
        completed: boolean
        reminders: { enabled: boolean; timezone: string; channels: string[] }
        diagnosis: string | null
        snils: string | null
        medications: {
          medication_id: string
          regimen: Regimen
        }[]
      }>('/me/onboarding', signal, session),
    history: (session: string, offset: number, signal: AbortSignal) =>
      get<{ items: Result[]; total: number; limit: number }>(
        '/me/screening-results?limit=20&offset=' + offset,
        signal,
        session,
      ),
    survey: (signal: AbortSignal, id = 'current', weights?: string) =>
      get<Survey>(
        '/surveys/' +
          segment(id) +
          (weights === undefined ? '' : '?weights_version=' + segment(weights)),
        signal,
      ),
    screening: (id: string, signal: AbortSignal) =>
      get<Screening>(screeningPath(id), signal),
    publishSurvey: (
      session: string,
      definition: string,
      version: string,
      disclaimer: string,
    ) =>
      command(
        '/surveys/publications',
        {
          definition_json: definition,
          disclaimer_version: version,
          disclaimer,
        },
        'POST',
        session,
      ),
    start: (body: Start) => command('/screenings', body),
    answer: (id: string, body: Answer) =>
      command(screeningPath(id) + '/answers', body),
    continueScreening: (id: string, body: Revision) =>
      command(screeningPath(id) + '/continuations', body),
    abandon: (id: string, body: Revision) =>
      command(screeningPath(id) + '/abandonments', body),
    complete: (id: string, body: Revision) =>
      command(screeningPath(id) + '/completions', body),
    result: (ref: ResultRef, signal: AbortSignal) =>
      get<Result>(resultPath(ref), signal),
    site: async (signal: AbortSignal) =>
      (
        await json<{ settings: SiteCatalog }>(
          await send(prefix + '/content/site-settings', signal, {
            credentials: 'omit',
          }),
        )
      ).settings,
    aiSettings: (session: string, signal: AbortSignal) =>
      get<AiSettings>(aiSettingsPath, signal, session),
    updateAiSettings: async (
      session: string,
      body: AiSettingsUpdate,
      signal: AbortSignal,
    ) => {
      const { path, init } = post(aiSettingsPath, body, undefined, session)
      await request(path, signal, { ...init, method: 'PUT' })
    },
    publishSetting: (session: string, setting: SiteChange) =>
      command('/content/site-settings', setting, 'POST', session),
    accounts: (
      session: string,
      email: string,
      role: string,
      offset: number,
      signal: AbortSignal,
    ) => {
      const q = new URLSearchParams({ limit: '20', offset: String(offset) })
      if (email) q.set('email', email)
      if (role) q.set('role', role)
      return get<
        CabinetPage<{
          id: string
          role: string
          publication_restriction: PublicationRestriction
        }>
      >('/admin/accounts?' + q, signal, session)
    },
    setPublicationRestriction(
      session: string,
      id: string,
      active: boolean,
      reason: string,
    ): Command<PublicationRestriction> {
      const { path, init } = post(
        '/admin/accounts/' + segment(id) + '/publication-restriction',
        { active, reason },
        crypto.randomUUID(),
        session,
      )
      return async (signal) =>
        json<PublicationRestriction>(
          await request(path, signal, { ...init, method: 'PUT' }),
        )
    },
    myMaterials: (
      session: string,
      status: AuthorMaterial['status'] | '',
      offset: number,
      signal: AbortSignal,
    ) => {
      const query = new URLSearchParams({ limit: '20', offset: String(offset) })
      if (status) query.set('status', status)
      return get<CabinetPage<AuthorMaterial>>(
        materialsPath + '?' + query,
        signal,
        session,
      )
    },
    authorContent: (
      session: string,
      id: string,
      offset: number,
      signal: AbortSignal,
    ) =>
      get<
        CabinetPage<{
          id: string
          kind: string
          title: string
          body: string
          status: string
          topic_id?: string
        }>
      >(
        '/admin/accounts/' + segment(id) + '/content?limit=20&offset=' + offset,
        signal,
        session,
      ),
    reviewQueue: (session: string, offset: number, signal: AbortSignal) =>
      get<{
        items: {
          material_id: string
          title: string
          status: 'approved' | 'under_review'
        }[]
        total: number
      }>('/content/review-queue?limit=20&offset=' + offset, signal, session),
    material: (
      session: string,
      id: string,
      version: number | undefined,
      signal: AbortSignal,
    ) =>
      get<MaterialRevision>(
        materialPath(id) +
          (version === undefined ? '' : '/versions/' + version),
        signal,
        session,
      ),
    createMaterial: (session: string, content: EditorialBody) =>
      command(materialsPath, { content }, 'POST', session),
    updateMaterial: (
      session: string,
      r: MaterialRevision,
      content: EditorialBody,
    ) =>
      command(
        materialPath(r.material_id),
        { content, expected_version: r.version },
        'PUT',
        session,
      ),
    transitionMaterial: (
      session: string,
      r: MaterialRevision,
      transition: EditorialTransition,
      reason?: string,
    ) =>
      command(
        materialPath(r.material_id) +
          (transition === 'delete' ? '' : '/' + transition),
        {
          expected_version: r.version,
          ...(transition === 'rejections' ? { reason } : {}),
        },
        transition === 'delete' ? 'DELETE' : 'POST',
        session,
      ),
    articles: (offset: number, signal: AbortSignal) =>
      get<ArticlePage>('/knowledge-base/articles?offset=' + offset, signal),
    article: (slug: string, signal: AbortSignal) =>
      get<Article>('/knowledge-base/articles/' + segment(slug), signal),
    articleMaterialId: (slug: string, session: string, signal: AbortSignal) =>
      get<{ material_id: string }>(
        '/admin/articles/' + segment(slug) + '/material-id',
        signal,
        session,
      ),
    doctorRoute: (signal: AbortSignal) =>
      get<Material>('/doctor-route', signal),
  }
}

export const bff = createBffClient()
