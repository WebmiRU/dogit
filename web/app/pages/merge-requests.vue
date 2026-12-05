<script setup lang="ts">
import type { MergeRequest } from '~/types/merge_requests'

const route = useRoute()
const { ensureLoaded } = useAuth()
await ensureLoaded()

const states = [
  { value: 'opened', label: 'Открыт' },
  { value: 'merged', label: 'Слит' },
  { value: 'closed', label: 'Закрыт' },
  { value: 'all', label: 'Все' },
] as const
const state = computed(() => {
  const raw = String(route.query.state ?? 'opened')
  return states.some(s => s.value === raw) ? raw : 'opened'
})
const requests = ref<MergeRequest[]>([])
const counts = ref<Record<string, number>>({ opened: 0, merged: 0, closed: 0, all: 0 })
const total = ref(0)
const loading = ref(true)
const loadError = ref('')
const query = ref(String(route.query.query ?? ''))
const sort = ref(String(route.query.sort ?? 'created'))
const direction = ref<'asc' | 'desc'>(route.query.direction === 'asc' ? 'asc' : 'desc')
const pageSize = ref(Number(route.query.limit ?? 20))
const offset = ref(0)
const since = ref('all')
const menuMessage = ref('')
const historyOpen = ref(false)
let searchTimer: ReturnType<typeof setTimeout> | undefined

const historyOptions = [
  { value: 'all', label: 'За всё время' },
  { value: '7d', label: 'За 7 дней' },
  { value: '30d', label: 'За 30 дней' },
  { value: '1y', label: 'За год' },
]
const visibleRequests = computed(() => requests.value)
async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const response = await api.get<{
      merge_requests: MergeRequest[]
      total?: number
      counts?: Record<string, number>
    }>('/merge_requests', {
      state: state.value,
      query: query.value.trim(),
      sort: sort.value,
      direction: direction.value,
      since: since.value,
      limit: pageSize.value,
      offset: offset.value,
    })
    requests.value = response.merge_requests ?? []
    total.value = response.total ?? requests.value.length
    counts.value = response.counts ?? counts.value
  } catch (caught) {
    loadError.value = caught instanceof ApiError ? caught.message : 'Список запросов на слияние не удалось загрузить.'
  } finally {
    loading.value = false
  }
}
function refresh() { menuMessage.value = ''; void load() }
function chooseSince(value: string) { since.value = value; historyOpen.value = false }
function selectPageSize(event: Event) {
  pageSize.value = Number((event.target as HTMLSelectElement).value)
  offset.value = 0
}
function stateLabel(mr: MergeRequest) {
  if (mr.is_draft) return 'Черновик'
  return mr.state === 'opened' ? 'Открыт' : mr.state === 'merged' ? 'Слит' : 'Закрыт'
}
function copyListLink() {
  if (typeof window !== 'undefined' && navigator.clipboard) {
    void navigator.clipboard.writeText(window.location.href)
    menuMessage.value = 'Ссылка на список скопирована.'
  } else menuMessage.value = 'Копирование не поддерживается этим браузером.'
}
function onHistoryToggle(event: Event) {
  historyOpen.value = (event.currentTarget as HTMLDetailsElement).open
}
onMounted(load)
watch([state, sort, direction, since, pageSize, offset], load)
watch(query, () => {
  offset.value = 0
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    void navigateTo({ path: '/merge-requests', query: { state: state.value, query: query.value || undefined, sort: sort.value, direction: direction.value, limit: pageSize.value } }, { replace: true })
    void load()
  }, 250)
})

onBeforeUnmount(() => { if (searchTimer) clearTimeout(searchTimer) })
</script>

