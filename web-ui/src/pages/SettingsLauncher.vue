<script setup lang="ts">
import { onMounted } from "vue";
import { useRouter } from "vue-router";
import { openSettings } from "../stores/settings";

/** /settings 深链兼容（书签/文档链接）：只做「打开全局设置弹层，然后回到原来的页
 *  面（没有来路就去工作台）」。本体不渲染任何东西——弹层归 AppShell 管。 */
const router = useRouter();

onMounted(() => {
  openSettings();
  if (window.history.state && window.history.state.back) router.back();
  else router.replace("/dashboard");
});
</script>

<template>
  <div />
</template>
