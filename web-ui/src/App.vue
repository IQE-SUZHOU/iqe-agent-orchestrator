<script setup lang="ts">
import { NConfigProvider, NMessageProvider, NDialogProvider, darkTheme } from "naive-ui";
import type { GlobalThemeOverrides } from "naive-ui";
import AppShell from "./components/AppShell.vue";

const themeOverrides: GlobalThemeOverrides = {
  common: {
    primaryColor: "#4b9fea",
    primaryColorHover: "#6fb3f5",
    primaryColorPressed: "#3a87cf",
    infoColor: "#4b9fea",
    successColor: "#3fb98a",
    warningColor: "#e0a458",
    errorColor: "#e05c5c",
    bodyColor: "#0f1418",
    cardColor: "#161d23",
    modalColor: "#161d23",
    popoverColor: "#1b242c",
    borderColor: "#26313a",
    borderRadius: "8px",
    textColorBase: "#d7e2ea",
    fontFamily:
      '-apple-system, "PingFang SC", "Microsoft YaHei", Segoe UI, Roboto, sans-serif',
  },
  DataTable: {
    thColor: "#1b242c",
    tdColor: "#161d23",
    thTextColor: "#8ba0b0",
    tdTextColor: "#d7e2ea",
  },
  Card: { borderRadius: "10px" },
};
</script>

<template>
  <NConfigProvider :theme="darkTheme" :theme-overrides="themeOverrides">
    <NMessageProvider>
      <NDialogProvider>
        <AppShell />
      </NDialogProvider>
    </NMessageProvider>
  </NConfigProvider>
</template>
