import { createApp, reactive, computed, onMounted, watch } from "vue"

const WINDOW_OPTIONS = [
  { label: "4h", hours: 4 },
  { label: "24h", hours: 24 },
  { label: "7d", hours: 24 * 7 },
]

const STATUS_FILTERS = [
  { key: "attention", label: "异常/停滞" },
  { key: "active", label: "运行中" },
  { key: "completed", label: "已完成" },
  { key: "all", label: "全部" },
]

const DETAIL_TABS = [
  { key: "timeline", label: "时间线" },
  { key: "jobs", label: "作业" },
  { key: "raw", label: "原始事件" },
]

const TERMINAL_TASK_STATES = new Set(["completed", "failed", "cancelled"])
const SUCCESS_STATES = new Set(["completed"])
const FAILURE_STATES = new Set(["failed", "crashed", "cancelled"])
const ACTIVE_STATES = new Set(["created", "queued", "pending", "launched", "started", "running", "indeterminate"])
const TIMELINE_JOB_STATES = new Set(["created", "launched", "started", "running", "completed", "failed", "crashed", "cancelled"])

let stream = null

function fetchJson(url) {
  return fetch(url).then(async (response) => {
    if (!response.ok) {
      const text = await response.text()
      throw new Error(`${response.status} ${response.statusText}${text ? `: ${text}` : ""}`)
    }
    return response.json()
  })
}

function shortId(value) {
  return value ? String(value).slice(0, 8) : "—"
}

function clampText(value, size = 140) {
  if (!value) return ""
  const text = String(value)
  return text.length > size ? `${text.slice(0, size - 1)}…` : text
}

function compareIso(a, b) {
  const left = a || ""
  const right = b || ""
  if (left === right) return 0
  return left > right ? 1 : -1
}

function isNewer(candidate, current) {
  if (!candidate) return false
  if (!current) return true
  const tsCompare = compareIso(candidate.ts, current.ts)
  if (tsCompare !== 0) return tsCompare > 0
  return String(candidate.id || "") > String(current.id || "")
}

function maxTs(...values) {
  return values.filter(Boolean).sort(compareIso).at(-1) || null
}

function titleCase(token) {
  return String(token || "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (m) => m.toUpperCase())
}

function humanState(token) {
  const mapping = {
    active: "运行中",
    analyzer: "分析器",
    cancelled: "已取消",
    completed: "已完成",
    created: "已创建",
    crashed: "崩溃",
    failed: "失败",
    finalize: "收尾",
    indeterminate: "未定",
    launched: "已拉起",
    pending: "待处理",
    running: "运行中",
    stalled: "停滞",
    started: "已启动",
    supervisor: "监督层",
    task: "任务",
    waiting: "等待中",
  }
  return mapping[token] || titleCase(token)
}

function formatDateTime(ts) {
  if (!ts) return "—"
  try {
    return new Date(ts).toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    })
  } catch {
    return ts
  }
}

function timeAgo(ts) {
  if (!ts) return "—"
  const delta = Math.max(0, Date.now() - Date.parse(ts))
  const minutes = Math.floor(delta / 60000)
  if (minutes < 1) return "刚刚"
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  const days = Math.floor(hours / 24)
  return `${days} 天前`
}

function formatJson(value) {
  return JSON.stringify(value ?? {}, null, 2)
}

function normalizeTaskDetail(item) {
  return {
    id: item.event_id,
    event_type: item.event_type,
    source_id: item.source_id,
    ts: item.ts,
    task_id: item.task_id || "",
    state: item.state || "",
    goal: item.goal || "",
    bundle: item.bundle || "",
    summary: item.summary || "",
    exit_job_id: item.exit_job_id || "",
    reason: item.reason || "",
  }
}

function normalizeJobDetail(item) {
  return {
    id: item.event_id,
    event_type: item.event_type,
    source_id: item.source_id,
    ts: item.ts,
    job_id: item.job_id || "",
    task_id: item.task_id || "",
    layer: item.layer || "",
    state: item.state || "",
    role: item.role || "",
    bundle_sha: item.bundle_sha || "",
    pod_id: item.pod_id || "",
    code: item.code || "",
    summary: item.summary || "",
    git_ref: item.git_ref || "",
  }
}

function normalizeRawEvent(item) {
  return {
    id: item.id,
    type: item.type,
    source_id: item.source_id,
    ts: item.ts,
    data: item.data || {},
  }
}

function normalizeObservation(item) {
  return {
    id: item.event_id,
    event_type: item.event_type,
    source_id: item.source_id,
    ts: item.ts,
    job_id: item.job_id || "",
    analyzer_name: item.analyzer_name || "",
    state: item.state || "",
  }
}

function normalizeTaskFromRaw(event) {
  const data = event.data || {}
  return {
    id: event.id,
    event_type: event.type,
    source_id: event.source_id,
    ts: event.ts,
    task_id: data.task_id || "",
    state: event.type.split(".").at(-1) || "",
    goal: data.goal || "",
    bundle: data.bundle || "",
    summary: data.summary || data.error || "",
    exit_job_id: data.exit_job_id || "",
    reason: data.reason || "",
  }
}

