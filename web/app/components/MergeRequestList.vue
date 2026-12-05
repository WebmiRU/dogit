<script setup lang="ts">
import type { MergeRequest } from '~/types/merge_requests'
import type { RefsResponse } from '~/types/repository'

const props = defineProps<{
  projectId: string
  projectPath: string
  refs: RefsResponse | null
  defaultBranch: string
  canCreate: boolean
}>()

const states = [
  { value: 'opened', label: 'Открыт' },
  { value: 'merged', label: 'Слит' },
  { value: 'closed', label: 'Закрыт' },
  { value: 'all', label: 'Все' },
] as const
const state = ref<(typeof states)[number]['value']>('opened')
/** Whether this reader picked the tab themselves, which stops it being moved for them. */
const stateChosenByReader = ref(false)
const requests = ref<MergeRequest[]>([])
const counts = ref<Record<string, number>>({ opened: 0, merged: 0, closed: 0, all: 0 })
const total = ref(0)
const loading = ref(true)
const loadError = ref('')
const query = ref('')
const sort = ref('created')
const direction = ref<'asc' | 'desc'>('desc')
const pageSize = ref(20)
const offset = ref(0)
const since = ref('all')
const bulkMode = ref(false)
const selectedIds = ref<number[]>([])
const menuMessage = ref('')
const historyOpen = ref(false)
const menuOpen = ref(false)
let searchTimer: ReturnType<typeof setTimeout> | undefined

const historyOptions = [
  { value: 'all', label: 'За всё время' },
  { value: '7d', label: 'За 7 дней' },
  { value: '30d', label: 'За 30 дней' },
  { value: '1y', label: 'За год' },
]
const visibleRequests = computed(() => requests.value)

/**
 * What an empty list says, which depends on why it is empty.
 *
 * "No merge requests match these filters" is true and useless: it is what the page said
 * about a project that has one merged request and none open. What a reader wants to know
 * is whether the project has none at all or whether the filters excluded them, and those
 * two are different sentences.
 */
const emptyHeadline = computed(() => {
  if (query.value.trim() !== '' || since.value !== 'all') return 'Ни один запрос на слияние не соответствует этим фильтрам.'
  if ((counts.value.all ?? 0) === 0) return 'В этом проекте пока нет запросов на слияние.'
  if (state.value === 'opened') return 'Ни один не открыт. Всё слито или закрыто.'
  return `Нет запросов на слияние со статусом «${states.find((one) => one.value === state.value)?.label}».`
})

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const response = await api.get<{
      merge_requests: MergeRequest[]
      total?: number
      counts?: Record<string, number>
    }>('/projects/' + props.projectId + '/merge_requests', {
      state: state.value,
      query: query.value.trim(),
      sort: sort.value,
      direction: direction.value,
      since: since.value,
      limit: pageSize.value,
      offset: offset.value,
    })
    counts.value = response.counts ?? counts.value
    // The counts arrive with the first answer, which is the first moment it is knowable
    // whether this tab is worth opening on. A project whose merge requests have all been
    // merged has nothing on "Open", and the page said so by showing an empty list under a
    // tab that had a number beside it — a reader is left looking at a project that appears
    // to have nothing, with the one thing it has hidden under a different tab.
    if (movedToWorthwhileTab()) {
      requests.value = []
      total.value = 0
      loading.value = false
      void load()
      return
    }
    requests.value = response.merge_requests ?? []
    total.value = response.total ?? requests.value.length
    selectedIds.value = selectedIds.value.filter(id => requests.value.some(mr => mr.id === id))
  } catch (caught) {
    loadError.value = caught instanceof ApiError ? caught.message : 'Список запросов на слияние не удалось загрузить.'
  } finally {
    loading.value = false
  }
}

/**
 * Whether the tab this page opened on has nothing on it while another one has something.
 *
 * Only ever moves the page once, and only before a reader has picked a tab of their own:
 * someone who chose "Open" and found it empty asked for exactly that, and moving them off
 * it would be undoing their choice rather than serving it. "All" is not a landing place —
 * it is the tab you go to deliberately, and landing on it says nothing the tabs do not.
 */
