<script setup lang="ts">
interface PersonalToken {
  id: string
  name: string
  scopes: string[]
  created_at: string
  expires_at?: string
  last_used_at?: string
  revoked_at?: string
}

const scopeOptions = [
  { value: 'read_user', label: 'Чтение профиля' },
  { value: 'read_repository', label: 'Чтение репозиториев' },
  { value: 'write_repository', label: 'Запись в репозитории' },
  { value: 'read_api', label: 'Чтение API' },
  { value: 'api', label: 'Полный доступ к API (в том числе запуск деплоя)' },
  { value: 'ci', label: 'CI/CD' },
  { value: 'manage_tokens', label: 'Управление токенами' },
]

const tokens = ref<PersonalToken[]>([])
const loading = ref(true)
const loadError = ref('')
const createError = ref('')
const creating = ref(false)
const revoking = ref('')
const newToken = ref('')
const copyMessage = ref('')
const form = reactive({
  name: '',
  days: '30',
  scopes: ['read_api'] as string[],
})

function message(caught: unknown) {
  return caught instanceof ApiError ? caught.message : 'Ошибка запроса'
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const response = await api.get<{ tokens: PersonalToken[] }>('/user/tokens')
    tokens.value = response.tokens ?? []
  } catch (caught) {
    loadError.value = message(caught)
  } finally {
    loading.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => { newToken.value = '' })

async function createToken() {
  if (creating.value || newToken.value || !form.name.trim() || !form.scopes.length) return
  creating.value = true
  createError.value = ''
  copyMessage.value = ''
  try {
    const expires_at = form.days === 'never'
      ? ''
      : new Date(Date.now() + Number(form.days) * 86400000).toISOString()
    const result = await api.post<{ token: PersonalToken; value: string }>('/user/tokens', {
      name: form.name.trim(),
      scopes: [...form.scopes],
      expires_at,
    })
    newToken.value = result.value
    form.name = ''
    await load()
  } catch (caught) {
    createError.value = message(caught)
  } finally {
    creating.value = false
  }
}

async function copyToken() {
  try {
    await navigator.clipboard.writeText(newToken.value)
    copyMessage.value = 'Токен скопирован'
  } catch {
    copyMessage.value = 'Не удалось скопировать автоматически. Выделите токен и скопируйте вручную.'
  }
}

function dismissToken() {
  newToken.value = ''
  copyMessage.value = ''
}

function status(token: PersonalToken) {
  if (token.revoked_at) return 'Отозван'
  if (token.expires_at && Date.parse(token.expires_at) <= Date.now()) return 'Истёк'
  return 'Активен'
}

function date(value?: string) {
  return value ? new Date(value).toLocaleString('ru-RU') : '—'
}

async function revokeToken(token: PersonalToken) {
  if (revoking.value || token.revoked_at) return
  if (!confirm('Отозвать токен «' + token.name + '»? Он перестанет работать.')) return
  revoking.value = token.id
  loadError.value = ''
  try {
    await api.delete('/user/tokens/' + encodeURIComponent(token.id))
    await load()
  } catch (caught) {
    loadError.value = message(caught)
  } finally {
    revoking.value = ''
  }
}
</script>