function normalizeJobFromRaw(event) {
  const data = event.data || {}
  return {
    id: event.id,
    event_type: event.type,
    source_id: event.source_id,
    ts: event.ts,
    job_id: data.job_id || "",
    task_id: data.task_id || "",
    layer: event.type.split(".")[0] || "",
    state: event.type.split(".").at(-1) || "",
    role: data.role || "",
    bundle_sha: data.bundle_sha || "",
    pod_id: data.pod_id || "",
    code: data.code != null ? String(data.code) : "",
    summary: data.summary || data.error || data.reason || "",
    git_ref: data.git_ref || "",
  }
}

function normalizeObservationFromRaw(event) {
  const data = event.data || {}
  return {
    id: event.id,
    event_type: event.type,
    source_id: event.source_id,
    ts: event.ts,
    job_id: data.job_id || "",
    analyzer_name: data.name || data.analyzer_name || "",
    state: event.type.split(".").at(-1) || "",
  }
}

function toneForJob(job) {
  if (FAILURE_STATES.has(job.state)) return "danger"
  if (SUCCESS_STATES.has(job.state)) return "success"
  if (ACTIVE_STATES.has(job.state)) return "info"
  return "neutral"
}

function taskTone(taskState, jobs, lastUpdated) {
  if (taskState === "failed" || jobs.some((job) => FAILURE_STATES.has(job.state))) return "danger"
  if (taskState === "completed") return "success"
  if (lastUpdated && !TERMINAL_TASK_STATES.has(taskState || "")) {
    const ageMinutes = (Date.now() - Date.parse(lastUpdated)) / 60000
    if (ageMinutes >= 25) return "warning"
  }
  if (jobs.some((job) => ACTIVE_STATES.has(job.state))) return "info"
  return "neutral"
}

function taskLabel(taskState, jobs, tone) {
  if (taskState === "completed") return "已完成"
  if (taskState === "failed" || jobs.some((job) => FAILURE_STATES.has(job.state))) return "失败"
  if (tone === "warning") return "停滞"
  if (jobs.some((job) => ACTIVE_STATES.has(job.state))) return "运行中"
  if (taskState) return humanState(taskState)
  return "等待中"
}

function taskNote(taskEvent, jobs) {
  if (taskEvent?.summary) return clampText(taskEvent.summary, 140)
  if (taskEvent?.reason) return `原因: ${taskEvent.reason}`
  const failed = jobs.find((job) => FAILURE_STATES.has(job.state) && job.summary)
  if (failed) return `${failed.role || shortId(failed.job_id)} 失败: ${clampText(failed.summary, 110)}`
  const active = jobs.find((job) => ACTIVE_STATES.has(job.state))
  if (active) return `${active.role || shortId(active.job_id)} 正在 ${humanState(active.state)}`
  if (jobs.length) return `最近活跃层: ${humanState(jobs[0].layer || "job")}`
  return "还没有更多事件。"
}

function importantJobEvents(events) {
  return events.filter((event) => TIMELINE_JOB_STATES.has(event.state))
}

function summarizeRawEvent(event) {
  const data = event.data || {}
  if (event.type === "agent.llm.response") {
    const items = []
    if (data.input_tokens != null) items.push(`in ${data.input_tokens}`)
    if (data.output_tokens != null) items.push(`out ${data.output_tokens}`)
    if (data.latency_ms != null) items.push(`${data.latency_ms}ms`)
    return items.join(" · ")
  }
  if (event.type === "agent.tool.called") {
    const args = data.args || data.arguments || {}
    return `${data.tool || data.name || "tool"}(${Object.keys(args).slice(0, 4).join(", ")})`
  }
  if (event.type === "agent.tool.result") {
    const ok = data.ok == null ? !data.error : data.ok
    return `${data.tool || data.name || "tool"} → ${ok ? "ok" : "err"}`
  }
  if (data.summary) return clampText(data.summary, 90)
  if (data.error) return clampText(data.error, 90)
  if (data.reason) return clampText(data.reason, 90)
  if (data.goal) return clampText(data.goal, 90)
  const text = JSON.stringify(data)
  return clampText(text, 90)
}

const TaskCard = {
  props: {
    task: { type: Object, required: true },
    selected: { type: Boolean, default: false },
  },
  emits: ["select"],
  methods: { shortId, timeAgo, toneForJob, humanState },
  template: `
    <button :class="['task-card', selected && 'selected']" @click="$emit('select', task.task_id)">
      <div class="task-card-top">
        <div class="task-card-heading">
          <p class="eyebrow">Task {{ shortId(task.task_id) }}</p>
          <h3 class="task-title">{{ task.goal || '未命名任务' }}</h3>
        </div>
        <span :class="['status-pill', 'tone-' + task.tone]">{{ task.label }}</span>
      </div>
      <p class="task-note">{{ task.note }}</p>
      <div class="task-meta">
        <span class="meta-chip mono">{{ shortId(task.task_id) }}</span>
        <span class="meta-chip">{{ timeAgo(task.lastUpdated) }}</span>
        <span class="meta-chip">{{ task.jobCount }} jobs</span>
        <span v-if="task.bundle" class="meta-chip mono">{{ shortId(task.bundle) }}</span>
      </div>
      <div class="job-rail">
        <span
          v-for="job in task.jobs.slice(0, 4)"
          :key="job.job_id"
          :class="['job-chip', 'tone-' + toneForJob(job)]"
        >
          {{ job.role || shortId(job.job_id) }} · {{ humanState(job.state) }}
        </span>
        <span v-if="task.jobs.length > 4" class="job-chip more">+{{ task.jobs.length - 4 }}</span>
      </div>
    </button>
  `,
}

