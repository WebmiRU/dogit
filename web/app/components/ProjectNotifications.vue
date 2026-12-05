<script setup lang="ts">
/**
 * Where this project's notifications go.
 *
 * Its own tab rather than a block in settings, for the same reason it is a tab on a
 * group: this is a list of people who are going to be interrupted, and it is worth
 * being able to look at all of them at once without scrolling past something else
 * first.
 *
 * The tab exists even when no notification module is installed. The page then says
 * so and says what to do about it, which is the only way somebody who has never seen
 * a notification module finds out that there are any.
 */
const props = defineProps<{
  projectId: string
  projectPath: string
  canManage: boolean
}>()
</script>

<template>
  <div>
    <h2 class="page-title">Уведомления</h2>
    <p class="page-subtitle">
      Кого уведомлять, когда что-то происходит в {{ props.projectPath }}. Строки,
      унаследованные от группы или экземпляра, тоже показываются здесь — выключите
      одну или измените её только для этого проекта.
    </p>

    <ModuleTargets scope="project" :scope-id="props.projectId" :can-manage="props.canManage" />
  </div>
</template>