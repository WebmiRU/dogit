<script setup lang="ts">
/** Project list with a creation form. */
import type { GroupSummary } from '~/types/dashboard'
import type { ProjectSummary } from '~/types/repository'
import type { PagedPlaces } from '~/types/place'

// The groups the user may put a project into. A project created under a group gets
// that group's namespace in its path and inherits the group's members.
const groups = ref<GroupSummary[]>([])

async function loadGroups() {
  try {
    const answer = await api.get<{ groups: GroupSummary[] }>('/groups')
    groups.value = answer.groups ?? []
  } catch {
    // A missing list of namespaces is not worth an error above the form: the project
    // can still be created without one.
    groups.value = []
  }
}

const scopeCounts = reactive<Record<string, number>>({})

async function loadScopeCounts() {
  const scopes = [
    { key: 'all', value: '' },
    { key: 'contributed', value: 'contributed' },
    { key: 'personal', value: 'personal' },
    { key: 'member', value: 'member' },
    { key: 'inactive', value: 'inactive' },
  ]
  await Promise.all(scopes.map(async (scope) => {
    try {
      const query = new URLSearchParams({ type: 'project', per_page: '1', sort: 'name' })
      if (scope.value) query.set('scope', scope.value)
      const answer = await api.get<PagedPlaces>(`/projects/places?${query.toString()}`)
      scopeCounts[scope.key] = answer.total
    } catch {
      // A count is ancillary; leave it absent if the request failed.
    }
  }))
}

onMounted(() => {
  void loadGroups()
  void loadScopeCounts()
})

const showForm = ref(false)
const creating = ref(false)
const createError = ref('')
const form = reactive({
  group_path: '',
  path: '',
  name: '',
  description: '',
  visibility: 'private',
  initialize_with_readme: true,
})

async function createProject() {
  createError.value = ''
  creating.value = true
  try {
    const response = await api.post<{ project: ProjectSummary }>('/projects', {
      ...form,
      // An empty namespace means the project is not in a group.
      group_path: form.group_path || undefined,
    })
    await navigateTo(`/p/${response.project.path}`)
  } catch (caught) {
    createError.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    creating.value = false
  }
}
</script>

<template>
  <div class="project-index">
    <div class="repo-head project-index-head">
      <div class="title">
        <h1 class="page-title">Проекты</h1>
        
      </div>
      <button class="btn btn-primary project-create-button" type="button" @click="showForm = !showForm">
        <span class="project-create-icon" aria-hidden="true">{{ showForm ? '−' : '+' }}</span>
        {{ showForm ? 'Отмена' : 'Новый проект' }}
      </button>
    </div>

    <div v-if="showForm" class="card" style="margin-bottom: 20px">
      <div class="card-header"><strong>Новый проект</strong></div>
      <div class="card-body">
        <div v-if="createError" class="alert alert-error">{{ createError }}</div>

        <form @submit.prevent="createProject">
          <div class="field">
            <label for="group">Пространство имён</label>
            <select id="group" v-model="form.group_path">
              <option value="">— без группы —</option>
              <option v-for="group in groups" :key="group.id" :value="group.full_path">
                {{ group.full_path }}
              </option>
            </select>
          </div>
          <div class="field">
            <label for="path">Путь</label>
            <input
              id="path"
              v-model="form.path"
              :placeholder="form.group_path ? 'my-project' : 'my-project или team/my-project'"
              required
            />
          </div>
          <div class="field">
            <label for="name">Имя</label>
            <input id="name" v-model="form.name" placeholder="Мой проект" />
          </div>
          <div class="field">
            <label for="description">Описание</label>
            <input id="description" v-model="form.description" />
          </div>
          <div class="field">
            <label for="visibility">Видимость</label>
            <select id="visibility" v-model="form.visibility">
              <option value="private">Приватный</option>
              <option value="internal">Внутренний</option>
              <option value="public">Публичный</option>
            </select>
          </div>
          <div class="field">
            <label class="checkbox">
              <input v-model="form.initialize_with_readme" type="checkbox" />
              Инициализировать с README
            </label>
          </div>
          <button class="btn btn-primary" type="submit" :disabled="creating">
            {{ creating ? 'Создание…' : 'Создать проект' }}
          </button>
        </form>
      </div>
    </div>

    <nav class="project-index-tabs" aria-label="Режимы просмотра проектов">
      <NuxtLink to="/projects" :class="{ active: !$route.query.scope }">Все <span v-if="scopeCounts.all !== undefined" class="project-tab-count">{{ scopeCounts.all }}</span></NuxtLink>
      <NuxtLink to="/projects?scope=contributed" :class="{ active: $route.query.scope === 'contributed' }">Участвую <span v-if="scopeCounts.contributed !== undefined" class="project-tab-count">{{ scopeCounts.contributed }}</span></NuxtLink>
      <NuxtLink to="/projects?scope=personal" :class="{ active: $route.query.scope === 'personal' }">Личные <span v-if="scopeCounts.personal !== undefined" class="project-tab-count">{{ scopeCounts.personal }}</span></NuxtLink>
      <NuxtLink to="/projects?scope=member" :class="{ active: $route.query.scope === 'member' }">Участник <span v-if="scopeCounts.member !== undefined" class="project-tab-count">{{ scopeCounts.member }}</span></NuxtLink>
      <NuxtLink to="/projects?scope=inactive" :class="{ active: $route.query.scope === 'inactive' }">Неактивные <span v-if="scopeCounts.inactive !== undefined" class="project-tab-count">{{ scopeCounts.inactive }}</span></NuxtLink>
    </nav>

    <PlacesTable kind="project" />

  </div>
</template>