<template>
  <div class="tokens-page">
    <h1 class="page-title">Токены доступа</h1>
    <p class="page-subtitle">
      Personal Access Tokens позволяют авторизоваться в API Dogit из скриптов и других приложений.
    </p>

    <section v-if="newToken" class="card token-card" aria-live="polite">
      <div class="card-header"><strong>Токен создан</strong></div>
      <div class="card-body">
        <p>Скопируйте токен сейчас. После закрытия этого сообщения его значение больше не будет доступно.</p>
        <div class="field">
          <label for="created-token">Значение токена</label>
          <input id="created-token" :value="newToken" readonly autocomplete="off" spellcheck="false" class="mono" @focus="($event.target as HTMLInputElement).select()" />
        </div>
        <div class="token-actions">
          <button type="button" class="btn btn-primary" @click="copyToken">Скопировать</button>
          <button type="button" class="btn" @click="dismissToken">Закрыть</button>
        </div>
        <p v-if="copyMessage" role="status">{{ copyMessage }}</p>
      </div>
    </section>

    <section class="card token-card">
      <div class="card-header"><strong>Создать токен</strong></div>
      <div class="card-body">
        <div v-if="createError" class="alert alert-error">{{ createError }}</div>
        <form @submit.prevent="createToken">
          <div class="field">
            <label for="token-name">Название</label>
            <input id="token-name" v-model="form.name" placeholder="deploy" required :disabled="creating || !!newToken" />
          </div>
          <div class="field">
            <label for="token-expiry">Срок действия</label>
            <select id="token-expiry" v-model="form.days" :disabled="creating || !!newToken">
              <option value="7">7 дней</option>
              <option value="30">30 дней</option>
              <option value="90">90 дней</option>
              <option value="365">365 дней</option>
              <option value="never">Без ограничения срока</option>
            </select>
          </div>
          <fieldset class="token-scopes" :disabled="creating || !!newToken">
            <legend>Разрешения (scopes)</legend>
            <label v-for="scope in scopeOptions" :key="scope.value" class="scope-option">
              <input v-model="form.scopes" type="checkbox" :value="scope.value" />
              <span><code>{{ scope.value }}</code> — {{ scope.label }}</span>
            </label>
          </fieldset>
          <p class="muted">Для запуска <code>python deploy.py</code> выберите разрешение <code>api</code>. Выдавайте токены только с необходимыми правами и ограниченным сроком действия.</p>
          <button type="submit" class="btn btn-primary" :disabled="creating || !!newToken || !form.name.trim() || !form.scopes.length">
            {{ creating ? 'Создание…' : 'Создать токен' }}
          </button>
        </form>
      </div>
    </section>

    <section class="card">
      <div class="card-header"><strong>Мои токены</strong></div>
      <div v-if="loading" class="spinner">Загрузка токенов…</div>
      <div v-else-if="loadError" class="card-body">
        <div class="alert alert-error">{{ loadError }}</div>
        <button type="button" class="btn" @click="load">Повторить</button>
      </div>
      <div v-else-if="tokens.length === 0" class="feed-empty">Токенов пока нет.</div>
      <div v-else class="token-table-wrap">
        <table class="token-table">
          <thead><tr><th>Название / разрешения</th><th>Состояние</th><th>Создан</th><th>Действует до</th><th>Использован</th><th>Действия</th></tr></thead>
          <tbody>
            <tr v-for="token in tokens" :key="token.id">
              <td><strong>{{ token.name }}</strong><div class="muted mono">{{ token.scopes.join(', ') }}</div></td>
              <td>{{ status(token) }}</td>
              <td>{{ date(token.created_at) }}</td>
              <td>{{ token.expires_at ? date(token.expires_at) : 'Бессрочно' }}</td>
              <td>{{ token.last_used_at ? date(token.last_used_at) : 'Не использован' }}</td>
              <td>
                <button v-if="!token.revoked_at" type="button" class="btn" :disabled="!!revoking" @click="revokeToken(token)">
                  {{ revoking === token.id ? 'Отзыв…' : 'Отозвать' }}
                </button>
                <span v-else class="muted">{{ date(token.revoked_at) }}</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<style scoped>
.token-card { margin-bottom: 20px; }
.token-scopes { border: 0; padding: 0; margin: 0 0 16px; }
.token-scopes legend { margin-bottom: 8px; font-weight: 600; }
.scope-option { display: flex; align-items: flex-start; gap: 8px; margin: 8px 0; }
.scope-option input { width: auto; margin: 3px 0 0; flex: none; }
.token-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.token-table-wrap { overflow-x: auto; }
.token-table { width: 100%; border-collapse: collapse; text-align: left; }
.token-table td, .token-table th { padding: 12px; vertical-align: top; }
.token-table tbody tr { border-top: 1px solid var(--border, #80808044); }
.token-table .mono { overflow-wrap: anywhere; min-width: 130px; }
</style>
