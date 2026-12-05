<script setup lang="ts">
/** Administrator overview: instance counters and the state of unfinished features. */
import type { AdminOverview } from '~/types/dashboard'

const { user } = useAuth()

const overview = ref<AdminOverview | null>(null)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    overview.value = await api.get<AdminOverview>('/admin/overview')
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    loading.value = false
  }
}

onMounted(load)

const counts = computed(() => {
  if (!overview.value) return []
  return Object.entries(overview.value.counts).map(([label, value]) => ({
    label: (label[0] ?? '').toUpperCase() + label.slice(1),
    value,
  }))
})

const features = computed(() => Object.entries(overview.value?.features ?? {}) as [string, boolean][])

</script>

<template>
  <div>
    <h1 class="page-title">Раздел администратора</h1>
    <p class="page-subtitle">
      Счётчики по всему экземпляру. Разделы, у которых ещё нет бэкенда,
      показаны как недоступные, а не предлагают кнопки, которые не сработают.
    </p>

    <div v-if="loading" class="spinner">Загрузка…</div>
    <div v-else-if="error" class="alert alert-error">{{ error }}</div>
    <div v-else-if="!user?.is_admin" class="alert alert-info">
      Этот раздел требует прав администратора.
    </div>

    <template v-else>
      <div class="stat-grid">
        <div v-for="tile in counts" :key="tile.label" class="stat-tile">
          <div class="value">{{ tile.value }}</div>
          <div class="label">{{ tile.label }}</div>
        </div>
      </div>

      <section class="card">
        <div class="card-header">
          <strong>Статус функций</strong>
          <NuxtLink to="/admin/modules" class="muted" style="margin-left: auto; font-size: 12px">
            управление модулями
          </NuxtLink>
        </div>
        <ul class="tree-list">
          <li v-for="[name, available] in features" :key="name">
            <span class="icon">{{ available ? '✓' : '·' }}</span>
            <span class="name">{{ name }}</span>
            <span class="badge" :class="available ? 'badge-green' : ''">
              {{ available ? 'доступно' : 'не реализовано' }}
            </span>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

