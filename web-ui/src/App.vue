<script setup lang="ts">
import { NConfigProvider, NDialogProvider, NMessageProvider } from "naive-ui";
import AppShell from "./components/AppShell.vue";
import { naiveLocale } from "./i18n";
import { themeOverrides } from "./theme";

/** 浅色主题（规范 §6.4：本期只落地浅色，深色第二期只覆盖变量）。
 *  Naive UI 只用于 message / dialog 提示，页面主体走 tokens.css + components/ui。
 *  :locale / :date-locale 让 Naive 自己的按钮与日期文案跟随语言切换。 */
</script>

<template>
  <NConfigProvider :theme-overrides="themeOverrides" v-bind="naiveLocale()">
    <NMessageProvider :duration="5000">
      <NDialogProvider>
        <AppShell />
      </NDialogProvider>
    </NMessageProvider>
  </NConfigProvider>
</template>
