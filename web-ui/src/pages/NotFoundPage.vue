<script setup lang="ts">
import { NButton, NResult } from "naive-ui";
import { useRouter } from "vue-router";

const router = useRouter();
</script>

<template>
  <NResult status="404" title="页面不存在" description="检查地址，或返回任务总览">
    <template #footer>
      <NButton @click="router.push('/')">返回总览</NButton>
    </template>
  </NResult>
</template>