const TimelineItem = {
  props: {
    item: { type: Object, required: true },
  },
  methods: { formatDateTime, shortId },
  template: `
    <article :class="['timeline-item', 'tone-' + item.tone]">
      <div class="task-card-top">
        <div>
          <p class="eyebrow">{{ item.kind }}</p>
          <h3 class="timeline-title">{{ item.title }}</h3>
        </div>
        <span :class="['timeline-badge', 'tone-' + item.tone]">{{ item.badge }}</span>
      </div>
      <p class="timeline-copy">{{ item.copy }}</p>
      <div class="timeline-meta">
        <span class="meta-chip mono">{{ formatDateTime(item.ts) }}</span>
        <span v-for="meta in item.meta" :key="meta" class="meta-chip">{{ meta }}</span>
        <span v-if="item.job_id" class="meta-chip mono">{{ shortId(item.job_id) }}</span>
      </div>
    </article>
  `,
}

const JobCard = {
  props: {
    job: { type: Object, required: true },
    selected: { type: Boolean, default: false },
  },
  emits: ["select"],
  methods: { toneForJob, shortId, timeAgo, humanState },
  template: `
    <button :class="['job-card', selected && 'selected']" @click="$emit('select', job.job_id)">
      <div class="job-card-top">
        <div>
          <p class="eyebrow">{{ job.layer || 'job' }}</p>
          <h3>{{ job.role || shortId(job.job_id) }}</h3>
        </div>
        <span :class="['status-pill', 'tone-' + toneForJob(job)]">{{ humanState(job.state) }}</span>
      </div>
      <p class="job-card-copy">{{ job.summary || '没有结构化摘要。' }}</p>
      <div class="job-card-meta">
        <span class="meta-chip mono">{{ shortId(job.job_id) }}</span>
        <span class="meta-chip">{{ timeAgo(job.ts) }}</span>
        <span v-if="job.bundle_sha" class="meta-chip mono">{{ shortId(job.bundle_sha) }}</span>
        <span v-if="job.code" class="meta-chip">code {{ job.code }}</span>
      </div>
    </button>
  `,
}

