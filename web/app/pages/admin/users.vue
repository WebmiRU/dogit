<script setup lang="ts">
/**
 * The people on this instance.
 *
 * Administrators only, and the page says so rather than hiding: a list of accounts
 * is a list of who to ask about what, which is not every signed-in user's business.
 *
 * What is deliberately absent is anything derived from a password. This is a page
 * people copy from when they need to reach somebody, and it should carry nothing
 * that could be used against them.
 */

interface AdminUser {
  id: string
  username: string
  name: string
  email: string
  is_admin: boolean
  created_at: string
  last_sign_in?: string
  /** How many projects this account can reach. */
  projects?: number
  ssh_keys?: number
}

const { user } = useAuth()

const users = ref<AdminUser[]>([])
const total = ref(0)
const loading = ref(true)
const error = ref('')
const filter = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const query = filter.value.trim()
    const answer = await api.get<{ users: AdminUser[]; total: number }>(
      `/admin/users${query ? `?q=${encodeURIComponent(query)}` : ''}`,
    )
    users.value = answer.users
    total.value = answer.total
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (user.value?.is_admin) void load()
})

const admins = computed(() => users.value.filter((one) => one.is_admin).length)
</script>

<template>
  <div>
    <div class="repo-head">
      <div class="title">
        <h1 class="page-title" style="margin: 0">Пользователи</h1>
        <p class="page-subtitle">
          Все, у кого есть учётная запись на этом экземпляре, и то, к чему они
          имеют доступ.
        </p>
      </div>
    </div>

    <div v-if="!user?.is_admin" class="alert alert-info">
      Эта страница требует прав администратора.
    </div>

    <template v-else>
      <div v-if="error" class="alert alert-error">{{ error }}</div>

      <div class="toolbar">
        <input
          v-model="filter"
          class="users-filter"
          type="search"
          placeholder="Фильтр по имени или имени пользователя"
          aria-label="Фильтр пользователей"
          @keyup.enter="load"
        />
        <button class="btn" type="button" @click="load">Поиск</button>
      </div>

      <div class="users-summary">
        <span>{{ total }} {{ total === 1 ? 'учётная запись' : 'учётных записей' }}</span>
        <span>{{ admins }} {{ admins === 1 ? 'администратор' : 'администраторов' }}</span>
      </div>

      <div v-if="loading" class="spinner">Загрузка пользователей…</div>

      <div v-else-if="users.length === 0" class="card empty">Никто не соответствует этому.</div>

      <table v-else class="admin-table users-table">
        <thead>
          <tr>
            <th>Пользователь</th>
            <th>Email</th>
            <th class="numeric">Проекты</th>
            <th class="numeric">Ключи</th>
            <th>Регистрация</th>
            <th>Последнее подключение</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="one in users" :key="one.id">
            <td>
              <div class="who">
                <UserAvatar :name="one.name || one.username" :size="28" />
                <div>
                  <div class="who-name">
                    {{ one.name || one.username }}
                    <span v-if="one.is_admin" class="badge badge-private">Админ</span>
                  </div>
                  <div class="muted small mono">{{ one.username }}</div>
                </div>
              </div>
            </td>
            <td class="muted">{{ one.email }}</td>
            <td class="numeric mono">{{ one.projects ?? '—' }}</td>
            <td class="numeric mono">{{ one.ssh_keys ?? '—' }}</td>
            <td class="muted small">{{ timeAgo(one.created_at) }}</td>
            <td class="muted small">
              {{ one.last_sign_in ? timeAgo(one.last_sign_in) : 'никогда' }}
            </td>
          </tr>
        </tbody>
      </table>
    </template>
  </div>
</template>