function movedToWorthwhileTab(): boolean {
  if (stateChosenByReader.value) return false
  if ((counts.value[state.value] ?? 0) > 0) return false
  const other = states.find(
    (one) => one.value !== state.value && one.value !== 'all' && (counts.value[one.value] ?? 0) > 0,
  )
  if (!other) return false
  state.value = other.value
  offset.value = 0
  return true
}

function chooseState(value: (typeof states)[number]['value']) {
  stateChosenByReader.value = true
  state.value = value
  offset.value = 0
}
function refresh() {
  menuMessage.value = ''
  void load()
}
function toggleAllSelected() {
  selectedIds.value = selectedIds.value.length === visibleRequests.value.length
    ? []
    : visibleRequests.value.map(mr => mr.id)
}
function chooseSince(value: string) {
  since.value = value
  historyOpen.value = false
}
function selectPageSize(event: Event) {
  pageSize.value = Number((event.target as HTMLSelectElement).value)
  offset.value = 0
}
function formatDate(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}
function stateLabel(mr: MergeRequest) {
  if (mr.is_draft) return 'Черновик'
  return mr.state === 'opened' ? 'Открыт' : mr.state === 'merged' ? 'Слит' : 'Закрыт'
}
function copyListLink() {
  if (typeof window !== 'undefined' && navigator.clipboard) {
    void navigator.clipboard.writeText(window.location.href)
    menuMessage.value = 'Ссылка на список скопирована.'
  } else {
    menuMessage.value = 'Копирование не поддерживается этим браузером.'
  }
}
function onHistoryToggle(event: Event) {
  historyOpen.value = (event.currentTarget as HTMLDetailsElement).open
}
onMounted(load)
watch([state, sort, direction, since, pageSize, offset], load)
watch(query, () => {
  offset.value = 0
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => void load(), 250)
})
onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer)
})
</script>