<template>
  <div class="mr-index">
    <nav class="mr-list-breadcrumb" aria-label="Хлебные крошки">
      <NuxtLink to="/projects">Проекты</NuxtLink><span aria-hidden="true">/</span><strong>Запросы на слияние</strong>
    </nav>

    <div class="mr-list-topline">
      <nav class="mr-list-tabs" aria-label="Фильтрация запросов на слияние">
        <NuxtLink v-for="option in states" :key="option.value"
          :to="{ path: '/merge-requests', query: { state: option.value, query: query || undefined, sort, direction, limit: pageSize } }"
          :class="{ active: state === option.value }">
          {{ option.label }} <span class="mr-count">{{ counts[option.value] ?? 0 }}</span>
        </NuxtLink>
      </nav>
      <div class="mr-list-actions">
        <NuxtLink class="mr-primary-button" to="/projects"><span aria-hidden="true">＋</span> Новый запрос на слияние</NuxtLink>
        <details class="mr-more-menu">
          <summary aria-label="Ещё действия со списком запросов на слияние" title="Ещё действия">⋮</summary>
          <div class="mr-more-popover">
            <button type="button" @click="refresh">Обновить список</button>
            <button type="button" @click="copyListLink">Скопировать ссылку на список</button>
            <button type="button" disabled title="Массовые операции ещё не реализованы">Экспорт списка</button>
            <p v-if="menuMessage">{{ menuMessage }}</p>
          </div>
        </details>
      </div>
    </div>

    <div class="mr-list-toolbar">
      <details class="mr-history-filter" :open="historyOpen" @toggle="onHistoryToggle">
        <summary title="Фильтр по дате активности" aria-label="Фильтр по дате активности">
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.2 8A7 7 0 1 1 3 12M3 3.5V8h4.5M10 5.5V10l3 2" /></svg>
          <svg class="mr-chevron" viewBox="0 0 12 12" aria-hidden="true"><path d="m3 4.5 3 3 3-3" /></svg>
        </summary>
        <div class="mr-history-popover"><button v-for="option in historyOptions" :key="option.value" type="button" :class="{ active: since === option.value }" @click="chooseSince(option.value)">{{ option.label }}</button></div>
      </details>
      <div class="mr-searchbox">
        <input v-model="query" type="search" placeholder="Поиск или фильтрация результатов..." aria-label="Поиск запросов на слияние" @keydown.enter.prevent="load">
        <button type="button" title="Поиск" aria-label="Поиск запросов на слияние" @click="load"><svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5" /><path d="m13 13 4 4" /></svg></button>
      </div>
      <div class="mr-sort-control">
        <select v-model="sort" aria-label="Сортировка запросов на слияние"><option value="created">Дата создания</option><option value="updated">Дата обновления</option><option value="title">Заголовок</option><option value="state">Статус</option></select>
        <button type="button" class="mr-sort-direction" :title="direction === 'desc' ? 'По убыванию; нажмите для сортировки по возрастанию' : 'По возрастанию; нажмите для сортировки по убыванию'" :aria-label="direction === 'desc' ? 'По убыванию; нажмите для сортировки по возрастанию' : 'По возрастанию; нажмите для сортировки по убыванию'" @click="direction = direction === 'desc' ? 'asc' : 'desc'">
          <svg viewBox="0 0 20 20" aria-hidden="true" :class="{ ascending: direction === 'asc' }"><path d="M4 5h6M4 9h4M4 13h2M14 3v13m-4-4 4 4 4-4" /></svg>
        </button>
      </div>
    </div>

    <div class="mr-list-result-wrap">
      <div v-if="loading" class="mr-list-state">Загрузка запросов на слияние…</div>
      <div v-else-if="loadError" class="mr-list-state error">{{ loadError }}</div>
      <div v-else-if="visibleRequests.length === 0" class="mr-list-state">Ни один запрос на слияние не соответствует этим фильтрам.</div>
      <ul v-else class="mr-result-list">
        <li v-for="mr in visibleRequests" :key="mr.id" class="mr-result-row">
          <div class="mr-result-copy">
            <NuxtLink class="mr-result-title" :to="mr.url || '/p/' + (mr.project?.path ?? '') + '/-/merge_requests/' + mr.iid">
              <span v-if="mr.is_draft" class="mr-draft-tag">Черновик</span>{{ mr.title }}
            </NuxtLink>
            <div class="mr-result-meta"><span>!{{ mr.iid }}</span><span aria-hidden="true">·</span><span>создан {{ timeAgo(mr.created_at) }} пользователем {{ mr.author_name || mr.author_username }}</span><span aria-hidden="true">·</span><code>{{ mr.project?.path }}</code></div>

          </div>
          <div class="mr-result-status">
            <span class="mr-row-status" :class="'status-' + mr.state" :title="stateLabel(mr)" :aria-label="stateLabel(mr)">
              <!-- A tick and a cross, drawn here rather than taken from an icon set, so the
                   two sit on the same circle at the same weight and read as one pair. -->
              <svg v-if="mr.state !== 'closed'" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m7.5 12.2 3 3 6-6.3" /></svg>
              <svg v-else viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m9 9 6 6m0-6-6 6" /></svg>
            </span>
            <span class="mr-row-updated">обновлён {{ timeAgo(mr.updated_at) }}</span>
          </div>
        </li>
      </ul>
    </div>

    <footer class="mr-list-footer">
      <label class="mr-page-size">Показывать <select :value="pageSize" aria-label="Количество элементов для отображения" @change="selectPageSize"><option :value="20">20 элементов</option><option :value="50">50 элементов</option><option :value="100">100 элементов</option></select></label>
    </footer>
  </div>
</template>