const app = createApp({
  components: { TaskCard, TimelineItem, JobCard },
  setup() {
    const state = reactive({
      connected: false,
      loadingSummary: true,
      summaryError: "",
      windowHours: 24,
      statusFilter: "attention",
      roleFilter: "all",
      search: "",
      lastEventTs: null,
      tasksById: {},
      jobsById: {},
      selectedTaskId: null,
      selectedJobId: null,
      selectedRawEventId: null,
      detailTab: "timeline",
      taskDetailById: {},
      rawByJobId: {},
      observationsByJobId: {},
    })

    function emptyTaskDetail() {
      return {
        loading: false,
        error: "",
        loadedAt: 0,
        taskEvents: [],
        jobEvents: [],
        latestJobs: [],
      }
    }

    function emptyFeed() {
      return {
        loading: false,
        error: "",
        loadedAt: 0,
        items: [],
      }
    }

    function mergeSummary(taskEvents, jobEvents) {
      const latestTasks = {}
      for (const item of taskEvents.map(normalizeTaskDetail)) {
        if (item.task_id && !latestTasks[item.task_id]) latestTasks[item.task_id] = item
      }

      const latestJobs = {}
      for (const item of jobEvents.map(normalizeJobDetail)) {
        if (item.job_id && !latestJobs[item.job_id]) latestJobs[item.job_id] = item
      }

      state.tasksById = latestTasks
      state.jobsById = latestJobs
    }

    async function refreshSummary() {
      state.loadingSummary = true
      state.summaryError = ""
      const since = new Date(Date.now() - state.windowHours * 3600 * 1000).toISOString()
      try {
        const [taskEvents, jobEvents] = await Promise.all([
          fetchJson(`/api/tasks?since=${encodeURIComponent(since)}&limit=1000`),
          fetchJson(`/api/jobs?since=${encodeURIComponent(since)}&limit=1000`),
        ])
        mergeSummary(taskEvents, jobEvents)
        const ids = taskSummaries.value.map((task) => task.task_id)
        if (!ids.length) {
          state.selectedTaskId = null
        } else if (!ids.includes(state.selectedTaskId)) {
          state.selectedTaskId = ids[0]
        }
      } catch (error) {
        state.summaryError = String(error)
      } finally {
        state.loadingSummary = false
      }
    }

    function ensureTaskDetail(taskId) {
      if (!state.taskDetailById[taskId]) state.taskDetailById[taskId] = emptyTaskDetail()
      return state.taskDetailById[taskId]
    }

    function ensureRawFeed(jobId) {
      if (!state.rawByJobId[jobId]) state.rawByJobId[jobId] = emptyFeed()
      return state.rawByJobId[jobId]
    }

    function ensureObservationFeed(jobId) {
      if (!state.observationsByJobId[jobId]) state.observationsByJobId[jobId] = emptyFeed()
      return state.observationsByJobId[jobId]
    }

    function pickDefaultJob(jobs) {
      return jobs.find((job) => ACTIVE_STATES.has(job.state))
        || jobs.find((job) => FAILURE_STATES.has(job.state))
        || jobs[0]
        || null
    }

    async function loadTaskDetail(taskId, force = false) {
      if (!taskId) return
      const detail = ensureTaskDetail(taskId)
      if (!force && detail.loadedAt && Date.now() - detail.loadedAt < 30_000) return
      detail.loading = true
      detail.error = ""
      try {
        const [taskEvents, jobEvents] = await Promise.all([
          fetchJson(`/api/tasks?task_id=${encodeURIComponent(taskId)}&limit=200`),
          fetchJson(`/api/jobs?task_id=${encodeURIComponent(taskId)}&limit=300`),
        ])
        detail.taskEvents = taskEvents.map(normalizeTaskDetail)
        detail.jobEvents = jobEvents.map(normalizeJobDetail)
        const latestJobMap = {}
        for (const item of detail.jobEvents) {
          if (item.job_id && !latestJobMap[item.job_id]) latestJobMap[item.job_id] = item
        }
        detail.latestJobs = Object.values(latestJobMap).sort((a, b) => compareIso(b.ts, a.ts))
        detail.loadedAt = Date.now()
        if (!detail.latestJobs.some((job) => job.job_id === state.selectedJobId)) {
          const fallback = pickDefaultJob(detail.latestJobs)
          state.selectedJobId = fallback ? fallback.job_id : null
        }
      } catch (error) {
        detail.error = String(error)
      } finally {
        detail.loading = false
      }
    }

    async function loadJobFeed(jobId, force = false) {
      if (!jobId) return
      const raw = ensureRawFeed(jobId)
      const observations = ensureObservationFeed(jobId)
      const rawFresh = raw.loadedAt && Date.now() - raw.loadedAt < 20_000
      const observationFresh = observations.loadedAt && Date.now() - observations.loadedAt < 20_000
      if (!force && rawFresh && observationFresh) {
        if (!raw.items.some((item) => item.id === state.selectedRawEventId)) {
          state.selectedRawEventId = raw.items[0]?.id || null
        }
        return
      }

      raw.loading = true
      raw.error = ""
      observations.loading = true
      observations.error = ""

      try {
        const [rawBody, observationBody] = await Promise.all([
          fetchJson(`/api/events?job_id=${encodeURIComponent(jobId)}&limit=200&reverse=true`),
          fetchJson(`/api/observations?job_id=${encodeURIComponent(jobId)}&limit=100`),
        ])
        raw.items = (rawBody.items || []).map(normalizeRawEvent)
        raw.loadedAt = Date.now()
        observations.items = (observationBody || []).map(normalizeObservation)
        observations.loadedAt = Date.now()
        if (!raw.items.some((item) => item.id === state.selectedRawEventId)) {
          state.selectedRawEventId = raw.items[0]?.id || null
        }
      } catch (error) {
        raw.error = String(error)
        observations.error = String(error)
      } finally {
        raw.loading = false
        observations.loading = false
      }
    }

    function insertNewest(list, item) {
      if (list.some((entry) => entry.id === item.id)) return list
      return [item, ...list].sort((a, b) => compareIso(b.ts, a.ts))
    }

    function consumeStreamEvent(event) {
      state.lastEventTs = event.ts

      if (event.data?.job_id && state.rawByJobId[event.data.job_id]) {
        const feed = state.rawByJobId[event.data.job_id]
        const rawEvent = normalizeRawEvent(event)
        feed.items = insertNewest(feed.items, rawEvent)
        if (!state.selectedRawEventId || state.selectedJobId === event.data.job_id) {
          state.selectedRawEventId = state.selectedRawEventId || rawEvent.id
        }
      }

      if (event.type.includes(".task.") && event.data?.task_id) {
        const taskEvent = normalizeTaskFromRaw(event)
        if (taskEvent.task_id) {
          const current = state.tasksById[taskEvent.task_id]
          if (isNewer(taskEvent, current)) state.tasksById = { ...state.tasksById, [taskEvent.task_id]: taskEvent }
          const detail = state.taskDetailById[taskEvent.task_id]
          if (detail) detail.taskEvents = insertNewest(detail.taskEvents, taskEvent)
        }
      }

      if (event.type.includes(".job.") && event.data?.job_id) {
        const jobEvent = normalizeJobFromRaw(event)
        if (jobEvent.job_id) {
          const current = state.jobsById[jobEvent.job_id]
          if (isNewer(jobEvent, current)) state.jobsById = { ...state.jobsById, [jobEvent.job_id]: jobEvent }
          if (jobEvent.task_id) {
            const detail = state.taskDetailById[jobEvent.task_id]
            if (detail) {
              detail.jobEvents = insertNewest(detail.jobEvents, jobEvent)
              const latest = {}
              for (const item of detail.jobEvents) {
                if (item.job_id && !latest[item.job_id]) latest[item.job_id] = item
              }
              detail.latestJobs = Object.values(latest).sort((a, b) => compareIso(b.ts, a.ts))
            }
          }
        }
      }

      if (event.type.startsWith("coordinator.analyzer.") && event.data?.job_id) {
        const observation = normalizeObservationFromRaw(event)
        const feed = state.observationsByJobId[observation.job_id]
        if (feed) feed.items = insertNewest(feed.items, observation)
      }
    }

    function connectStream() {
      if (stream) stream.close()
      stream = new EventSource("/stream")
      stream.onopen = () => { state.connected = true }
      stream.onerror = () => { state.connected = false }
      stream.onmessage = ({ data }) => {
        try {
          consumeStreamEvent(JSON.parse(data))
        } catch {
          // ignore malformed events
        }
      }
    }

    function selectTask(taskId) {
      state.selectedTaskId = taskId
      state.selectedJobId = null
      state.selectedRawEventId = null
    }

    function selectJob(jobId) {
      state.selectedJobId = jobId
      state.selectedRawEventId = null
      if (state.detailTab !== "raw") state.detailTab = "jobs"
    }

    const jobsByTaskId = computed(() => {
      const groups = {}
      for (const job of Object.values(state.jobsById)) {
        if (!job.task_id) continue
        if (!groups[job.task_id]) groups[job.task_id] = []
        groups[job.task_id].push(job)
      }
      for (const taskId of Object.keys(groups)) {
        groups[taskId].sort((a, b) => compareIso(b.ts, a.ts))
      }
      return groups
    })

    const taskSummaries = computed(() => {
      const taskIds = new Set(Object.keys(state.tasksById))
      for (const job of Object.values(state.jobsById)) {
        if (job.task_id) taskIds.add(job.task_id)
      }

      const summaries = []
      for (const taskId of taskIds) {
        const taskEvent = state.tasksById[taskId] || null
        const jobs = jobsByTaskId.value[taskId] || []
        const lastUpdated = maxTs(taskEvent?.ts, ...jobs.map((job) => job.ts))
        const tone = taskTone(taskEvent?.state || "", jobs, lastUpdated)
        const counts = {
          active: jobs.filter((job) => ACTIVE_STATES.has(job.state)).length,
          failed: jobs.filter((job) => FAILURE_STATES.has(job.state)).length,
          completed: jobs.filter((job) => SUCCESS_STATES.has(job.state)).length,
        }
        summaries.push({
          task_id: taskId,
          goal: taskEvent?.goal || "",
          bundle: taskEvent?.bundle || jobs[0]?.bundle_sha || "",
          state: taskEvent?.state || "",
          summary: taskEvent?.summary || "",
          reason: taskEvent?.reason || "",
          note: taskNote(taskEvent, jobs),
          lastUpdated,
          tone,
          label: taskLabel(taskEvent?.state || "", jobs, tone),
          jobCount: jobs.length,
          jobCounts: counts,
          jobs,
        })
      }

      summaries.sort((left, right) => {
        const weight = { danger: 4, warning: 3, info: 2, neutral: 1, success: 0 }
        const toneDelta = (weight[right.tone] || 0) - (weight[left.tone] || 0)
        if (toneDelta !== 0) return toneDelta
        return compareIso(right.lastUpdated, left.lastUpdated)
      })
      return summaries
    })

    const availableRoles = computed(() => {
      return [...new Set(Object.values(state.jobsById).map((job) => job.role).filter(Boolean))].sort()
    })

    const filteredTasks = computed(() => {
      const query = state.search.trim().toLowerCase()
      return taskSummaries.value.filter((task) => {
        if (state.statusFilter === "attention" && !["danger", "warning"].includes(task.tone)) return false
        if (state.statusFilter === "active" && task.tone !== "info") return false
        if (state.statusFilter === "completed" && task.label !== "已完成") return false
        if (state.roleFilter !== "all" && !task.jobs.some((job) => job.role === state.roleFilter)) return false
        if (!query) return true
        const haystack = [
          task.goal,
          task.task_id,
          task.note,
          task.state,
          ...task.jobs.flatMap((job) => [job.role, job.job_id, job.layer, job.summary]),
        ]
          .filter(Boolean)
          .join(" ")
          .toLowerCase()
        return haystack.includes(query)
      })
    })

    const selectedTask = computed(() => taskSummaries.value.find((task) => task.task_id === state.selectedTaskId) || null)
    const selectedTaskDetail = computed(() => state.taskDetailById[state.selectedTaskId] || emptyTaskDetail())
    const selectedJob = computed(() => {
      const detailJobs = selectedTaskDetail.value.latestJobs
      return detailJobs.find((job) => job.job_id === state.selectedJobId)
        || selectedTask.value?.jobs.find((job) => job.job_id === state.selectedJobId)
        || null
    })
    const selectedRawFeed = computed(() => state.rawByJobId[state.selectedJobId] || emptyFeed())
    const selectedObservationFeed = computed(() => state.observationsByJobId[state.selectedJobId] || emptyFeed())
    const selectedRawEvent = computed(() => selectedRawFeed.value.items.find((item) => item.id === state.selectedRawEventId) || null)

    const overview = computed(() => {
      const tasks = taskSummaries.value
      return {
        total: tasks.length,
        active: tasks.filter((task) => task.tone === "info").length,
        attention: tasks.filter((task) => ["danger", "warning"].includes(task.tone)).length,
        completed: tasks.filter((task) => task.label === "已完成").length,
        liveJobs: Object.values(state.jobsById).filter((job) => ACTIVE_STATES.has(job.state)).length,
      }
    })

    const headerSummary = computed(() => {
      if (!overview.value.total) {
        return `当前 ${state.windowHours} 小时窗口内还没有任务。`
      }
      return `${state.windowHours} 小时窗口内，${overview.value.attention} 个需关注，${overview.value.active} 个运行中，${overview.value.completed} 个已完成。`
    })

    const heroTitle = computed(() => {
      if (!overview.value.total) return "当前窗口内没有任务"
      return `${overview.value.total} 个任务，${overview.value.liveJobs} 个活跃作业`
    })

    const heroCopy = computed(() => {
      if (!overview.value.total) {
        return "扩大时间窗口，或等待新事件进入 Pasloe。"
      }
      if (overview.value.attention) {
        return `${overview.value.attention} 个任务失败或停滞，左侧列表已按风险排序。`
      }
      if (overview.value.active) {
        return `${overview.value.active} 个任务仍在运行，可以继续下钻到作业和原始事件。`
      }
      return "当前窗口内没有失败或停滞任务。"
    })

    const heroHighlights = computed(() => {
      const items = [
        `窗口 ${state.windowHours}h`,
        state.connected ? "实时事件已连接" : "实时事件重连中",
      ]
      if (state.lastEventTs) items.push(`最近事件 ${timeAgo(state.lastEventTs)}`)
      if (overview.value.attention) items.push(`需关注 ${overview.value.attention}`)
      return items
    })

    const timelineEntries = computed(() => {
      const detail = selectedTaskDetail.value
      const taskEntries = detail.taskEvents.map((event) => ({
        id: event.id,
        kind: "Task",
        title: humanState(event.state || "task"),
        badge: event.state ? humanState(event.state) : "Task",
        copy: event.summary || event.reason || event.goal || "没有额外摘要。",
        ts: event.ts,
        job_id: event.exit_job_id || "",
        tone: event.state === "failed" ? "danger" : event.state === "completed" ? "success" : "neutral",
        meta: [event.event_type],
      }))

      const jobEntries = importantJobEvents(detail.jobEvents).map((event) => ({
        id: event.id,
        kind: "Job",
        title: `${event.role || shortId(event.job_id)} · ${humanState(event.state)}`,
        badge: event.layer || "job",
        copy: event.summary || event.git_ref || event.pod_id || "没有额外摘要。",
        ts: event.ts,
        job_id: event.job_id,
        tone: toneForJob(event),
        meta: [event.event_type],
      }))

      return [...taskEntries, ...jobEntries].sort((a, b) => compareIso(b.ts, a.ts))
    })

    watch(() => state.windowHours, () => {
      refreshSummary()
    })

    watch(() => state.selectedTaskId, (taskId) => {
      if (!taskId) return
      loadTaskDetail(taskId)
    })

    watch(() => state.selectedJobId, (jobId) => {
      if (!jobId) return
      loadJobFeed(jobId)
    })

    onMounted(async () => {
      await refreshSummary()
      connectStream()
    })

    return {
      state,
      WINDOW_OPTIONS,
      STATUS_FILTERS,
      DETAIL_TABS,
      selectedTask,
      selectedTaskDetail,
      selectedJob,
      selectedRawFeed,
      selectedObservationFeed,
      selectedRawEvent,
      filteredTasks,
      availableRoles,
      overview,
      headerSummary,
      heroTitle,
      heroCopy,
      heroHighlights,
      timelineEntries,
      shortId,
      formatDateTime,
      timeAgo,
      formatJson,
      humanState,
      toneForJob,
      refreshSummary,
      loadTaskDetail,
      loadJobFeed,
      selectTask,
      selectJob,
      summarizeRawEvent,
    }
  },
  template: `
    <div class="app-shell">
      <header class="topbar">
        <div class="brand">
          <div class="brand-mark">Y</div>
          <div class="brand-copy">
            <p class="eyebrow">Yoitsu / Monitor</p>
            <h1>任务与作业总览</h1>
            <p>{{ headerSummary }}</p>
          </div>
        </div>
        <div class="topbar-actions">
          <span :class="['connection-pill', state.connected ? 'live' : 'dead']">
            {{ state.connected ? '实时连接' : '重连中' }}
          </span>
          <span class="meta-chip mono" v-if="state.lastEventTs">最近事件 {{ formatDateTime(state.lastEventTs) }}</span>
          <button class="solid-button" @click="refreshSummary">刷新</button>
        </div>
      </header>

      <section class="hero">
        <article class="panel hero-copy">
          <p class="eyebrow">当前窗口</p>
          <h2>{{ heroTitle }}</h2>
          <p>{{ heroCopy }}</p>
          <div class="hero-highlights">
            <span v-for="item in heroHighlights" :key="item" class="filter-chip">{{ item }}</span>
          </div>
        </article>

        <section class="panel overview-grid">
          <article class="metric-card">
            <h3>活跃任务</h3>
            <div class="metric-value">{{ overview.active }}</div>
            <div class="metric-foot">状态尚未结束</div>
          </article>
          <article class="metric-card">
            <h3>需关注</h3>
            <div class="metric-value">{{ overview.attention }}</div>
            <div class="metric-foot">失败或长时间无更新</div>
          </article>
          <article class="metric-card">
            <h3>已完成</h3>
            <div class="metric-value">{{ overview.completed }}</div>
            <div class="metric-foot">当前窗口内已到终态</div>
          </article>
          <article class="metric-card">
            <h3>活跃作业</h3>
            <div class="metric-value">{{ overview.liveJobs }}</div>
            <div class="metric-foot">状态尚未结束的 job</div>
          </article>
        </section>
      </section>

      <section class="workspace">
        <aside class="panel sidebar">
          <div class="sidebar-header">
            <p class="eyebrow">任务列表</p>
            <h2 style="margin:0;font-size:24px;">任务总览</h2>
            <p class="list-subtitle">按任务聚合最近状态，选中后再加载详情。</p>

            <div class="search-wrap">
              <input
                v-model="state.search"
                class="search-input"
                type="search"
                placeholder="搜索任务、作业、角色"
              >
            </div>

            <div class="control-row">
              <button
                v-for="option in WINDOW_OPTIONS"
                :key="option.hours"
                :class="['window-button', state.windowHours === option.hours && 'active']"
                @click="state.windowHours = option.hours"
              >
                {{ option.label }}
              </button>
            </div>

            <div class="filter-row">
              <button
                v-for="filter in STATUS_FILTERS"
                :key="filter.key"
                :class="['filter-button', state.statusFilter === filter.key && 'active']"
                @click="state.statusFilter = filter.key"
              >
                {{ filter.label }}
              </button>
            </div>

            <div class="role-row" v-if="availableRoles.length">
              <button
                :class="['role-chip', state.roleFilter === 'all' && 'active']"
                @click="state.roleFilter = 'all'"
              >
                全角色
              </button>
              <button
                v-for="role in availableRoles"
                :key="role"
                :class="['role-chip', state.roleFilter === role && 'active']"
                @click="state.roleFilter = role"
              >
                {{ role }}
              </button>
            </div>
          </div>

          <div class="list-header">
            <div>
              <h3>{{ filteredTasks.length }} / {{ overview.total }} 个任务</h3>
              <p class="list-subtitle">按风险和最近更新时间排序</p>
            </div>
            <span class="meta-chip mono">window {{ state.windowHours }}h</span>
          </div>

          <div class="task-list">
            <div v-if="state.loadingSummary" class="panel-empty">
              <div>
                <h3>正在构建摘要</h3>
                <p>正在读取任务与作业事件。</p>
              </div>
            </div>
            <div v-else-if="state.summaryError" class="panel-empty">
              <div>
                <h3>摘要加载失败</h3>
                <p class="mono">{{ state.summaryError }}</p>
              </div>
            </div>
            <div v-else-if="filteredTasks.length === 0" class="panel-empty">
              <div>
                <h3>当前筛选为空</h3>
                <p>没有符合条件的任务。</p>
              </div>
            </div>
            <task-card
              v-for="task in filteredTasks"
              :key="task.task_id"
              :task="task"
              :selected="task.task_id === state.selectedTaskId"
              @select="selectTask"
            />
          </div>
        </aside>

        <section class="panel detail">
          <template v-if="selectedTask">
            <div class="detail-header">
              <div class="detail-topline">
                <div class="detail-title">
                  <p class="eyebrow">Task {{ shortId(selectedTask.task_id) }}</p>
                  <h2>{{ selectedTask.goal || '未命名任务' }}</h2>
                  <p class="detail-summary">{{ selectedTask.note }}</p>
                </div>
                <div class="detail-actions">
                  <span :class="['status-pill', 'tone-' + selectedTask.tone]">{{ selectedTask.label }}</span>
                  <button class="ghost-button" @click="loadTaskDetail(selectedTask.task_id, true)">刷新详情</button>
                </div>
              </div>

              <div class="detail-stats">
                <article class="stat-tile">
                  <h4>最近更新</h4>
                  <p>{{ formatDateTime(selectedTask.lastUpdated) }}</p>
                </article>
                <article class="stat-tile">
                  <h4>Job 计数</h4>
                  <p>{{ selectedTask.jobCount }} total / {{ selectedTask.jobCounts.active }} active</p>
                </article>
                <article class="stat-tile">
                  <h4>失败 Job</h4>
                  <p>{{ selectedTask.jobCounts.failed }}</p>
                </article>
                <article class="stat-tile">
                  <h4>Bundle</h4>
                  <p class="mono">{{ selectedTask.bundle ? shortId(selectedTask.bundle) : '—' }}</p>
                </article>
              </div>
            </div>

            <nav class="detail-tabs">
              <button
                v-for="tab in DETAIL_TABS"
                :key="tab.key"
                :class="['tab-button', state.detailTab === tab.key && 'active']"
                @click="state.detailTab = tab.key"
              >
                {{ tab.label }}
              </button>
            </nav>

            <div class="detail-body">
              <div v-if="selectedTaskDetail.loading && !selectedTaskDetail.taskEvents.length && !selectedTaskDetail.jobEvents.length" class="panel-empty">
                <div>
                  <h3>正在取详情</h3>
                  <p>正在加载这个任务的时间线和作业。</p>
                </div>
              </div>

              <div v-else-if="selectedTaskDetail.error" class="panel-empty">
                <div>
                  <h3>详情加载失败</h3>
                  <p class="mono">{{ selectedTaskDetail.error }}</p>
                </div>
              </div>

              <template v-else-if="state.detailTab === 'timeline'">
                <div v-if="timelineEntries.length === 0" class="panel-empty">
                  <div>
                    <h3>没有可展示的时间线</h3>
                    <p>这个任务还没有可展示的时间线。</p>
                  </div>
                </div>
                <div v-else class="timeline-list">
                  <timeline-item
                    v-for="item in timelineEntries"
                    :key="item.id"
                    :item="item"
                  />
                </div>
              </template>

              <template v-else-if="state.detailTab === 'jobs'">
                <div v-if="selectedTaskDetail.latestJobs.length === 0" class="panel-empty">
                  <div>
                    <h3>没有 job 细节</h3>
                    <p>这个任务当前没有作业详情。</p>
                  </div>
                </div>
                <template v-else>
                  <div class="jobs-grid">
                    <job-card
                      v-for="job in selectedTaskDetail.latestJobs"
                      :key="job.job_id"
                      :job="job"
                      :selected="job.job_id === state.selectedJobId"
                      @select="selectJob"
                    />
                  </div>

                  <section v-if="selectedJob" class="job-spotlight">
                    <div class="spotlight-top">
                      <div class="spotlight-copy">
                        <p class="eyebrow">当前作业</p>
                        <h3>{{ selectedJob.role || shortId(selectedJob.job_id) }}</h3>
                        <p>{{ selectedJob.summary || '没有结构化摘要。' }}</p>
                      </div>
                      <button class="ghost-button" @click="state.detailTab = 'raw'">查看原始事件</button>
                    </div>

                    <div class="spotlight-meta">
                      <span class="meta-chip mono">{{ shortId(selectedJob.job_id) }}</span>
                      <span class="meta-chip">{{ humanState(selectedJob.state) }}</span>
                      <span v-if="selectedJob.layer" class="meta-chip">{{ selectedJob.layer }}</span>
                      <span v-if="selectedJob.bundle_sha" class="meta-chip mono">{{ shortId(selectedJob.bundle_sha) }}</span>
                      <span v-if="selectedJob.code" class="meta-chip">code {{ selectedJob.code }}</span>
                    </div>

                    <div v-if="selectedObservationFeed.loading" class="panel-empty" style="min-height:180px;margin-top:16px;">
                      <div>
                        <h3>正在拉取 observations</h3>
                        <p>正在加载 analyzer 结果。</p>
                      </div>
                    </div>
                    <div v-else-if="selectedObservationFeed.error" class="panel-empty" style="min-height:180px;margin-top:16px;">
                      <div>
                        <h3>observations 加载失败</h3>
                        <p class="mono">{{ selectedObservationFeed.error }}</p>
                      </div>
                    </div>
                    <div v-else-if="selectedObservationFeed.items.length === 0" class="panel-empty" style="min-height:180px;margin-top:16px;">
                      <div>
                        <h3>没有 analyzer 结果</h3>
                        <p>这个作业还没有 analyzer 结果。</p>
                      </div>
                    </div>
                    <div v-else class="observation-grid">
                      <article v-for="observation in selectedObservationFeed.items" :key="observation.id" class="observation-card">
                        <h4>{{ observation.analyzer_name || observation.event_type }}</h4>
                        <p>{{ humanState(observation.state) }} · {{ formatDateTime(observation.ts) }}</p>
                      </article>
                    </div>
                  </section>
                </template>
              </template>

              <template v-else>
                <div v-if="!selectedJob" class="panel-empty">
                  <div>
                    <h3>先选一个 job</h3>
                    <p>原始事件按作业加载。先在“作业”页签选择一个 job。</p>
                  </div>
                </div>
                <div v-else class="raw-layout">
                  <section class="raw-events">
                    <div class="raw-events-header">
                      <p class="eyebrow">事件流</p>
                      <h3 style="margin:0;">{{ selectedJob.role || shortId(selectedJob.job_id) }}</h3>
                      <p class="list-subtitle">最近 200 条事件，按时间倒序。</p>
                    </div>
                    <div v-if="selectedRawFeed.loading && !selectedRawFeed.items.length" class="panel-empty" style="min-height:240px;border:0;border-radius:0;background:transparent;">
                      <div>
                        <h3>正在拉取事件</h3>
                        <p>正在加载这个作业的事件。</p>
                      </div>
                    </div>
                    <div v-else-if="selectedRawFeed.error" class="panel-empty" style="min-height:240px;border:0;border-radius:0;background:transparent;">
                      <div>
                        <h3>raw feed 加载失败</h3>
                        <p class="mono">{{ selectedRawFeed.error }}</p>
                      </div>
                    </div>
                    <div v-else-if="selectedRawFeed.items.length === 0" class="panel-empty" style="min-height:240px;border:0;border-radius:0;background:transparent;">
                      <div>
                        <h3>没有原始事件</h3>
                        <p>这个 job 暂时没有可展示的 raw event。</p>
                      </div>
                    </div>
                    <div v-else class="raw-events-list">
                      <button
                        v-for="event in selectedRawFeed.items"
                        :key="event.id"
                        :class="['raw-event-button', state.selectedRawEventId === event.id && 'active']"
                        @click="state.selectedRawEventId = event.id"
                      >
                        <span class="raw-event-type">{{ event.type }}</span>
                        <span class="raw-event-summary">{{ summarizeRawEvent(event) }}</span>
                        <span class="raw-event-time">{{ formatDateTime(event.ts) }}</span>
                      </button>
                    </div>
                  </section>

                  <section class="raw-inspector">
                    <div class="raw-inspector-header">
                      <div>
                        <p class="eyebrow">JSON</p>
                        <h3 style="margin:0;">{{ selectedRawEvent ? selectedRawEvent.type : '未选中事件' }}</h3>
                        <p class="list-subtitle" v-if="selectedRawEvent">source {{ selectedRawEvent.source_id }} · {{ formatDateTime(selectedRawEvent.ts) }}</p>
                      </div>
                      <button class="ghost-button" @click="loadJobFeed(selectedJob.job_id, true)">刷新 raw</button>
                    </div>
                    <pre>{{ selectedRawEvent ? formatJson(selectedRawEvent) : '{}' }}</pre>
                  </section>
                </div>
              </template>
            </div>
          </template>

          <div v-else class="empty-state">
            <div>
              <p class="eyebrow">未选择任务</p>
              <h3>先从左侧选一个 task</h3>
              <p>选择左侧任务后，这里会显示时间线、作业和原始事件。</p>
            </div>
          </div>
        </section>
      </section>
    </div>
  `,
})

app.mount("#app")