<template>
  <section class="pmr-list-page">
    <div class="pmr-list-topline">
      <nav class="pmr-list-tabs" aria-label="Фильтрация запросов на слияние">
        <button v-for="option in states" :key="option.value" type="button"
          :class="{ active: state === option.value }" @click="chooseState(option.value)">
          {{ option.label }} <span class="pmr-count">{{ counts[option.value] ?? 0 }}</span>
        </button>
      </nav>
      <div class="pmr-list-actions">
        <button type="button" class="pmr-secondary-button" :aria-pressed="bulkMode"
          :class="{ selected: bulkMode }" title="Включить выделение для массовых действий"
          @click="bulkMode = !bulkMode; selectedIds = []">Массовое редактирование</button>
        <NuxtLink v-if="canCreate" class="pmr-primary-button" :to="'/p/' + projectPath + '/-/merge_requests/new'">
          <span aria-hidden="true">＋</span> Новый запрос на слияние
        </NuxtLink>
        <details class="pmr-more-menu">
          <summary aria-label="Ещё действия со списком запросов на слияние" title="Ещё действия">⋮</summary>
          <div class="pmr-more-popover">
            <button type="button" @click="refresh">Обновить список</button>
            <button type="button" @click="copyListLink">Скопировать ссылку на список</button>
            <button type="button" disabled title="Массовые операции ещё не реализованы">Экспорт списка</button>
            <p v-if="menuMessage">{{ menuMessage }}</p>
          </div>
        </details>
      </div>
    </div>

    <div class="pmr-list-toolbar">
      <details class="pmr-history-filter" :open="historyOpen" @toggle="onHistoryToggle">
        <summary title="Фильтр по дате активности" aria-label="Фильтр по дате активности">
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.2 8A7 7 0 1 1 3 12M3 3.5V8h4.5M10 5.5V10l3 2" /></svg>
          <svg class="pmr-chevron" viewBox="0 0 12 12" aria-hidden="true"><path d="m3 4.5 3 3 3-3" /></svg>
        </summary>
        <div class="pmr-history-popover">
          <button v-for="option in historyOptions" :key="option.value" type="button"
            :class="{ active: since === option.value }" @click="chooseSince(option.value)">{{ option.label }}</button>
        </div>
      </details>
      <div class="pmr-searchbox">
        <input v-model="query" type="search" placeholder="Поиск или фильтрация результатов..." aria-label="Поиск запросов на слияние"
          @keydown.enter.prevent="load">
        <button type="button" title="Поиск" aria-label="Поиск запросов на слияние" @click="load">
          <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5" /><path d="m13 13 4 4" /></svg>
        </button>
      </div>
      <div class="pmr-sort-control">
        <select v-model="sort" aria-label="Сортировка запросов на слияние">
          <option value="created">Дата создания</option>
          <option value="updated">Дата обновления</option>
          <option value="title">Заголовок</option>
          <option value="state">Статус</option>
        </select>
        <button type="button" class="pmr-sort-direction" :title="direction === 'desc' ? 'По убыванию; нажмите для сортировки по возрастанию' : 'По возрастанию; нажмите для сортировки по убыванию'"
          :aria-label="direction === 'desc' ? 'По убыванию; нажмите для сортировки по возрастанию' : 'По возрастанию; нажмите для сортировки по убыванию'"
          @click="direction = direction === 'desc' ? 'asc' : 'desc'">
          <svg viewBox="0 0 20 20" aria-hidden="true" :class="{ ascending: direction === 'asc' }"><path d="M4 5h6M4 9h4M4 13h2M14 3v13m-4-4 4 4 4-4" /></svg>
        </button>
      </div>
    </div>

    <div v-if="bulkMode" class="pmr-bulk-notice">
      <label><input type="checkbox" :checked="visibleRequests.length > 0 && selectedIds.length === visibleRequests.length" @change="toggleAllSelected"> Выбрать все {{ visibleRequests.length }} показанных</label>
      <span>{{ selectedIds.length }} выбрано</span>
      <span class="pmr-bulk-hint">Массовые обновления пока недоступны; выделение готово к просмотру.</span>
    </div>

    <div class="pmr-list-result-wrap">
      <div v-if="loading" class="pmr-list-state">Загрузка запросов на слияние…</div>
      <div v-else-if="loadError" class="pmr-list-state error">{{ loadError }}</div>
      <!-- Says what is missing rather than only that something is. An empty list under a
           tab with a number beside it is a reader's first impression of the whole project,
           and "none of these, but here is what is" is the sentence that keeps the page from
           reading as a project with nothing in it. -->
      <div v-else-if="visibleRequests.length === 0" class="pmr-list-state">
        <span class="pmr-empty-lead">
          {{ emptyHeadline }}
        </span>
        <NuxtLink class="pmr-create-link" :to="'/p/' + projectPath + '/-/merge_requests/new'">
          Новый запрос на слияние
        </NuxtLink>
      </div>
      <ul v-else class="pmr-result-list">
        <li v-for="mr in visibleRequests" :key="mr.id" class="pmr-result-row">
          <input v-if="bulkMode" v-model="selectedIds" class="pmr-row-select" type="checkbox" :value="mr.id"
            :aria-label="'Выбрать запрос на слияние !' + mr.iid">
          <div class="pmr-result-copy">
            <NuxtLink class="pmr-result-title" :to="'/p/' + projectPath + '/-/merge_requests/' + mr.iid">
              <span v-if="mr.is_draft" class="pmr-draft-tag">Черновик</span>{{ mr.title }}
            </NuxtLink>
            <div class="pmr-result-meta">
              <span>!{{ mr.iid }}</span><span aria-hidden="true">·</span>
              <span>создан {{ timeAgo(mr.created_at) }} пользователем {{ mr.author_name || mr.author_username }}</span>

            </div>
          </div>
          <div class="pmr-result-status">
            <span class="pmr-row-status" :class="'status-' + mr.state" :title="stateLabel(mr)" :aria-label="stateLabel(mr)">
              <svg v-if="mr.state !== 'closed'" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m7.5 12.2 3 3 6-6.3" /></svg>
              <svg v-else viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m9 9 6 6m0-6-6 6" /></svg>
            </span>
            <span class="pmr-row-updated">обновлён {{ timeAgo(mr.updated_at) }}</span>
          </div>
        </li>
      </ul>
    </div>

    <footer class="pmr-list-footer">
      <label class="pmr-page-size">Показывать
        <select :value="pageSize" aria-label="Количество элементов для отображения" @change="selectPageSize">
          <option :value="20">20 элементов</option><option :value="50">50 элементов</option><option :value="100">100 элементов</option>
        </select>
      </label>
    </footer>
  </section>
</template>

